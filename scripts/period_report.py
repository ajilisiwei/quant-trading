"""周报 / 月报 / 年报生成器 — Sprint 11 §4.9 (D3).

每周日 19:00 / 每月 1 号 09:00 / 每年 1/1 触发（cron / launchd）。
也可手动 ``main(period='week', period_label='2026-W18')`` 调用。

设计要点：

- **Period 范围用 ISO week / 自然月 / 自然年**，不接交易日历，节假日无快照
  即视为该日无变化（用上一可得快照兜底）；
- **多账户 + 基准并列**：自动从 :class:`AccountManager` 读取所有非归档账户；
  配置了 ``strategy_id='benchmark_hs300'`` 的账户视作基准账户独立展示；
- **指标计算复用** :func:`backtest.metrics.metrics_from_equity`，与回测口径一致；
- **盈亏 5 笔基于已平仓交易**：把期间 BUY/SELL 流水按 (account_id, code) 分组，
  以 SELL 视作平仓节点，用 FIFO 估算 realized pnl —— 简单直接，避免引入复杂的
  持仓追踪模块；
- **落盘 + 飞书**：``data/reports/{period}/{label}.{md,json}`` 双份持久化，
  飞书复用 ``signals/feishu`` 的 ``_post_card`` 接口。

典型 cron::

    0 19 * * 0 cd /path/to/quant-trading && \\
        QT_FEISHU_WEBHOOK="https://open.feishu.cn/..." \\
        .venv/bin/python -m scripts.period_report week
"""

from __future__ import annotations

import argparse
import calendar
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from backtest.metrics import metrics_from_equity
from broker.accounts import (
    AccountManager,
    AccountSpec,
    get_default_manager,
)
from broker.paper import PaperBroker
from broker.protocol import AccountSnapshot, Trade
from signals.feishu import _build_card, _post_card, get_webhook_url
from utils.clock import now, now_iso, today

logger = logging.getLogger(__name__)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = PROJECT_ROOT / "data" / "reports"

PeriodType = Literal["week", "month", "year"]
_VALID_PERIODS: tuple[str, ...] = ("week", "month", "year")

# 基准账户的 strategy_id（约定）
BENCHMARK_STRATEGY_ID = "benchmark_hs300"

# 最赚 / 最亏交易展示数量
TOP_N_TRADES = 5


# ---------------------------------------------------------------------- #
# 数据结构
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class AccountPeriodSummary:
    """单账户在指定周期内的绩效摘要（不可变）."""

    account_id: int
    name: str
    strategy_id: str
    start_value: float
    end_value: float
    total_return_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float
    total_trades: int
    win_rate: float
    realized_pnl: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PeriodResult:
    """周/月/年报最终结构."""

    period: PeriodType
    period_label: str
    start_date: date
    end_date: date
    accounts_summary: dict[int, AccountPeriodSummary]
    benchmark_summary: AccountPeriodSummary | None
    risk_events: dict[str, int]
    top_winning_trades: list[dict[str, Any]]
    top_losing_trades: list[dict[str, Any]]
    md_path: Path
    json_path: Path
    push_success: bool

    def to_serializable(self) -> dict[str, Any]:
        """转成 JSON-friendly dict（路径转字符串、日期转 ISO 字符串）."""
        return {
            "period": self.period,
            "period_label": self.period_label,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "accounts_summary": {
                str(aid): s.as_dict()
                for aid, s in self.accounts_summary.items()
            },
            "benchmark_summary": (
                self.benchmark_summary.as_dict()
                if self.benchmark_summary is not None
                else None
            ),
            "risk_events": dict(self.risk_events),
            "top_winning_trades": list(self.top_winning_trades),
            "top_losing_trades": list(self.top_losing_trades),
            "md_path": str(self.md_path),
            "json_path": str(self.json_path),
            "push_success": self.push_success,
        }


