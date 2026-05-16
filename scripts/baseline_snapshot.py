"""Sprint 18 P0-7 · Baseline Snapshot —— 锁定回测指标基线.

**目的**：fee 改造（P0-4 印花税 + 滑点）会让所有历史回测数字失效，需要
**显式**对比『改前 vs 改后』，让用户清楚看到 ``+120% → +85%`` 真实差距，
而不是悄悄重新调参假装从未发生。

**用法**::

    # 改前（fee_model_version=1，当前状态）
    python -m scripts.baseline_snapshot \\
        --output docs/baselines/sprint-17-final.json \\
        --label "before-fee-rework"

    # 改后（fee_model_version=2，P0-4 完成后跑）
    python -m scripts.baseline_snapshot \\
        --output docs/baselines/sprint-18-realistic.json \\
        --label "after-fee-rework"

    # 增量模式：只跑 watchlist 里某几只
    python -m scripts.baseline_snapshot \\
        --codes 600506 002245 \\
        --periods 3m \\
        --output /tmp/quick.json

**输出 schema**（``BaselineSnapshot``）::

    {
        "metadata": {
            "captured_at": "2026-05-07T...",
            "label": "before-fee-rework",
            "git_commit": "<short hash>",
            "fee_model_version": 1,
            "fee_model_description": "fixed commission only",
            "akshare_version": "1.18.59",
            ...
        },
        "runs": [
            {
                "strategy_id": "dsl_2",
                "strategy_name": "...",
                "code": "600506",
                "period_label": "3m",
                "start_date": "2026-02-07",
                "end_date": "2026-05-07",
                "metrics": {
                    "total_return_pct": 12.40,
                    "annual_return_pct": 49.60,
                    "max_drawdown_pct": 8.20,
                    "sharpe_ratio": 1.50,
                    "total_trades": 8,
                    "win_rate": 62.5,
                    ...
                },
                "ok": true
            },
            ...
        ],
        "summary": {
            "total_runs": 40,
            "ok_runs": 38,
            "failed_runs": 2,
            "elapsed_seconds": 412.8
        }
    }

配套工具 ``scripts.baseline_diff`` 读两份 snapshot 输出 diff 报告。
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from utils.clock import now as clock_now, today as clock_today

# 触发 .env 加载（业务变量）
import scripts  # noqa: F401

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("baseline_snapshot")


PROJECT_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------- #
# 数据结构
# ---------------------------------------------------------------------- #
def _safe_num(v: Any) -> Any:
    """NaN / inf / 非数值 → None；保证 JSON 合法（Python json 默认会写出
    非法的 'NaN' / 'Infinity' 字面量）。"""
    import math
    if v is None or isinstance(v, str):
        return v
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    if math.isnan(f) or math.isinf(f):
        return None
    return v


@dataclass
class BaselineRun:
    strategy_id: str
    strategy_name: str
    code: str
    period_label: str
    start_date: str
    end_date: str
    metrics: dict[str, Any] = field(default_factory=dict)
    ok: bool = True
    error: str | None = None
    elapsed_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "strategy_name": self.strategy_name,
            "code": self.code,
            "period_label": self.period_label,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "metrics": self.metrics,
            "ok": self.ok,
            "error": self.error,
            "elapsed_ms": self.elapsed_ms,
        }


# ---------------------------------------------------------------------- #
# 元数据
# ---------------------------------------------------------------------- #
def _git_commit_short() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=PROJECT_ROOT,
            stderr=subprocess.DEVNULL,
        )
        return out.decode().strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def _detect_fee_model_version() -> tuple[int, str]:
    """探测当前 broker.paper.PaperBroker 实现的 fee 模型版本.

    P0-4 印花税 + 滑点改造前 = v1（仅佣金）；改造后 schema 加 stamp_tax /
    transfer_fee / slippage_pct 列 → v2.
    """
    try:
        from broker.paper import PaperBroker  # noqa: F401
        import sqlite3
        from pathlib import Path as _P

        # 用一个内存 db 实例化下，看 schema 里有没有 stamp_tax 列
        # 但这里不 init 真实 DB，只看代码层 schema（更轻量）
        import inspect
        src = inspect.getsource(PaperBroker.__init__)
        if "stamp_tax" in src or "fee_model_version" in src:
            return 2, "P0-4 改造后：佣金 + 印花税 + 过户费 + 滑点"
    except Exception:  # noqa: BLE001
        pass
    return 1, "P0-4 改造前：仅固定佣金（commission），无印花税 / 滑点 / 过户费"


def _akshare_version() -> str:
    try:
        import akshare as ak
        return getattr(ak, "__version__", "unknown")
    except Exception:  # noqa: BLE001
        return "unknown"


# ---------------------------------------------------------------------- #
# 区间生成
# ---------------------------------------------------------------------- #
PERIOD_PRESETS = {
    "3m": 90,
    "6m": 180,
    "12m": 365,
    "24m": 730,
}

# Backtrader 的 broker 不直接支持印花税 / 过户费分项，用『等效双边均摊』近似：
#   v1: commission=0.025% (Sprint 17 之前口径，无印花税无滑点)
#   v2: commission=0.05% （≈ 0.025% 双边佣金 + 0.05% 单边印花税 ÷2 摊到双边
#       + 0.001% 过户费）
#       slippage_pct=0.5%（默认；蓝筹 / ST 等差异在 PaperBroker 真实路径里区分，
#       baseline 用统一近似值，简化对比）
FEE_PRESETS = {
    "v1": {
        "commission": 0.00025,
        "slippage_pct": 0.0,
        "description": "Sprint 17 之前口径：仅佣金 0.025%（无印花税 / 无滑点）",
    },
    "v2": {
        "commission": 0.0005,
        "slippage_pct": 0.005,
        "description": (
            "Sprint 18 P0-4 真实费率近似：佣金 + 印花税双边均摊 ≈ 0.05%，"
            "滑点 0.5%（PaperBroker 真实路径用 FeeModel/SlippageModel 分项）"
        ),
    },
}


def _resolve_period(label: str, today: date) -> tuple[str, str]:
    """返回 ``(start_date_iso, end_date_iso)``."""
    days = PERIOD_PRESETS.get(label, 90)
    end = today
    start = end - timedelta(days=days)
    return start.isoformat(), end.isoformat()


# ---------------------------------------------------------------------- #
# 单次回测
# ---------------------------------------------------------------------- #
def _run_one(
    strategy_id: str,
    strategy_name: str,
    code: str,
    period_label: str,
    today: date,
    *,
    commission: float,
    slippage_pct: float,
) -> BaselineRun:
    start_iso, end_iso = _resolve_period(period_label, today)
    run = BaselineRun(
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        code=code,
        period_label=period_label,
        start_date=start_iso,
        end_date=end_iso,
    )
    t0 = time.monotonic()
    try:
        from api.routers.backtest import (
            SingleBacktestRequest,
            backtest_single,
        )

        body = SingleBacktestRequest(
            code=code,
            start_date=start_iso,
            end_date=end_iso,
            strategy_id=strategy_id,
            initial_cash=100_000.0,
            commission=commission,
            slippage_pct=slippage_pct,
        )
        envelope = backtest_single(body)
        # backtest_single 返回 Envelope —— 取 data.report
        data = envelope.data if hasattr(envelope, "data") else envelope["data"]
        report = data.get("report") if isinstance(data, dict) else getattr(data, "report", None)
        if not report:
            run.ok = False
            run.error = "report missing"
            return run
        # 提取关键指标（sanitize NaN/inf 保证 JSON 合法）
        run.metrics = {
            "total_return_pct": _safe_num(report.get("total_return_pct")),
            "annual_return_pct": _safe_num(report.get("annual_return_pct")),
            "max_drawdown_pct": _safe_num(report.get("max_drawdown_pct")),
            "sharpe_ratio": _safe_num(report.get("sharpe_ratio")),
            "total_trades": report.get("total_trades"),
            "win_rate": _safe_num(report.get("win_rate")),
            "avg_holding_days": _safe_num(report.get("avg_holding_days")),
            "final_value": _safe_num(report.get("final_value")),
            # baseline 对照
            "baseline_buy_and_hold_return_pct": _safe_num(
                data.get("baseline_return_pct") if isinstance(data, dict) else None
            ),
            "index_return_pct": _safe_num(
                data.get("index_return_pct") if isinstance(data, dict) else None
            ),
        }
    except Exception as exc:  # noqa: BLE001
        run.ok = False
        run.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        logger.warning(
            "回测失败 strategy=%s code=%s period=%s: %s",
            strategy_id, code, period_label, exc,
        )
    run.elapsed_ms = int((time.monotonic() - t0) * 1000)
    return run


# ---------------------------------------------------------------------- #
# DSL strategy registry bootstrap
# FastAPI lifespan 之外（如 standalone 脚本）_STRATEGY_REGISTRY 不会自动
# 注册 promoted DSL 策略，需要手工 compile + promote 一次。
# ---------------------------------------------------------------------- #
def _bootstrap_dsl_registry() -> int:
    try:
        from llm.strategy.store import get_strategy_store
        from strategies.dsl.compiler import compile_dsl
        from strategies.dsl.registry import promote_dsl
        from strategies.dsl.spec import validate_dsl_payload

        n = 0
        for s in get_strategy_store().list(latest_per_name=True):
            if not s.promoted:
                continue
            try:
                dsl = validate_dsl_payload(s.dsl)
                klass = compile_dsl(dsl)
                promote_dsl(s.runtime_id(), klass)
                n += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("bootstrap %s 失败: %s", s.runtime_id(), exc)
        return n
    except Exception as exc:  # noqa: BLE001
        logger.warning("bootstrap DSL registry 整体失败: %s", exc)
        return 0


# ---------------------------------------------------------------------- #
# Promoted 策略 + 适用代码列表
# ---------------------------------------------------------------------- #
def _list_promoted_strategies() -> list[dict[str, Any]]:
    """返回 [{strategy_id, name, applicable_codes}] —— 全部 promoted DSL."""
    out: list[dict[str, Any]] = []
    try:
        from llm.strategy.store import get_strategy_store
        from strategies.dsl.spec import validate_dsl_payload

        store = get_strategy_store()
        for s in store.list(latest_per_name=True):
            if not s.promoted:
                continue
            applicable: list[str] | None = None
            try:
                dsl = validate_dsl_payload(s.dsl)
                applicable = list(dsl.applicable_codes or [])
            except Exception:  # noqa: BLE001
                applicable = None
            out.append({
                "strategy_id": s.runtime_id(),
                "name": s.name,
                "applicable_codes": applicable,
            })
    except Exception as exc:  # noqa: BLE001
        logger.warning("加载 promoted DSL 失败: %s", exc)
    return out


def _load_watchlist() -> list[str]:
    try:
        from data.watchlist_store import get_default_store
        return [str(w.get("code") or "") for w in get_default_store().list_all()]
    except Exception:  # noqa: BLE001
        return []


def _resolve_codes_for_strategy(
    strategy: dict[str, Any], watchlist: list[str], cli_codes: list[str] | None,
) -> list[str]:
    """优先级：CLI 明确指定 > applicable_codes > 全 watchlist."""
    if cli_codes:
        return [c for c in cli_codes if c]
    if strategy.get("applicable_codes"):
        return strategy["applicable_codes"]
    return watchlist


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--output", required=True,
        help="输出 JSON 路径（如 docs/baselines/sprint-17-final.json）",
    )
    parser.add_argument(
        "--label", default="",
        help="标签（如 before-fee-rework / after-fee-rework）",
    )
    parser.add_argument(
        "--periods", nargs="+", default=["3m", "12m"],
        help="回测区间 label 列表（默认 3m + 12m）",
    )
    parser.add_argument(
        "--codes", nargs="+",
        help="指定股票代码（覆盖策略的 applicable_codes / watchlist）",
    )
    parser.add_argument(
        "--strategy-ids", nargs="+",
        help="只跑指定 strategy_id（默认全部 promoted）",
    )
    parser.add_argument(
        "--max-runs", type=int, default=200,
        help="单次最多跑多少组合（防止失控；默认 200）",
    )
    parser.add_argument(
        "--fee-preset", choices=list(FEE_PRESETS.keys()), default="v1",
        help=(
            "费率 preset：v1=Sprint 17 仅佣金，v2=A 股真实费率近似"
            "（默认 v1，与 sprint-17-final.json 对齐）"
        ),
    )
    parser.add_argument(
        "--commission", type=float,
        help="覆盖 preset 的佣金率",
    )
    parser.add_argument(
        "--slippage-pct", type=float,
        help="覆盖 preset 的滑点率",
    )
    args = parser.parse_args()

    # 应用 preset，CLI 显式参数可覆盖
    preset = FEE_PRESETS[args.fee_preset]
    commission = args.commission if args.commission is not None else preset["commission"]
    slippage_pct = args.slippage_pct if args.slippage_pct is not None else preset["slippage_pct"]
    logger.info(
        "fee preset=%s commission=%g slippage_pct=%g (%s)",
        args.fee_preset, commission, slippage_pct, preset["description"],
    )

    today = clock_today()
    output_path = Path(args.output)
    if not output_path.parent.exists():
        output_path.parent.mkdir(parents=True, exist_ok=True)

    # 0. bootstrap DSL strategy 到 _STRATEGY_REGISTRY（脚本入口必须）
    n_boot = _bootstrap_dsl_registry()
    logger.info("bootstrapped %d 条 promoted DSL 到 _STRATEGY_REGISTRY", n_boot)

    # 1. 收集策略
    strategies = _list_promoted_strategies()
    if args.strategy_ids:
        strategies = [s for s in strategies if s["strategy_id"] in args.strategy_ids]
    if not strategies:
        logger.error("没有 promoted DSL 策略可跑")
        return 1
    logger.info("待回测策略 %d 条", len(strategies))

    watchlist = _load_watchlist()
    logger.info("watchlist %d 只", len(watchlist))

    # 2. 计划回测组合
    plan: list[tuple[dict[str, Any], str, str]] = []  # (strat, code, period)
    for strat in strategies:
        codes = _resolve_codes_for_strategy(strat, watchlist, args.codes)
        if not codes:
            logger.warning(
                "策略 %s 无可用代码（applicable_codes 空且 watchlist 空）",
                strat["strategy_id"],
            )
            continue
        for code in codes:
            for period in args.periods:
                plan.append((strat, code, period))

    if len(plan) > args.max_runs:
        logger.warning(
            "计划 %d 组合 > max_runs=%d，截断；用 --max-runs 调整",
            len(plan), args.max_runs,
        )
        plan = plan[: args.max_runs]
    logger.info("计划回测 %d 组合", len(plan))

    # 3. 执行
    started = time.monotonic()
    runs: list[BaselineRun] = []
    ok_count = 0
    fail_count = 0
    for i, (strat, code, period) in enumerate(plan, 1):
        logger.info(
            "[%d/%d] strategy=%s code=%s period=%s",
            i, len(plan), strat["strategy_id"], code, period,
        )
        run = _run_one(
            strategy_id=strat["strategy_id"],
            strategy_name=strat["name"],
            code=code,
            period_label=period,
            today=today,
            commission=commission,
            slippage_pct=slippage_pct,
        )
        runs.append(run)
        if run.ok:
            ok_count += 1
        else:
            fail_count += 1

    elapsed = time.monotonic() - started

    # 4. 输出
    fee_ver, fee_desc = _detect_fee_model_version()
    # baseline 的 fee_model_version 跟随 --fee-preset，不依赖 broker 代码探测
    bt_fee_version = 1 if args.fee_preset == "v1" else 2
    snapshot = {
        "metadata": {
            "captured_at": clock_now().isoformat(timespec="seconds"),
            "label": args.label,
            "today": today.isoformat(),
            "git_commit": _git_commit_short(),
            "fee_model_version": bt_fee_version,
            "fee_model_description": preset["description"],
            "fee_preset": args.fee_preset,
            "commission_used": commission,
            "slippage_pct_used": slippage_pct,
            "broker_code_fee_model_version": fee_ver,
            "broker_code_fee_description": fee_desc,
            "akshare_version": _akshare_version(),
            "periods": args.periods,
            "strategies_count": len(strategies),
            "watchlist_size": len(watchlist),
        },
        "runs": [r.to_dict() for r in runs],
        "summary": {
            "total_runs": len(runs),
            "ok_runs": ok_count,
            "failed_runs": fail_count,
            "elapsed_seconds": round(elapsed, 1),
        },
    }
    output_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    logger.info(
        "✅ 写入 %s ：total=%d ok=%d failed=%d 耗时=%.1fs",
        output_path, len(runs), ok_count, fail_count, elapsed,
    )
    if fail_count > 0:
        logger.warning(
            "%d 组失败 —— 输出 JSON 里 ok=false 的记录可看具体 error 字段",
            fail_count,
        )
    return 0 if fail_count == 0 else 0  # 非致命，返回 0 让 CI / pipeline 不阻塞


if __name__ == "__main__":
    sys.exit(main())
