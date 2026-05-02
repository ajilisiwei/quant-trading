"""因子 IC (Information Coefficient) 监控 — Sprint 11 §4.8.

每月 1 号 02:00 cron 触发，也支持手动调用 :func:`main`。

**Information Coefficient** = 因子值与未来 N 日收益率的 Spearman 秩相关系数：

- |IC| ≥ 0.05 → 因子有效；
- |IC| ≈ 0  → 噪声；
- IC < 0    → 反向因子（要么删除，要么取反）。

实现原则：

- **纯函数 + 显式注入**：``compute_factor_ic`` 接受 ``factor_history_store``
  与 ``daily_data_loader``，便于单元测试用 in-memory store 跑；
- **不自动改权重**：函数 ``auto_adjust_weights`` 只生成提议，
  ``main(auto_apply_weights=False)`` 缺省下报告里只展示对比，由人审 approve；
- **失效定义**：连续 ``consecutive_months`` 个月 |IC| < ``threshold``；
- **样本不足保护**：``compute_factor_ic`` 在样本 < 30 时返回 ``None``；
- **风格对齐 ``research/scorer.py``**：frozen dataclass + 中文 docstring。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

import pandas as pd
import scipy.stats as stats

from data.factor_history import FactorHistoryStore, FactorRow
from research.scorer import DEFAULT_WEIGHTS
from utils.clock import today

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPORTS_DIR = PROJECT_ROOT / "data" / "ic_reports"
DEFAULT_DAILY_DIR = PROJECT_ROOT / "data" / "daily"

# IC 阈值（与 §4.8 文档对齐）
SIGNIFICANT_IC = 0.02
MIN_SAMPLE_SIZE = 30
DEFAULT_LOOKBACK_DAYS = (30, 60, 90)
DEFAULT_FORWARD_DAYS = 5

# 失效因子检测阈值
FAILING_THRESHOLD = 0.02
FAILING_CONSECUTIVE_MONTHS = 3

# 权重底线（auto_adjust_weights）
DEFAULT_WEIGHT_FLOOR_PCT = 5.0
WEIGHTS_TOTAL = 100.0

# 类型别名
DailyLoader = Callable[[str], "pd.DataFrame | None"]


# ---------------------------------------------------------------------- #
# 数据模型
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class FactorIC:
    """单一时间窗口下的因子 IC 计算结果."""

    factor_name: str
    period: str             # "30d" / "60d" / "90d"
    ic_value: float          # Spearman rank correlation
    sample_size: int
    is_significant: bool     # |IC| ≥ 0.02 且 sample ≥ 30


@dataclass(frozen=True)
class FactorICReport:
    """单个因子的 IC 综合报告（30/60/90 日 + 状态 + 权重提议）."""

    factor_name: str
    ic_30d: FactorIC | None
    ic_60d: FactorIC | None
    ic_90d: FactorIC | None
    status: str              # "healthy" | "warning" | "failing"
    consecutive_failing_months: int
    current_weight: float
    proposed_weight: float | None  # None = 无提议（保持当前）


@dataclass(frozen=True)
class ICMonitorResult:
    """一次 IC 监控的完整输出。"""

    period_end: date
    period_label: str        # 例如 "2026-04"
    reports: dict[str, FactorICReport] = field(default_factory=dict)
    failing_factors: list[str] = field(default_factory=list)
    proposed_weight_adjustments: dict[str, float] | None = None
    summary_md: str = ""


# ---------------------------------------------------------------------- #
# 核心算法
# ---------------------------------------------------------------------- #
def spearman_ic(
    factor_values: list[float], forward_returns: list[float]
) -> float:
    """Spearman 秩相关系数（IC 的标准定义）。

    NaN / 不足 2 个样本时返回 0.0，调用方按需求再叠加显著性判断。
    """
    if len(factor_values) < 2 or len(factor_values) != len(forward_returns):
        return 0.0
    # 任一序列常数 → spearmanr 返回 nan 并打 warning；这是预期路径，
    # 静默吞掉避免污染日志。
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=stats.ConstantInputWarning)
        rho, _pvalue = stats.spearmanr(factor_values, forward_returns)
    if rho is None or pd.isna(rho):
        return 0.0
    return float(rho)


def _default_daily_loader(daily_dir: Path) -> DailyLoader:
    """默认 loader：从 ``data/daily/{code}.parquet`` 读取。"""

    def _load(code: str) -> pd.DataFrame | None:
        path = daily_dir / f"{code}.parquet"
        if not path.exists():
            return None
        try:
            df = pd.read_parquet(path, columns=["date", "close"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取 %s 失败: %s", path, exc)
            return None
        if df.empty:
            return None
        df = df.sort_values("date").reset_index(drop=True)
        df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
        return df

    return _load


def _forward_return(
    closes: pd.DataFrame, signal_date: str, n_days: int
) -> float | None:
    """以 signal_date 当日（或之前最近一根）close 为基，N 个交易日后 close 算涨跌。"""
    eligible = closes[closes["date"] <= signal_date]
    if eligible.empty:
        return None
    base_idx = int(eligible.index[-1])
    target_idx = base_idx + n_days
    if target_idx >= len(closes):
        return None
    base = float(closes["close"].iloc[base_idx])
    future = float(closes["close"].iloc[target_idx])
    if base <= 0:
        return None
    return (future - base) / base


def compute_factor_ic(
    factor_history_store: FactorHistoryStore,
    daily_data_loader: DailyLoader,
    factor_name: str,
    end_date: date,
    lookback_days: int = 60,
    forward_days: int = DEFAULT_FORWARD_DAYS,
) -> FactorIC | None:
    """对 ``[end_date - lookback_days, end_date]`` 区间内每条 (date, code, factor_value)
    计算未来 ``forward_days`` 个交易日收益率，再求 Spearman 相关。

    样本数 < :data:`MIN_SAMPLE_SIZE` → 返回 ``None``。
    """
    since = end_date - timedelta(days=lookback_days)
    rows: list[FactorRow] = factor_history_store.list_for_factor(
        factor_name=factor_name, since=since, until=end_date
    )
    if not rows:
        return None

    # 缓存每只 code 的日线，避免反复 IO
    closes_cache: dict[str, pd.DataFrame | None] = {}
    factor_values: list[float] = []
    forward_returns: list[float] = []

    for r in rows:
        if r.code not in closes_cache:
            closes_cache[r.code] = daily_data_loader(r.code)
        closes = closes_cache[r.code]
        if closes is None or closes.empty:
            continue
        ret = _forward_return(closes, r.date, forward_days)
        if ret is None:
            continue
        factor_values.append(r.factor_value)
        forward_returns.append(ret)

    sample_size = len(factor_values)
    if sample_size < MIN_SAMPLE_SIZE:
        logger.info(
            "compute_factor_ic %s 样本不足 (%d<%d)，跳过",
            factor_name,
            sample_size,
            MIN_SAMPLE_SIZE,
        )
        return None

    ic_value = spearman_ic(factor_values, forward_returns)
    is_sig = abs(ic_value) >= SIGNIFICANT_IC and sample_size >= MIN_SAMPLE_SIZE
    return FactorIC(
        factor_name=factor_name,
        period=f"{lookback_days}d",
        ic_value=round(ic_value, 6),
        sample_size=sample_size,
        is_significant=bool(is_sig),
    )


# ---------------------------------------------------------------------- #
# 失效检测 + 权重调整
# ---------------------------------------------------------------------- #
def detect_failing_factors(
    rolling_ics_history: dict[str, list[float]],
    threshold: float = FAILING_THRESHOLD,
    consecutive_months: int = FAILING_CONSECUTIVE_MONTHS,
) -> list[str]:
    """连续 ``consecutive_months`` 个月 ``|IC| < threshold`` 的因子返回为候选剔除。

    :param rolling_ics_history: ``{factor_name: [最近 N 月 IC, 时间从旧到新]}``
        或者也可解读为"任意时间序列"——只检查最后 N 个值。
    """
    failing: list[str] = []
    for name, ics in rolling_ics_history.items():
        if len(ics) < consecutive_months:
            continue
        recent = ics[-consecutive_months:]
        if all(abs(v) < threshold for v in recent):
            failing.append(name)
    return failing


def auto_adjust_weights(
    current_weights: dict[str, float],
    rolling_ics: dict[str, list[float]],
    floor_pct: float = DEFAULT_WEIGHT_FLOOR_PCT,
) -> dict[str, float]:
    """IC 加权再归一化到 sum=100。

    每个因子权重 = ``max(floor_pct, mean(|IC|) * scale)``，再 normalize 到 100。

    :param current_weights: 当前权重表（仅用作 keys；输入值不参与计算）。
    :param rolling_ics: ``{factor_name: [最近 N 期 IC]}``，通常 60 日 IC。
    :param floor_pct: 任何因子最少权重（默认 5%）。
    :returns: 新权重表，各值之和严格 = 100。
    """
    if not current_weights:
        return {}
    if floor_pct < 0:
        raise ValueError("floor_pct 必须 >= 0")
    n = len(current_weights)
    if floor_pct * n > WEIGHTS_TOTAL + 1e-6:
        raise ValueError(
            f"floor_pct={floor_pct} × 因子数={n} 已超过 100，无法满足底线约束"
        )

    # 计算每因子 |IC| 均值
    raw: dict[str, float] = {}
    for name in current_weights:
        ics = rolling_ics.get(name, [])
        if not ics:
            raw[name] = 0.0
            continue
        raw[name] = float(sum(abs(v) for v in ics) / len(ics))

    # 先扣除 floor 总额，剩余按 |IC| 比例分配
    remainder = WEIGHTS_TOTAL - floor_pct * n
    raw_sum = sum(raw.values())
    new_weights: dict[str, float] = {}
    if raw_sum <= 0:
        # 所有因子 IC 为 0 → 平均分配剩余
        per = remainder / n if n else 0.0
        for name in current_weights:
            new_weights[name] = round(floor_pct + per, 4)
    else:
        for name in current_weights:
            extra = remainder * (raw[name] / raw_sum)
            new_weights[name] = round(floor_pct + extra, 4)

    # 浮点数误差修正：把累计误差并入第一个因子
    diff = WEIGHTS_TOTAL - sum(new_weights.values())
    if abs(diff) > 1e-6:
        first = next(iter(new_weights))
        new_weights[first] = round(new_weights[first] + diff, 4)
    return new_weights


# ---------------------------------------------------------------------- #
# 主流程
# ---------------------------------------------------------------------- #
def _period_label(end_date: date) -> str:
    """返回 ``YYYY-MM`` 标签——表示"截止到 end_date 的那个自然月"。

    若 end_date 落在 5 月某一天，标签 = "2026-05"。
    """
    return end_date.strftime("%Y-%m")


def _classify_status(
    ic_30d: FactorIC | None,
    ic_60d: FactorIC | None,
    ic_90d: FactorIC | None,
    consecutive_failing: int,
) -> str:
    """根据三个窗口的 IC + 连续失效月数定级：

    - **failing**：``consecutive_failing >= 3``；
    - **warning**：``consecutive_failing == 2`` 或 60d IC 不显著；
    - **healthy**：60d IC 显著且未连续失效。
    """
    if consecutive_failing >= FAILING_CONSECUTIVE_MONTHS:
        return "failing"
    if consecutive_failing >= 2:
        return "warning"
    candidate = ic_60d or ic_30d or ic_90d
    if candidate is None:
        return "warning"
    if candidate.is_significant:
        return "healthy"
    return "warning"


def _load_history_ics(
    history_path: Path | None, factor_name: str
) -> list[float]:
    """从历史报告 JSON 中提取该因子的 IC 序列（按时间从旧到新）。"""
    if history_path is None or not history_path.exists():
        return []
    try:
        rows = json.loads(history_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 IC 历史 %s 失败: %s", history_path, exc)
        return []
    out: list[float] = []
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        rep = (row.get("reports") or {}).get(factor_name)
        if not isinstance(rep, dict):
            continue
        ic_60 = rep.get("ic_60d") or rep.get("ic_30d") or rep.get("ic_90d")
        if isinstance(ic_60, dict) and ic_60.get("ic_value") is not None:
            out.append(float(ic_60["ic_value"]))
    return out


def _build_summary_md(result_data: dict[str, object]) -> str:
    """生成飞书友好的 Markdown 摘要。"""
    lines: list[str] = []
    lines.append(f"**IC 监控报告 · {result_data['period_label']}**")
    lines.append("")
    reports = result_data.get("reports", {})
    if not isinstance(reports, dict):
        reports = {}
    for name, rep in reports.items():
        if not isinstance(rep, dict):
            continue
        status = rep.get("status", "?")
        emoji = {
            "healthy": "✅",
            "warning": "⚠️",
            "failing": "❌",
        }.get(str(status), "•")

        def _fmt(ic: object) -> str:
            if not isinstance(ic, dict):
                return "n/a"
            v = ic.get("ic_value")
            n = ic.get("sample_size")
            if v is None:
                return "n/a"
            return f"{float(v):+.4f} (n={n})"

        lines.append(
            f"- {emoji} **{name}**: 30d={_fmt(rep.get('ic_30d'))} · "
            f"60d={_fmt(rep.get('ic_60d'))} · "
            f"90d={_fmt(rep.get('ic_90d'))}"
        )
    failing = result_data.get("failing_factors") or []
    if isinstance(failing, list) and failing:
        lines.append("")
        lines.append(f"**失效因子（连续 3 个月 |IC|<0.02）**：{', '.join(failing)}")
    proposed = result_data.get("proposed_weight_adjustments")
    if isinstance(proposed, dict) and proposed:
        lines.append("")
        lines.append("**权重调整提议**：")
        for n, w in proposed.items():
            lines.append(f"- {n}: {float(w):.2f}")
    return "\n".join(lines)


def main(
    period_end: date | None = None,
    push: bool = True,
    auto_apply_weights: bool = False,
    factor_history_store: FactorHistoryStore | None = None,
    daily_data_loader: DailyLoader | None = None,
    reports_dir: Path | None = None,
    history_index_path: Path | None = None,
    feishu_sender: Callable[[str, str], bool] | None = None,
    current_weights: dict[str, float] | None = None,
) -> ICMonitorResult:
    """运行一次 IC 监控并落盘 / 推送。

    :param period_end: 截止日；缺省取 :func:`utils.clock.today`。
    :param push: 是否调用飞书推送；测试可关闭。
    :param auto_apply_weights: ``True`` 时把 ``proposed_weights`` 直接写到
        全局权重（**当前实现仅生成提议，永远不落库**——保留参数为 future use）。
    :param factor_history_store: 注入；缺省 :func:`data.factor_history.get_default_store`。
    :param daily_data_loader: 注入；缺省读 ``data/daily/{code}.parquet``。
    :param reports_dir: 输出目录；缺省 ``data/ic_reports``。
    :param history_index_path: ``ic_reports/_history.json`` 路径，按月追加。
    :param feishu_sender: 注入；签名 ``(title, body_md) -> bool``；
        缺省走 :func:`signals.feishu._post_card`。
    :param current_weights: 计算 proposed 的基准权重；缺省 :data:`research.scorer.DEFAULT_WEIGHTS`。
    """
    end_date = period_end or today()
    period_label = _period_label(end_date)
    logger.info("ic_monitor.main 启动 period_end=%s", end_date)

    if factor_history_store is None:
        from data.factor_history import get_default_store

        factor_history_store = get_default_store()
    if daily_data_loader is None:
        daily_data_loader = _default_daily_loader(DEFAULT_DAILY_DIR)
    if reports_dir is None:
        reports_dir = DEFAULT_REPORTS_DIR
    reports_dir.mkdir(parents=True, exist_ok=True)
    if history_index_path is None:
        history_index_path = reports_dir / "_history.json"

    base_weights = (
        dict(current_weights) if current_weights is not None
        else dict(DEFAULT_WEIGHTS)
    )
    factor_names = list(base_weights.keys())

    # 1) 计算每因子三个窗口的 IC
    reports: dict[str, FactorICReport] = {}
    rolling_ics_for_adjust: dict[str, list[float]] = {}
    rolling_history_per_factor: dict[str, list[float]] = {}

    for name in factor_names:
        ic_30 = compute_factor_ic(
            factor_history_store, daily_data_loader, name, end_date, 30
        )
        ic_60 = compute_factor_ic(
            factor_history_store, daily_data_loader, name, end_date, 60
        )
        ic_90 = compute_factor_ic(
            factor_history_store, daily_data_loader, name, end_date, 90
        )

        # 失效连续月数 = 历史月度 IC 序列尾部连续 |IC|<threshold 计数
        history_ics = _load_history_ics(history_index_path, name)
        # 当月 IC 取 60d 优先
        current_ic = (ic_60 or ic_30 or ic_90)
        if current_ic is not None:
            history_ics_with_current = history_ics + [current_ic.ic_value]
        else:
            history_ics_with_current = history_ics
        rolling_history_per_factor[name] = history_ics_with_current

        consecutive = 0
        for v in reversed(history_ics_with_current):
            if abs(v) < FAILING_THRESHOLD:
                consecutive += 1
            else:
                break

        status = _classify_status(ic_30, ic_60, ic_90, consecutive)
        reports[name] = FactorICReport(
            factor_name=name,
            ic_30d=ic_30,
            ic_60d=ic_60,
            ic_90d=ic_90,
            status=status,
            consecutive_failing_months=consecutive,
            current_weight=float(base_weights.get(name, 0.0)),
            proposed_weight=None,  # 下面统一填
        )
        # 用 60d 序列驱动权重调整
        rolling_ics_for_adjust[name] = (
            history_ics + ([current_ic.ic_value] if current_ic else [])
        )

    # 2) 失效因子
    failing_factors = detect_failing_factors(
        rolling_history_per_factor,
        threshold=FAILING_THRESHOLD,
        consecutive_months=FAILING_CONSECUTIVE_MONTHS,
    )

    # 3) 权重提议
    proposed_weights = auto_adjust_weights(
        base_weights, rolling_ics_for_adjust
    )
    # 把 proposed_weight 回填到每个 report
    final_reports: dict[str, FactorICReport] = {}
    for name, rep in reports.items():
        proposed = proposed_weights.get(name)
        if proposed is not None and abs(proposed - rep.current_weight) < 0.01:
            proposed = None
        final_reports[name] = FactorICReport(
            factor_name=rep.factor_name,
            ic_30d=rep.ic_30d,
            ic_60d=rep.ic_60d,
            ic_90d=rep.ic_90d,
            status=rep.status,
            consecutive_failing_months=rep.consecutive_failing_months,
            current_weight=rep.current_weight,
            proposed_weight=proposed,
        )

    # 4) 摘要 Markdown + 落盘
    proposed_dict: dict[str, float] | None = (
        {n: float(w) for n, w in proposed_weights.items()}
        if any(rep.proposed_weight is not None for rep in final_reports.values())
        else None
    )
    result_data = {
        "period_end": end_date.strftime("%Y-%m-%d"),
        "period_label": period_label,
        "reports": {
            n: _report_to_dict(r) for n, r in final_reports.items()
        },
        "failing_factors": failing_factors,
        "proposed_weight_adjustments": proposed_dict,
    }
    summary_md = _build_summary_md(result_data)
    result_data["summary_md"] = summary_md

    out_path = reports_dir / f"{period_label}.json"
    out_path.write_text(
        json.dumps(result_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info("IC 报告已写入 %s", out_path)

    # 5) 追加到 history 索引
    _append_history_index(history_index_path, result_data)

    # 6) 飞书推送
    if push:
        try:
            sender = feishu_sender or _default_feishu_sender
            sender(f"📐 IC 监控 {period_label}", summary_md)
        except Exception as exc:  # noqa: BLE001
            logger.warning("飞书 IC 推送失败: %s", exc)

    return ICMonitorResult(
        period_end=end_date,
        period_label=period_label,
        reports=final_reports,
        failing_factors=failing_factors,
        proposed_weight_adjustments=proposed_dict,
        summary_md=summary_md,
    )


# ---------------------------------------------------------------------- #
# 序列化辅助
# ---------------------------------------------------------------------- #
def _ic_to_dict(ic: FactorIC | None) -> dict[str, object] | None:
    if ic is None:
        return None
    return {
        "factor_name": ic.factor_name,
        "period": ic.period,
        "ic_value": ic.ic_value,
        "sample_size": ic.sample_size,
        "is_significant": ic.is_significant,
    }


def _report_to_dict(rep: FactorICReport) -> dict[str, object]:
    return {
        "factor_name": rep.factor_name,
        "ic_30d": _ic_to_dict(rep.ic_30d),
        "ic_60d": _ic_to_dict(rep.ic_60d),
        "ic_90d": _ic_to_dict(rep.ic_90d),
        "status": rep.status,
        "consecutive_failing_months": rep.consecutive_failing_months,
        "current_weight": rep.current_weight,
        "proposed_weight": rep.proposed_weight,
    }


def _append_history_index(
    path: Path, result_data: dict[str, object]
) -> None:
    """把本次结果追加到 ``_history.json``（按 period_label 去重）。"""
    rows: list[dict[str, object]] = []
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                rows = [r for r in data if isinstance(r, dict)]
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取 IC history 失败 %s: %s", path, exc)
    label = result_data.get("period_label")
    rows = [r for r in rows if r.get("period_label") != label]
    rows.append(result_data)
    rows.sort(key=lambda r: str(r.get("period_label", "")))
    path.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _default_feishu_sender(title: str, body_md: str) -> bool:
    """默认走 :mod:`signals.feishu` 的卡片推送。"""
    try:
        from signals.feishu import _build_card, _post_card  # noqa: WPS437
    except Exception as exc:  # noqa: BLE001
        logger.warning("signals.feishu 不可用: %s", exc)
        return False
    note = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return _post_card(_build_card(title, "blue", body_md, note))


__all__ = [
    "FactorIC",
    "FactorICReport",
    "ICMonitorResult",
    "spearman_ic",
    "compute_factor_ic",
    "auto_adjust_weights",
    "detect_failing_factors",
    "main",
    "SIGNIFICANT_IC",
    "MIN_SAMPLE_SIZE",
    "FAILING_THRESHOLD",
    "FAILING_CONSECUTIVE_MONTHS",
]