# ---------------------------------------------------------------------- #
# 周期解析
# ---------------------------------------------------------------------- #
def _auto_label(period: PeriodType, ref: date | None = None) -> str:
    """根据 :func:`utils.clock.today` 推断当期 label.

    - week  → ``YYYY-W##`` （ISO week，本周）
    - month → ``YYYY-MM`` （本月）
    - year  → ``YYYY`` （本年）
    """
    today_d = ref if ref is not None else today()
    if period == "week":
        iso_year, iso_week, _ = today_d.isocalendar()
        return f"{iso_year:04d}-W{iso_week:02d}"
    if period == "month":
        return f"{today_d.year:04d}-{today_d.month:02d}"
    if period == "year":
        return f"{today_d.year:04d}"
    raise ValueError(f"未知 period: {period!r}")


def _period_range(period: PeriodType, label: str) -> tuple[date, date]:
    """从 label 推算 ``[start, end]`` （inclusive）.

    - week:  ``"2026-W18"`` → 2026-04-27 ~ 2026-05-03（周一到周日）
    - month: ``"2026-04"`` → 2026-04-01 ~ 2026-04-30
    - year:  ``"2026"`` → 2026-01-01 ~ 2026-12-31
    """
    if period == "week":
        try:
            year_str, week_str = label.split("-W")
            year = int(year_str)
            week = int(week_str)
        except (ValueError, AttributeError) as exc:
            raise ValueError(
                f"week label 必须形如 'YYYY-W##'，收到: {label!r}"
            ) from exc
        # ISO 周一 = isocalendar 第 1 天
        start = date.fromisocalendar(year, week, 1)
        end = start + timedelta(days=6)
        return start, end

    if period == "month":
        try:
            year_str, month_str = label.split("-")
            year = int(year_str)
            month = int(month_str)
        except (ValueError, AttributeError) as exc:
            raise ValueError(
                f"month label 必须形如 'YYYY-MM'，收到: {label!r}"
            ) from exc
        if not 1 <= month <= 12:
            raise ValueError(f"month 必须在 1-12，收到: {month}")
        start = date(year, month, 1)
        last_day = calendar.monthrange(year, month)[1]
        end = date(year, month, last_day)
        return start, end

    if period == "year":
        try:
            year = int(label)
        except (ValueError, TypeError) as exc:
            raise ValueError(
                f"year label 必须形如 'YYYY'，收到: {label!r}"
            ) from exc
        return date(year, 1, 1), date(year, 12, 31)

    raise ValueError(f"未知 period: {period!r}")


# ---------------------------------------------------------------------- #
# 单账户绩效计算
# ---------------------------------------------------------------------- #
def _filter_snapshots_in_range(
    snapshots: list[AccountSnapshot],
    start_date: date,
    end_date: date,
) -> list[AccountSnapshot]:
    """筛出 ``start_date <= snap.date <= end_date`` 的快照，按 date 升序."""
    out: list[AccountSnapshot] = []
    for s in snapshots:
        try:
            d = date.fromisoformat(s.date)
        except (ValueError, TypeError):
            continue
        if start_date <= d <= end_date:
            out.append(s)
    out.sort(key=lambda x: x.date)
    return out


def _filter_trades_in_range(
    trades: list[Trade],
    start_date: date,
    end_date: date,
) -> list[Trade]:
    """筛出 ``start_date <= trade.submitted_at.date() <= end_date`` 的成交，按 id 升序."""
    out: list[Trade] = []
    for t in trades:
        try:
            d = t.submitted_at.date()
        except AttributeError:
            continue
        if start_date <= d <= end_date:
            out.append(t)
    out.sort(key=lambda x: x.id)
    return out


