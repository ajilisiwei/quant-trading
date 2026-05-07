"""实时行情信号触发烟测.

验证系统策略链路是否会**跟随今天的实时 5min K 线**触发精确的信号。

设计三档对照（target=601866，今天价格全程在 [2.67, 2.69]）：
    A) ``smoke_in_range`` — BUY when 2.65 <= close <= 2.75 (**应当触发**)
    B) ``smoke_above_269`` — BUY when close >= 2.69       (**应当触发**)
    C) ``smoke_above_5``  — BUY when close > 5.0          (**绝不应触发**)

预期：
    - signals.db 今天里 dsl_<A> 命中 1 条 BUY @ ~2.69
    - signals.db 今天里 dsl_<B> 命中 1 条 BUY @ ~2.69
    - signals.db 今天里 dsl_<C> 命中 0 条

注：scan 模式默认空仓，evaluator 只评估 entries（SELL/exit 腿需要先持仓
才会被评估），所以本烟测只验证 BUY 路径的精确触发。

用法::

    cd ~/workbench/ai/quant-trading
    .venv/bin/python -m scripts._smoke_realtime_signal

复跑（去重会压制重复，先清旧信号 + 清测试策略）::

    .venv/bin/python -m scripts._smoke_realtime_signal --cleanup
    .venv/bin/python -m scripts._smoke_realtime_signal
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from typing import Any

from data.granularity import Granularity
from data.signal_subscription_store import get_default_store as get_sub_store
from llm.strategy.store import get_strategy_store
from scripts.intraday_signal_scan import run as run_intraday_scan
from signals.store import get_default_store as get_signal_store

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("smoke_realtime")


TARGET_CODE = "601866"
TARGET_NAME = "中远海发"

# ---------------------------------------------------------------------- #
# 测试策略 DSL —— 三档：宽松区间（应触发）/ 精确阈值（应触发）/ 反向控（不应触发）
# ---------------------------------------------------------------------- #
# 通用 exit：永远不触发的占位，避免编译时缺 exit 报错
_NEVER_EXIT = {
    "when": {"indicator": "sma", "period": 1, "op": "<", "value": 0.0},
    "fraction": 1.0,
    "label": "never_sell",
}
_COMMON_TAIL: dict[str, Any] = {
    "exits": [_NEVER_EXIT],
    "position_sizing": {"type": "fixed_stake", "size": 100},
    "stop_loss": {"type": "none"},
    "take_profit": {"type": "none"},
}

# (A) 区间触发：close 落在 [2.65, 2.75]
DSL_IN_RANGE: dict[str, Any] = {
    "name": "smoke_in_range",
    "description": "BUY when 2.65 <= close <= 2.75",
    "version": 1,
    "applicable_codes": [TARGET_CODE],
    "params": {},
    "entries": [
        {
            "when": {
                "all_of": [
                    {"indicator": "sma", "period": 1, "op": ">=", "value": 2.65},
                    {"indicator": "sma", "period": 1, "op": "<=", "value": 2.75},
                ],
            },
            "size_pct": 1.0,
            "label": "buy_in_range",
        },
    ],
    **_COMMON_TAIL,
}

# (B) 精确阈值触发：close >= 2.69（与今天最近 close 完全等值）
DSL_ABOVE_269: dict[str, Any] = {
    "name": "smoke_above_269",
    "description": "BUY when close >= 2.69",
    "version": 1,
    "applicable_codes": [TARGET_CODE],
    "params": {},
    "entries": [
        {
            "when": {"indicator": "sma", "period": 1, "op": ">=", "value": 2.69},
            "size_pct": 1.0,
            "label": "buy_above_269",
        },
    ],
    **_COMMON_TAIL,
}

# (C) 反向控（绝不该触发）：close > 5.0
DSL_ABOVE_5: dict[str, Any] = {
    "name": "smoke_above_5",
    "description": "BUY when close > 5.0 (negative control)",
    "version": 1,
    "applicable_codes": [TARGET_CODE],
    "params": {},
    "entries": [
        {
            "when": {"indicator": "sma", "period": 1, "op": ">", "value": 5.0},
            "size_pct": 1.0,
            "label": "buy_above_5",
        },
    ],
    **_COMMON_TAIL,
}

ALL_DSLS = [DSL_IN_RANGE, DSL_ABOVE_269, DSL_ABOVE_5]


def _ensure_strategy(store, dsl: dict[str, Any]) -> str:
    """注入策略并标记 promoted；返回 runtime_id（如 'dsl_99'）."""
    name = dsl["name"]
    existing = [s for s in store.list(latest_per_name=False) if s.name == name]
    if existing:
        s = existing[-1]
        # 覆盖 DSL（保证幂等）+ 重新 promote
        store.update_dsl(s.id, dsl)
        store.mark_promoted(s.id, True)
        logger.info("策略已存在，更新并重新 promote: %s -> %s", name, s.runtime_id())
        return s.runtime_id()
    new = store.save_new(
        name=name,
        description=dsl.get("description", ""),
        dsl=dsl,
        explanation="smoke test injected",
    )
    store.mark_promoted(new.id, True)
    logger.info("策略已新建并 promote: %s -> %s", name, new.runtime_id())
    return new.runtime_id()


def _ensure_subscription(sub_store, code: str, strategy_id: str) -> None:
    sub = sub_store.upsert(
        code=code,
        strategy_id=strategy_id,
        kind="intraday",
        enabled=True,
        note="smoke realtime test",
    )
    logger.info(
        "订阅已就绪：%s × %s (id=%s, enabled=%s)",
        code, strategy_id, sub.id, sub.enabled,
    )


def _list_today_signals_for_strategies(strategy_ids: set[str]) -> list[dict[str, Any]]:
    """从 signals.db 读今天产生的、属于 strategy_ids 的信号."""
    import sqlite3

    store = get_signal_store()
    today = datetime.now().strftime("%Y-%m-%d")
    conn = sqlite3.connect(store._db_path if hasattr(store, "_db_path") else "data/signals.db")
    conn.row_factory = sqlite3.Row
    placeholders = ",".join("?" for _ in strategy_ids)
    rows = conn.execute(
        f"""
        SELECT id, run_at, type, code, name, price, date, strategy, reason,
               risk_rule, risk_reason, blocked, kind, granularity
        FROM signals
        WHERE date = ? AND strategy IN ({placeholders})
        ORDER BY id DESC
        """,
        (today, *strategy_ids),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _cleanup(target_strategy_names: list[str]) -> None:
    """删除测试策略 + 对应订阅."""
    sub_store = get_sub_store()
    strat_store = get_strategy_store()

    for name in target_strategy_names:
        for s in strat_store.list(latest_per_name=False):
            if s.name == name:
                # 反 promote + archive，避免 strategy registry 里还能命中
                strat_store.mark_promoted(s.id, False)
                strat_store.archive(s.id)
                # 删订阅
                for sub in sub_store.list_all(strategy_id=s.runtime_id()):
                    sub_store.delete(sub.id)
                logger.info("已清理 %s (id=%s)", name, s.runtime_id())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cleanup", action="store_true", help="清理注入的测试策略")
    parser.add_argument(
        "--no-pull",
        action="store_true",
        help="不在扫描前刷新 5min 数据（默认刷新；网络抖时建议加 --no-pull）",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="不推送飞书（默认推送，便于端到端验证）",
    )
    args = parser.parse_args()

    if args.cleanup:
        _cleanup([d["name"] for d in ALL_DSLS])
        return 0

    # 1) 注入策略
    strat_store = get_strategy_store()
    sid_in_range = _ensure_strategy(strat_store, DSL_IN_RANGE)
    sid_above_269 = _ensure_strategy(strat_store, DSL_ABOVE_269)
    sid_above_5 = _ensure_strategy(strat_store, DSL_ABOVE_5)

    # 2) 订阅
    sub_store = get_sub_store()
    for sid in (sid_in_range, sid_above_269, sid_above_5):
        _ensure_subscription(sub_store, TARGET_CODE, sid)

    # 3) 跑扫描
    logger.info("=" * 60)
    logger.info("开始跑 intraday scan（target=%s）", TARGET_CODE)
    logger.info("=" * 60)
    stats = run_intraday_scan(
        granularity=Granularity.MIN_5,
        push=not args.no_push,
        pull_data_first=not args.no_pull,
    )
    logger.info(
        "scan 结果：触发=%d 拦截=%d 失败=%d 耗时=%.1fs",
        stats.triggered_passed,
        stats.triggered_blocked,
        stats.failed,
        stats.elapsed_seconds,
    )

    # 4) 对账：拉取今天该 3 条策略产生的所有信号
    all_sids = {sid_in_range, sid_above_269, sid_above_5}
    sigs = _list_today_signals_for_strategies(all_sids)

    by_strategy: dict[str, list[dict[str, Any]]] = {}
    for s in sigs:
        by_strategy.setdefault(s["strategy"], []).append(s)

    cases = [
        (sid_in_range, "smoke_in_range",  "BUY when 2.65<=close<=2.75",  ">=1 BUY"),
        (sid_above_269, "smoke_above_269", "BUY when close>=2.69",        ">=1 BUY"),
        (sid_above_5,   "smoke_above_5",   "BUY when close>5.0 (NEG)",    "0"),
    ]

    print()
    print("=" * 78)
    print(f"📊 对账结果（标的: {TARGET_CODE} {TARGET_NAME}，今天价格区间约 2.67–2.69）")
    print("=" * 78)

    rc = 0
    for sid, name, predicate, expectation in cases:
        sigs_for = by_strategy.get(sid, [])
        print(f"\n[{name}]  sid={sid}  谓词={predicate}")
        print(f"    期望 {expectation}  ·  实际 {len(sigs_for)} 条")
        for s in sigs_for:
            print(
                f"      · id={s['id']} {s['type']:<4} @ {s['price']:.2f}  "
                f"reason='{s['reason']}'  blocked={bool(s['blocked'])}  "
                f"risk_rule={s['risk_rule']}"
            )
        # 判定
        if expectation == "0":
            if len(sigs_for) > 0:
                print(f"    ❌ FAIL（反向控触发了，系统有误报）")
                rc = 1
            else:
                print(f"    ✅ PASS")
        else:
            buys = [s for s in sigs_for if s["type"] == "BUY"]
            if not buys:
                print(f"    ❌ FAIL（没拿到 BUY；可能是 dedup 压制 → --cleanup 后重跑）")
                rc = 1
            else:
                # 还要校验价格在 watchlist 实际范围内
                p = buys[0]["price"]
                if 2.5 <= p <= 3.0:
                    print(f"    ✅ PASS（成交价 {p:.2f} 落在合理区间）")
                else:
                    print(f"    ⚠️  PARTIAL（拿到 BUY 但价格 {p:.2f} 不在合理区间）")

    print("\n" + "=" * 78)
    if rc == 0:
        print("✅ 整体通过：策略按谓词精确响应今日实时行情，且无误报")
    else:
        print("❌ 整体失败，详见上方明细")

    print(
        "\n💡 当日去重会压制重复，复跑前清理：\n"
        "   .venv/bin/python -m scripts._smoke_realtime_signal --cleanup\n"
        "   sqlite3 data/signals.db \"DELETE FROM signals WHERE strategy IN "
        f"('{sid_in_range}','{sid_above_269}','{sid_above_5}')\""
    )
    return rc


if __name__ == "__main__":
    sys.exit(main())
