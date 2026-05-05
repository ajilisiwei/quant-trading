"""分钟级信号扫描（Sprint 16）.

A 股交易时段每 5 分钟（或其它粒度）触发一次。对 watchlist 全部股票 ×
所有 promoted DSL 策略 + 静态注册策略，重新跑一遍 evaluator，命中即落库
（``signals.db`` ``kind=intraday``）+ 入 T+1 pending 队列 + 飞书推送。

调用：

    python -m scripts.intraday_signal_scan                     # 5min（默认）
    python -m scripts.intraday_signal_scan --period 15min
    python -m scripts.intraday_signal_scan --no-push           # 跳过飞书

调度建议（cron, 9:30-11:30 + 13:00-15:00 每 5 分钟）::

    */5 9-11,13-14 * * 1-5 cd /opt/quant && .venv/bin/python -m scripts.intraday_signal_scan

数据依赖：本脚本只**读取** ``data/intraday/{period}/<code>.parquet``，所以需要
先跑 :mod:`scripts.intraday_data_pipeline` 让数据落盘。生产 cron 通常是：

    */5 9-11,13-14 * * 1-5 ... && intraday_data_pipeline --lookback-days 1
    *_then *: intraday_signal_scan

简化做法：在 scanner 内部先调一次 pipeline 拉当日最新 bar，再扫信号（默认行为，
``--no-pull`` 关闭）。
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pandas as pd

from data.feed import get_default_feed
from data.granularity import Granularity
from utils.clock import now as clock_now, today as clock_today

logger = logging.getLogger(__name__)


# 最少需要多少根 bar 才让 evaluator 跑（策略指标 warmup）
MIN_WARMUP_BARS: dict[str, int] = {
    "1min": 240,
    "5min": 60,
    "15min": 40,
    "30min": 30,
    "60min": 20,
}


@dataclass
class IntradayScanStats:
    period: str
    target_time: str
    watchlist_count: int
    strategies_count: int
    bars_loaded: int
    triggered_passed: int
    triggered_blocked: int
    skipped_warmup: int
    skipped_no_data: int
    failed: int
    elapsed_seconds: float
    pushed: bool = False
    failed_codes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "period": self.period,
            "target_time": self.target_time,
            "watchlist_count": self.watchlist_count,
            "strategies_count": self.strategies_count,
            "bars_loaded": self.bars_loaded,
            "triggered_passed": self.triggered_passed,
            "triggered_blocked": self.triggered_blocked,
            "skipped_warmup": self.skipped_warmup,
            "skipped_no_data": self.skipped_no_data,
            "failed": self.failed,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
            "pushed": self.pushed,
            "failed_codes": list(self.failed_codes),
        }


def _load_watchlist() -> list[dict[str, str]]:
    """从 SQLite 取 watchlist [{code, name, market, sector}]."""
    from data.watchlist_store import get_default_store

    return get_default_store().list_all()


def _filter_already_seen_today(
    sigs: list[dict[str, Any]],
    target_time: datetime,
    kind: str,
) -> list[dict[str, Any]]:
    """同一交易日内 (code, type, strategy) 只保留首发；后续重复触发剔除.

    匹配口径：用 ``signal.date`` 字段（业务日期）而非 ``run_at``（写入墙钟时间），
    因为回放/休市日联调写入时墙钟可能在不同日，但业务日期始终是 target_time.date().
    """
    if not sigs:
        return sigs
    try:
        from signals.store import get_default_store

        today = target_time.date().isoformat()
        store = get_default_store()
        prior_rows = store.list_signals(kind=kind, since=today)
        seen: set[tuple[str, str, str]] = set()
        for r in prior_rows:
            sig_date = str(r.get("date") or "")
            if sig_date != today:
                continue
            seen.add(
                (
                    str(r.get("code") or ""),
                    str(r.get("type") or "HOLD"),
                    str(r.get("strategy") or ""),
                )
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("当日去重查询失败（视为不去重）: %s", exc)
        return list(sigs)

    out: list[dict[str, Any]] = []
    for s in sigs:
        key = (
            str(s.get("code") or ""),
            str(s.get("type") or "HOLD"),
            str(s.get("strategy") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def _list_all_strategies() -> list[dict[str, Any]]:
    """列出所有候选 promoted DSL 策略 (v1 只扫 DSL，静态策略仅 EOD).

    每条返回 ``{id: 'dsl_<n>', name, dsl}``，``id`` 与订阅表 ``strategy_id``
    一致。
    """
    out: list[dict[str, Any]] = []
    try:
        from llm.strategy.store import get_strategy_store
        from strategies.dsl.spec import validate_dsl_payload

        store = get_strategy_store()
        for s in store.list(latest_per_name=True):
            if not s.promoted:
                continue
            try:
                dsl = validate_dsl_payload(s.dsl)
            except Exception as exc:  # noqa: BLE001
                logger.warning("解析 DSL 失败 id=%s: %s", s.id, exc)
                continue
            out.append(
                {
                    "id": s.runtime_id(),  # ``dsl_<id>``
                    "name": s.name,
                    "dsl": dsl,
                }
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("加载 promoted DSL 策略失败: %s", exc)
    return out


def _scan_one_stock(
    *,
    code: str,
    name: str,
    granularity: Granularity,
    target_time: datetime,
    strategies: list[dict[str, Any]],
    broker_lookup: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, str]:
    """扫单只股票全部策略.

    :param broker_lookup: 当前默认 broker（用于推导 BrokerState）。可为 None
        (扫描时没账户上下文 → state 全空，相当于"假装空仓初次入场")
    :returns: (passed_signals, blocked_signals, bars_used, status_tag)
        status_tag in {"ok", "no_data", "warmup_short", "error"}
    """
    from strategies.dsl.evaluator import (
        BrokerState,
        derive_broker_state,
        evaluate_dsl,
    )

    feed = get_default_feed()
    df = feed.get_recent_bars(
        code,
        granularity,
        count=400,  # 拉够长，evaluator 只看最后一行
        end_time=target_time,
    )
    if df.empty:
        return [], [], 0, "no_data"

    min_bars = MIN_WARMUP_BARS.get(granularity.value, 60)
    if len(df) < min_bars:
        return [], [], len(df), "warmup_short"

    # broker state（默认空仓，扫描时不绑定具体账户）
    state = BrokerState()
    if broker_lookup is not None:
        try:
            state = derive_broker_state(broker_lookup, code, target_time.date())
        except Exception:  # noqa: BLE001
            state = BrokerState()

    passed: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []

    for strat in strategies:
        try:
            res = evaluate_dsl(strat["dsl"], df, target_time.date(), state)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "evaluator 抛错 code=%s strategy=%s: %s",
                code, strat["id"], exc,
            )
            continue
        for sig in res.signals:
            sig_dict = {
                "type": sig.side,  # BUY / SELL
                "code": code,
                "name": name,
                "price": float(df.iloc[-1]["close"]),
                "date": target_time.strftime("%Y-%m-%d"),
                "strategy": strat["id"],
                "reason": sig.reason or sig.label or "",
                "size_pct": sig.size_pct,
                "fraction": sig.fraction,
            }
            passed.append(sig_dict)

    return passed, blocked, len(df), "ok"


def run(
    *,
    granularity: Granularity = Granularity.MIN_5,
    push: bool = True,
    pull_data_first: bool = True,
    target_time: datetime | None = None,
) -> IntradayScanStats:
    """跑一次盘中信号扫描.

    :param target_time: ``None`` = ``clock.now()``；测试 / 回放可指定
    """
    if granularity == Granularity.DAILY:
        raise ValueError("intraday_signal_scan 不支持 DAILY")

    target_time = target_time or clock_now()
    started = time.perf_counter()

    # 1. （可选）先拉最新数据
    if pull_data_first:
        try:
            from scripts.intraday_data_pipeline import run as pull_intraday

            pull_intraday(
                granularity=granularity,
                lookback_days=2,  # 当日 + 前一日做 warmup 容错
                workers=4,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("内嵌拉数据失败（继续走旧 parquet）: %s", exc)

    # 2. 加载 strategies + 解析扫描计划（订阅 / fallback）
    from scripts._scan_targets import resolve_scan_targets

    strategies = _list_all_strategies()
    if not strategies:
        logger.warning("无 promoted 策略，跳过")
        return IntradayScanStats(
            period=granularity.value,
            target_time=target_time.isoformat(timespec="seconds"),
            watchlist_count=0, strategies_count=0,
            bars_loaded=0, triggered_passed=0, triggered_blocked=0,
            skipped_warmup=0, skipped_no_data=0, failed=0,
            elapsed_seconds=time.perf_counter() - started,
        )
    strategy_by_id: dict[str, dict[str, Any]] = {s["id"]: s for s in strategies}

    plan = resolve_scan_targets(
        kind="intraday",
        fallback_strategy_ids=[s["id"] for s in strategies],
    )
    if plan.is_empty():
        logger.warning(
            "扫描计划为空 (mode=%s)；自选列表或订阅表均为空 → 跳过",
            plan.mode,
        )
        return IntradayScanStats(
            period=granularity.value,
            target_time=target_time.isoformat(timespec="seconds"),
            watchlist_count=0, strategies_count=len(strategies),
            bars_loaded=0, triggered_passed=0, triggered_blocked=0,
            skipped_warmup=0, skipped_no_data=0, failed=0,
            elapsed_seconds=time.perf_counter() - started,
        )

    logger.info(
        "intraday scan 启动 period=%s target=%s mode=%s targets=%d pairs=%d",
        granularity.value, target_time.isoformat(timespec="seconds"),
        plan.mode, len(plan.targets), plan.total_pairs,
    )

    # 3. broker（扫描层不绑定具体账户，state 默认空仓）
    broker_lookup = None  # 后续可改为绑定 default account broker

    # 4. 扫描计划里的所有 (code, [strategies]) 对
    all_passed: list[dict[str, Any]] = []
    all_blocked: list[dict[str, Any]] = []
    bars_loaded_total = 0
    skipped_warmup = 0
    skipped_no_data = 0
    failed_codes: list[str] = []

    for target in plan.targets:
        code, name = target.code, target.name
        # 仅保留该 target 订阅的 promoted DSL 策略
        target_strategies: list[dict[str, Any]] = [
            strategy_by_id[sid]
            for sid in target.strategy_ids
            if sid in strategy_by_id
        ]
        if not target_strategies:
            # 订阅了静态 backtrader 策略 → intraday 不评估，跳过
            logger.debug(
                "intraday 跳过 code=%s (无 DSL 策略 in subscription)", code,
            )
            continue
        try:
            p, b, bars, status = _scan_one_stock(
                code=code,
                name=name,
                granularity=granularity,
                target_time=target_time,
                strategies=target_strategies,
                broker_lookup=broker_lookup,
            )
            bars_loaded_total += bars
            if status == "no_data":
                skipped_no_data += 1
            elif status == "warmup_short":
                skipped_warmup += 1
            else:
                all_passed.extend(p)
                all_blocked.extend(b)
        except Exception as exc:  # noqa: BLE001
            failed_codes.append(code)
            logger.warning("扫描 %s 失败: %s", code, exc)

    # 5. 风控过滤
    try:
        from risk import filter_signals, load_risk_rules

        rules = load_risk_rules()
        passed_filtered, blocked_filtered = filter_signals(all_passed, rules=rules)
    except Exception as exc:  # noqa: BLE001
        logger.warning("风控过滤失败（视为全放行）: %s", exc)
        passed_filtered, blocked_filtered = all_passed, []

    # 6. 当日同组合去重 — 只把"首发"信号 (code, type, strategy) 留下
    #    避免单日条件长期为真时（如 close < 阈值）每根 5min bar 都重复触发 + 推送.
    #    见 docs/sprints/sprint-16-deployment.md 的「噪音抑制」章节.
    new_passed = _filter_already_seen_today(passed_filtered, target_time, "intraday")
    new_blocked = _filter_already_seen_today(
        blocked_filtered + all_blocked, target_time, "intraday"
    )

    # 7. 落库（kind=intraday）— 只落新组合
    try:
        from signals.store import get_default_store

        if new_passed or new_blocked:
            get_default_store().record_run(
                passed=new_passed,
                blocked=new_blocked,
                kind="intraday",
                granularity=granularity.value,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("写库失败: %s", exc)

    # 8. 飞书推送（沙盒优先）— 只推新组合
    pushed = False
    suppressed = (
        len(passed_filtered) - len(new_passed)
        + len(blocked_filtered) + len(all_blocked) - len(new_blocked)
    )
    if suppressed > 0:
        logger.info(
            "intraday 当日去重压制 %d 条已发过的信号（仅留首发）", suppressed,
        )
    # 重定向到去重后变量
    passed_filtered = new_passed
    blocked_filtered = new_blocked
    if push and (passed_filtered or blocked_filtered):
        try:
            from signals.feishu import send_daily_summary

            send_daily_summary(
                date=f"{target_time.strftime('%Y-%m-%d %H:%M')} · 盘中扫描 ({granularity.value})",
                stats={"positions": 0, "positions_detail": [], "daily_pnl": None},
                signals_today=[
                    {
                        "type": s.get("type"),
                        "code": s.get("code"),
                        "name": s.get("name") or s.get("code"),
                        "price": s.get("price"),
                        "strategy": s.get("strategy"),
                        "reason": s.get("reason"),
                    }
                    for s in passed_filtered[:20]
                ],
            )
            pushed = True
        except Exception as exc:  # noqa: BLE001
            logger.warning("飞书推送失败: %s", exc)

    elapsed = time.perf_counter() - started
    stats = IntradayScanStats(
        period=granularity.value,
        target_time=target_time.isoformat(timespec="seconds"),
        watchlist_count=len(plan.targets),
        strategies_count=len(strategies),
        bars_loaded=bars_loaded_total,
        triggered_passed=len(passed_filtered),
        triggered_blocked=len(blocked_filtered) + len(all_blocked),
        skipped_warmup=skipped_warmup,
        skipped_no_data=skipped_no_data,
        failed=len(failed_codes),
        elapsed_seconds=elapsed,
        pushed=pushed,
        failed_codes=failed_codes,
    )
    logger.info(
        "intraday scan 完成 period=%s 触发=%d/拦截=%d warmup短=%d 无数据=%d 失败=%d 耗时=%.1fs push=%s",
        granularity.value, stats.triggered_passed, stats.triggered_blocked,
        stats.skipped_warmup, stats.skipped_no_data, stats.failed,
        stats.elapsed_seconds, pushed,
    )
    return stats


# ---------------------------------------------------------------------- #
# CLI
# ---------------------------------------------------------------------- #
def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--period",
        default=os.environ.get("QT_INTRADAY_PERIOD", "5min"),
    )
    p.add_argument(
        "--no-push", action="store_true",
        help="跳过飞书推送（沙盒模式下推送也只入 buffer）",
    )
    p.add_argument(
        "--no-pull", action="store_true",
        help="跳过开扫前的数据增量拉取（适合刚跑过 pipeline 的场景）",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    args = _parse_args(argv)
    granularity = Granularity.from_str(args.period)
    stats = run(
        granularity=granularity,
        push=not args.no_push,
        pull_data_first=not args.no_pull,
    )
    return 0 if stats.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