def _compute_realized_pnl_and_winrate(
    trades_in_range: list[Trade],
) -> tuple[float, int, float]:
    """基于期间内成交流水，按 FIFO 估算已平仓盈亏 / 胜率.

    简化口径：每条 SELL 与同 code 最早一条未匹配 BUY 配对，仅匹配期间内交易；
    跨期持仓不参与本期计算（避免引入完整持仓追踪）。

    :returns: ``(realized_pnl, total_closed, win_rate_pct)``
    """
    # 按 code 分组缓冲 BUY，碰到 SELL 时配对
    buy_queue: dict[str, list[Trade]] = {}
    closed: list[float] = []  # 每笔 close 的 realized pnl

    for t in trades_in_range:
        if t.side == "BUY":
            buy_queue.setdefault(t.code, []).append(t)
            continue
        if t.side != "SELL":
            continue
        remaining = t.qty
        # SELL 净 cash 入账 = price*qty - commission
        # BUY 净 cash 出账 = price*qty + commission
        sell_proceeds = t.price * t.qty - t.commission
        # 用 FIFO 配对
        buys = buy_queue.get(t.code) or []
        matched_qty = 0.0
        matched_cost = 0.0
        while remaining > 1e-9 and buys:
            head = buys[0]
            take = min(head.qty, remaining)
            # 折算 BUY 这部分的成本（含按比例的手续费）
            ratio = take / head.qty if head.qty > 0 else 0.0
            cost = head.price * take + head.commission * ratio
            matched_cost += cost
            matched_qty += take
            remaining -= take
            new_qty = head.qty - take
            if new_qty <= 1e-9:
                buys.pop(0)
            else:
                # 用一个新的 Trade 对象替换 head，扣除已用部分
                buys[0] = Trade(
                    id=head.id,
                    code=head.code,
                    name=head.name,
                    side=head.side,
                    price=head.price,
                    qty=new_qty,
                    commission=head.commission * (1 - ratio),
                    cash_delta=head.cash_delta * (1 - ratio),
                    note=head.note,
                    submitted_at=head.submitted_at,
                    market=head.market,
                    currency=head.currency,
                )
        if matched_qty > 0:
            ratio = matched_qty / t.qty if t.qty > 0 else 1.0
            pnl = sell_proceeds * ratio - matched_cost
            closed.append(pnl)

    if not closed:
        return 0.0, 0, 0.0
    realized = sum(closed)
    wins = sum(1 for p in closed if p > 0)
    return realized, len(closed), wins / len(closed) * 100.0


def _compute_account_summary(
    spec: AccountSpec,
    broker: PaperBroker,
    start_date: date,
    end_date: date,
) -> AccountPeriodSummary:
    """计算账户在 ``[start_date, end_date]`` 区间的绩效摘要.

    净值口径：
    - ``start_value`` = 区间内**第一条**快照的 portfolio_value，没有则用 ``initial_cash``；
    - ``end_value``   = 区间内**最后一条**快照的 portfolio_value，没有则等于 ``start_value``。

    指标口径：``metrics_from_equity`` 基于区间快照序列重新计算。
    """
    # PaperBroker.list_snapshots 返回近 N 条；这里宽松地拉一大批
    raw_snapshots = broker.list_snapshots(limit=5000)
    snapshots = _filter_snapshots_in_range(raw_snapshots, start_date, end_date)

    if snapshots:
        start_value = snapshots[0].portfolio_value
        end_value = snapshots[-1].portfolio_value
    else:
        start_value = spec.initial_cash
        end_value = spec.initial_cash

    total_return_pct = (
        (end_value - start_value) / start_value * 100.0
        if start_value > 0
        else 0.0
    )

    # 区间净值序列 → 指标
    equity_pts: list[dict[str, Any]] = [
        {"date": s.date, "value": s.portfolio_value} for s in snapshots
    ]
    metrics = metrics_from_equity(equity_pts) if len(equity_pts) >= 2 else {
        "max_drawdown_pct": 0.0,
        "sharpe_ratio": 0.0,
    }

    # 期间成交 → 已平仓 pnl + 胜率
    raw_trades = broker.list_trades(limit=10_000)
    trades = _filter_trades_in_range(raw_trades, start_date, end_date)
    realized_pnl, total_closed, win_rate = _compute_realized_pnl_and_winrate(trades)

    return AccountPeriodSummary(
        account_id=spec.id,
        name=spec.name,
        strategy_id=spec.strategy_id,
        start_value=round(start_value, 2),
        end_value=round(end_value, 2),
        total_return_pct=round(total_return_pct, 4),
        max_drawdown_pct=round(float(metrics.get("max_drawdown_pct", 0.0)), 4),
        sharpe_ratio=round(float(metrics.get("sharpe_ratio", 0.0)), 4),
        total_trades=total_closed,
        win_rate=round(win_rate, 2),
        realized_pnl=round(realized_pnl, 2),
    )


# ---------------------------------------------------------------------- #
# Top trades
# ---------------------------------------------------------------------- #
def _trade_realized_rows(
    account_id: int,
    account_name: str,
    trades_in_range: list[Trade],
) -> list[dict[str, Any]]:
    """把期间内的成交按 FIFO 配对，返回每笔已平仓的明细行（用于 Top N 排序）.

    每行字段：date / account_id / account_name / code / name / side(SELL) / qty /
    avg_buy_price / sell_price / realized_pnl。
    """
    buy_queue: dict[str, list[Trade]] = {}
    rows: list[dict[str, Any]] = []
    for t in trades_in_range:
        if t.side == "BUY":
            buy_queue.setdefault(t.code, []).append(t)
            continue
        if t.side != "SELL":
            continue
        remaining = t.qty
        buys = buy_queue.get(t.code) or []
        matched_qty = 0.0
        matched_cost = 0.0
        while remaining > 1e-9 and buys:
            head = buys[0]
            take = min(head.qty, remaining)
            ratio = take / head.qty if head.qty > 0 else 0.0
            cost = head.price * take + head.commission * ratio
            matched_cost += cost
            matched_qty += take
            remaining -= take
            new_qty = head.qty - take
            if new_qty <= 1e-9:
                buys.pop(0)
            else:
                buys[0] = Trade(
                    id=head.id,
                    code=head.code,
                    name=head.name,
                    side=head.side,
                    price=head.price,
                    qty=new_qty,
                    commission=head.commission * (1 - ratio),
                    cash_delta=head.cash_delta * (1 - ratio),
                    note=head.note,
                    submitted_at=head.submitted_at,
                    market=head.market,
                    currency=head.currency,
                )
        if matched_qty <= 0:
            continue
        ratio = matched_qty / t.qty if t.qty > 0 else 1.0
        sell_proceeds = (t.price * t.qty - t.commission) * ratio
        pnl = sell_proceeds - matched_cost
        avg_buy = matched_cost / matched_qty if matched_qty > 0 else 0.0
        rows.append(
            {
                "date": t.submitted_at.date().isoformat(),
                "account_id": account_id,
                "account_name": account_name,
                "code": t.code,
                "name": t.name,
                "side": "SELL",
                "qty": float(matched_qty),
                "avg_buy_price": round(avg_buy, 4),
                "sell_price": round(t.price, 4),
                "realized_pnl": round(pnl, 2),
            }
        )
    return rows


def _top_trades(
    rows: list[dict[str, Any]],
    n: int = TOP_N_TRADES,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """期间已平仓交易按 ``realized_pnl`` 排序，取前 N 赚 / 前 N 亏."""
    sorted_rows = sorted(rows, key=lambda r: r.get("realized_pnl", 0.0))
    losers = [r for r in sorted_rows if r["realized_pnl"] < 0][:n]
    winners = [r for r in reversed(sorted_rows) if r["realized_pnl"] > 0][:n]
    return winners, losers


# ---------------------------------------------------------------------- #
# 风控事件统计
# ---------------------------------------------------------------------- #
def _aggregate_risk_events(start_date: date, end_date: date) -> dict[str, int]:
    """按 ``risk_rule`` 聚合期间内被拦截的信号数.

    使用 :class:`signals.SignalStore.list_signals` 拉 ``blocked=True`` 全集，
    然后过滤到 ``run_at`` 落在 [start, end+1) 区间内（运行日期，非信号日期）。
    """
    try:
        from signals.store import get_default_store  # 延迟导入避免循环
    except ImportError:
        return {}

    try:
        store = get_default_store()
    except Exception as exc:  # noqa: BLE001
        logger.warning("加载 SignalStore 失败: %s", exc)
        return {}

    since_str = start_date.isoformat()
    # list_signals 用 since 过滤 run_at >= since（字符串比较，ISO 兼容）
    try:
        rows = store.list_signals(
            limit=100_000, blocked=True, since=since_str
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("查询风控拦截信号失败: %s", exc)
        return {}

    end_excl = (end_date + timedelta(days=1)).isoformat()
    counts: dict[str, int] = {}
    for r in rows:
        run_at = str(r.get("run_at") or "")
        # 过滤到右侧边界
        if run_at and run_at[:10] > end_date.isoformat():
            continue
        if run_at and run_at[:10] < start_date.isoformat():
            continue
        rule = str(r.get("risk_rule") or "unknown")
        counts[rule] = counts.get(rule, 0) + 1
    return counts


# ---------------------------------------------------------------------- #
# Markdown 渲染
# ---------------------------------------------------------------------- #
_PERIOD_NAMES_CN: dict[PeriodType, str] = {
    "week": "周报",
    "month": "月报",
    "year": "年报",
}


def render_markdown(result: PeriodResult) -> str:
    """把 :class:`PeriodResult` 渲染为飞书 / 文档可用的 Markdown 文本."""
    period_cn = _PERIOD_NAMES_CN.get(result.period, result.period)
    lines: list[str] = []
    lines.append(f"# 量化研究系统 · {period_cn} ({result.period_label})")
    lines.append("")
    lines.append(
        f"> 区间：{result.start_date.isoformat()} ~ {result.end_date.isoformat()}"
    )
    lines.append("")

    # ── 净值表现 ── #
    lines.append("## 净值表现")
    lines.append("")
    lines.append("| 账户 | 期初 | 期末 | 收益% | 回撤% | 夏普 | 交易数 | 胜率 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for s in result.accounts_summary.values():
        lines.append(_summary_row(s))
    if result.benchmark_summary is not None:
        b = result.benchmark_summary
        lines.append(
            f"| HS300 基准 | {b.start_value:,.2f} | {b.end_value:,.2f} | "
            f"{_pct(b.total_return_pct)} | "
            f"{_dd(b.max_drawdown_pct)} | "
            f"{b.sharpe_ratio:.2f} | "
            f"{b.total_trades} | "
            f"{'—' if b.total_trades == 0 else f'{b.win_rate:.0f}%'} |"
        )
    lines.append("")

    # vs HS300
    if result.benchmark_summary is not None:
        deltas: list[str] = []
        for s in result.accounts_summary.values():
            diff = s.total_return_pct - result.benchmark_summary.total_return_pct
            sign = "+" if diff >= 0 else ""
            deltas.append(f"{s.name} {sign}{diff:.2f}pp")
        if deltas:
            lines.append("**vs HS300**：" + " / ".join(deltas))
            lines.append("")

    # ── 风险事件 ── #
    lines.append("## 风险事件")
    lines.append("")
    if result.risk_events:
        for rule, n in sorted(
            result.risk_events.items(), key=lambda kv: kv[1], reverse=True
        ):
            lines.append(f"- {rule} 拦截：{n} 次")
    else:
        lines.append("- 无")
    lines.append("")

    # ── 最赚 / 最亏 ── #
    lines.append(f"## 本期最赚 {TOP_N_TRADES} 笔")
    lines.append("")
    lines.append(_trades_table_header())
    if not result.top_winning_trades:
        lines.append("| — | — | — | — | — | — | — | — |")
    else:
        for r in result.top_winning_trades:
            lines.append(_trade_row(r))
    lines.append("")

    lines.append(f"## 本期最亏 {TOP_N_TRADES} 笔")
    lines.append("")
    lines.append(_trades_table_header())
    if not result.top_losing_trades:
        lines.append("| — | — | — | — | — | — | — | — |")
    else:
        for r in result.top_losing_trades:
            lines.append(_trade_row(r))
    lines.append("")

    lines.append("---")
    lines.append(f"生成于 {now().strftime('%Y-%m-%d %H:%M:%S')}")
    return "\n".join(lines)


def _pct(v: float) -> str:
    sign = "+" if v >= 0 else ""
    return f"{sign}{v:.2f}%"


def _dd(v: float) -> str:
    # 回撤展示为负数（绝对值打负号），给读者直觉
    return f"-{abs(v):.2f}%" if v else "0.00%"


def _summary_row(s: AccountPeriodSummary) -> str:
    return (
        f"| {s.name} ({s.account_id}) | "
        f"{s.start_value:,.2f} | "
        f"{s.end_value:,.2f} | "
        f"{_pct(s.total_return_pct)} | "
        f"{_dd(s.max_drawdown_pct)} | "
        f"{s.sharpe_ratio:.2f} | "
        f"{s.total_trades} | "
        f"{s.win_rate:.0f}% |"
    )


def _trades_table_header() -> str:
    return (
        "| 日期 | 账户 | 代码 | 名称 | 方向 | 数量 | 价格 | 净盈亏 |\n"
        "|---|---|---|---|---|---|---|---|"
    )


def _trade_row(r: dict[str, Any]) -> str:
    pnl = float(r.get("realized_pnl", 0.0))
    sign = "+" if pnl >= 0 else ""
    return (
        f"| {r.get('date', '')} | "
        f"{r.get('account_name', '')}({r.get('account_id', '')}) | "
        f"{r.get('code', '')} | "
        f"{r.get('name', '')} | "
        f"{r.get('side', '')} | "
        f"{int(r.get('qty', 0))} | "
        f"{float(r.get('sell_price', 0.0)):.2f} | "
        f"{sign}{pnl:,.2f} |"
    )


# ---------------------------------------------------------------------- #
# 飞书推送
# ---------------------------------------------------------------------- #
def push_to_feishu(result: PeriodResult, md_content: str) -> bool:
    """把报告内容包装为飞书 interactive card 并推送.

    复用 :mod:`signals.feishu` 的 ``_post_card`` 接口，不引入新 webhook。
    未配置 webhook 时返回 ``False``。
    """
    period_cn = _PERIOD_NAMES_CN.get(result.period, result.period)
    title = f"📊 {period_cn} {result.period_label}"
    color = _pick_card_color(result)

    # 飞书卡片对消息体长度有限制，太长截断 + 提示
    body = md_content
    max_len = 8000
    if len(body) > max_len:
        body = body[:max_len] + "\n\n> ...内容过长已截断，详见落盘 markdown 文件。"

    note = f"区间 {result.start_date.isoformat()} ~ {result.end_date.isoformat()}"
    return _post_card(_build_card(title, color, body, note))


def _pick_card_color(result: PeriodResult) -> str:
    """根据账户综合收益挑卡片配色：正收益绿、负收益红、空账户灰."""
    if not result.accounts_summary:
        return "grey"
    avg = sum(
        s.total_return_pct for s in result.accounts_summary.values()
    ) / len(result.accounts_summary)
    if avg > 0:
        return "green"
    if avg < 0:
        return "red"
    return "blue"


# ---------------------------------------------------------------------- #
# 落盘
# ---------------------------------------------------------------------- #
def _ensure_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _resolve_paths(period: PeriodType, label: str) -> tuple[Path, Path]:
    """``data/reports/{period}/{label}.md|.json``."""
    base = REPORTS_DIR / period
    return base / f"{label}.md", base / f"{label}.json"


def _write_outputs(result: PeriodResult, md_content: str) -> None:
    _ensure_dir(result.md_path)
    _ensure_dir(result.json_path)
    result.md_path.write_text(md_content, encoding="utf-8")
    result.json_path.write_text(
        json.dumps(result.to_serializable(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------- #
# 主流程
# ---------------------------------------------------------------------- #
def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def main(
    period: PeriodType,
    period_label: str | None = None,
    push: bool = True,
    include_archived: bool = False,
    manager: AccountManager | None = None,
) -> PeriodResult:
    """生成周期性报告并落盘 / 推送.

    :param period: ``"week"`` / ``"month"`` / ``"year"``。
    :param period_label: 形如 ``"2026-W18"`` / ``"2026-04"`` / ``"2026"``；
        缺省时按 :func:`utils.clock.today` 自动生成。
    :param push: True 时调用飞书推送（未配置 webhook 时静默降级）。
    :param include_archived: True 时把已归档账户也纳入。
    :param manager: 注入用，测试可传入临时 :class:`AccountManager`；
        生产保持 ``None``，取全局单例。
    :returns: 完整 :class:`PeriodResult`。
    """
    if period not in _VALID_PERIODS:
        raise ValueError(
            f"period 必须是 {_VALID_PERIODS}，收到: {period!r}"
        )
    label = period_label if period_label is not None else _auto_label(period)
    start_date, end_date = _period_range(period, label)

    mgr = manager if manager is not None else get_default_manager()
    all_specs = mgr.list(include_archived=include_archived)

    accounts_summary: dict[int, AccountPeriodSummary] = {}
    benchmark_summary: AccountPeriodSummary | None = None
    all_trade_rows: list[dict[str, Any]] = []

    for spec in all_specs:
        try:
            broker = mgr.get_broker(spec.id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("打开账户 #%d broker 失败: %s", spec.id, exc)
            continue
        summary = _compute_account_summary(spec, broker, start_date, end_date)
        # 拉一遍交易，补 top trades
        trades_in_range = _filter_trades_in_range(
            broker.list_trades(limit=10_000), start_date, end_date
        )
        all_trade_rows.extend(
            _trade_realized_rows(spec.id, spec.name, trades_in_range)
        )
        if spec.strategy_id == BENCHMARK_STRATEGY_ID:
            benchmark_summary = summary
        else:
            accounts_summary[spec.id] = summary

    risk_events = _aggregate_risk_events(start_date, end_date)
    winners, losers = _top_trades(all_trade_rows, n=TOP_N_TRADES)

    md_path, json_path = _resolve_paths(period, label)

    # 先构造一个不含 push_success 的中间 result（push_success 在 push 后填）
    push_success = False
    result = PeriodResult(
        period=period,
        period_label=label,
        start_date=start_date,
        end_date=end_date,
        accounts_summary=accounts_summary,
        benchmark_summary=benchmark_summary,
        risk_events=risk_events,
        top_winning_trades=winners,
        top_losing_trades=losers,
        md_path=md_path,
        json_path=json_path,
        push_success=push_success,
    )
    md_content = render_markdown(result)

    if push:
        if get_webhook_url():
            push_success = push_to_feishu(result, md_content)
        else:
            logger.warning("未配置飞书 Webhook，跳过推送")
    else:
        logger.info("push=False，跳过飞书推送")

    # push_success 决定后重建 frozen result
    result = PeriodResult(
        period=period,
        period_label=label,
        start_date=start_date,
        end_date=end_date,
        accounts_summary=accounts_summary,
        benchmark_summary=benchmark_summary,
        risk_events=risk_events,
        top_winning_trades=winners,
        top_losing_trades=losers,
        md_path=md_path,
        json_path=json_path,
        push_success=push_success,
    )
    _write_outputs(result, md_content)

    logger.info(
        "%s 报告生成完成 label=%s accounts=%d benchmark=%s risk_events=%d "
        "winners=%d losers=%d push=%s md=%s",
        _PERIOD_NAMES_CN.get(period, period),
        label,
        len(accounts_summary),
        "yes" if benchmark_summary else "no",
        sum(risk_events.values()),
        len(winners),
        len(losers),
        push_success,
        md_path,
    )
    return result


# ---------------------------------------------------------------------- #
# CLI
# ---------------------------------------------------------------------- #
def _build_argparser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="period_report",
        description="生成周报 / 月报 / 年报 (Markdown + 飞书推送 + 落盘)",
    )
    parser.add_argument(
        "period",
        choices=_VALID_PERIODS,
        help="报告周期",
    )
    parser.add_argument(
        "--label",
        default=None,
        help="周期标签，缺省按当前日期推断 (week=YYYY-W##, month=YYYY-MM, year=YYYY)",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="不推送飞书",
    )
    parser.add_argument(
        "--include-archived",
        action="store_true",
        help="包含已归档账户",
    )
    return parser


def _cli(argv: list[str] | None = None) -> None:
    _setup_logging()
    args = _build_argparser().parse_args(argv)
    main(
        period=args.period,  # type: ignore[arg-type]
        period_label=args.label,
        push=not args.no_push,
        include_archived=args.include_archived,
    )


if __name__ == "__main__":
    _cli()


__all__ = [
    "AccountPeriodSummary",
    "PeriodResult",
    "PeriodType",
    "REPORTS_DIR",
    "BENCHMARK_STRATEGY_ID",
    "TOP_N_TRADES",
    "main",
    "render_markdown",
    "push_to_feishu",
    "_period_range",
    "_auto_label",
    "_compute_account_summary",
    "_top_trades",
    "_trade_realized_rows",
    "_filter_snapshots_in_range",
    "_filter_trades_in_range",
    "_compute_realized_pnl_and_winrate",
    "_aggregate_risk_events",
    "_resolve_paths",
]
