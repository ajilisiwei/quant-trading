"""Sprint 16-A 端到端冒烟：分钟级信号触发链路完整回放.

流程:
1. 用临时数据目录 + 临时 SQLite 隔离生产
2. 拷贝真实 600506 04-30 5min 数据到临时 dir
3. 写入一个简单 DSL（``ema(5) > 22.65`` BUY），promote
4. 在订阅表加 600506 × dsl_<id>，kind=intraday
5. 开启飞书 sandbox 模式
6. 模拟 9:35 → 15:00 每 5 分钟跑一次 intraday_signal_scan（target_time 推进）
7. 输出每根 bar 的扫描结果 + 最终 signals.db 内容 + sandbox buffer

不依赖网络（pull_data_first=False），可重复跑。
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _hr(s: str) -> None:
    print(f"\n{'=' * 70}\n{s}\n{'=' * 70}")


def main() -> int:
    # ---- 1. 隔离环境 ---- #
    tmp = Path(tempfile.mkdtemp(prefix="qt_intraday_"))
    print(f"临时工作目录: {tmp}")

    # 1.1 拷贝真实 5min 数据到临时 data/intraday/5min
    src_parquet = PROJECT_ROOT / "data" / "intraday" / "5min" / "600506.parquet"
    if not src_parquet.exists():
        print(f"❌ 真实数据不存在: {src_parquet}")
        return 1

    intra_dir = tmp / "intraday" / "5min"
    intra_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(src_parquet, intra_dir / "600506.parquet")
    print(f"✅ 拷贝真实数据到 {intra_dir / '600506.parquet'}")

    # 1.2 重定向 ParquetFeed 到临时 dir
    from data import feed as feed_mod
    from data.feed import ParquetFeed

    isolated_feed = ParquetFeed(base_dir=tmp)
    feed_mod._DEFAULT = isolated_feed

    # 1.3 隔离 watchlist / 订阅 / signal_store / strategy_store 到临时 SQLite
    from data import (
        signal_subscription_store as sub_mod,
        watchlist_store as wl_mod,
    )
    from signals import store as sig_store_mod

    wl_mod._DEFAULT = wl_mod.WatchlistStore(
        db_path=tmp / "watchlist.db",
        seed_config=tmp / "_no_seed.yaml",
    )
    wl_mod._DEFAULT.add(code="600506", name="统一股份")
    print("✅ watchlist 添加 600506")

    sub_mod._DEFAULT = sub_mod.SubscriptionStore(
        db_path=tmp / "signal_subscription.db"
    )

    sig_store_mod._DEFAULT = sig_store_mod.SignalStore(
        db_path=tmp / "signals.db"
    )

    # 1.4 隔离 LLM strategy store
    from llm.strategy import store as strat_mod

    strat_mod._default_store = strat_mod.StrategyStore(db_path=tmp / "llm.db")

    # 1.5 飞书沙盒模式
    os.environ["QT_FEISHU_SANDBOX"] = "1"
    os.environ.pop("QT_FEISHU_WEBHOOK", None)
    from signals import feishu as feishu_mod

    feishu_mod._SANDBOX_BUFFER.clear()  # 清掉先前 run 的残留
    print(f"✅ 飞书沙盒已启用 (is_sandbox={feishu_mod.is_sandbox()})")

    # ---- 2. 写一个会触发的 DSL 策略 ---- #
    # 14:35 起 ema(5) 逐步 > 22.65：
    #   14:35 ema5 ≈ 22.627  (no)
    #   14:40 ema5 ≈ 22.645  (no)
    #   14:45 ema5 ≈ 22.657  (yes)
    #   14:50 ema5 ≈ 22.674  (yes)
    #   ...
    dsl_payload = {
        "name": "test_breakout",
        "description": "测试用：5min EMA 突破阈值买入",
        "version": 1,
        "params": {"ema_period": 5, "buy_threshold": 22.65, "sell_threshold": 22.40},
        "entry": {
            "indicator": "ema",
            "period": 5,
            "op": ">",
            "value": 22.65,
        },
        "exit": {
            "indicator": "ema",
            "period": 5,
            "op": "<",
            "value": 22.40,
        },
        "position_sizing": {"type": "fixed_stake", "size": 100},
    }

    # 通过 store 直接保存（不走 LLM build）
    saved = strat_mod._default_store.save_new(
        name="test_breakout",
        description="测试用 5min EMA 突破",
        dsl=dsl_payload,
        explanation="临时测试",
    )
    strat_mod._default_store.mark_promoted(saved.id, True)
    runtime_id = saved.runtime_id()
    print(f"✅ DSL 策略写入 + promote: id={saved.id}, runtime_id={runtime_id}")

    # ---- 3. 添加订阅 ---- #
    sub = sub_mod._DEFAULT.upsert(
        code="600506", strategy_id=runtime_id, kind="intraday"
    )
    print(f"✅ 订阅创建: {sub.code} × {sub.strategy_id} kind={sub.kind} enabled={sub.enabled}")

    # ---- 4. 跑一遍订阅模式扫描 ---- #
    _hr("回放: 9:35 → 15:00 逐根 5min bar 加速扫描")

    df = pd.read_parquet(src_parquet)
    day_bars = df[df["date"].dt.date == pd.Timestamp("2026-04-30").date()]
    print(f"04-30 共 {len(day_bars)} 根 5min bar，开始扫描…\n")

    from data.granularity import Granularity
    from scripts.intraday_signal_scan import run as run_scan

    triggered_times: list[str] = []
    total_passed = 0

    for _, bar in day_bars.iterrows():
        ts = bar["date"].to_pydatetime()
        try:
            stats = run_scan(
                granularity=Granularity.MIN_5,
                push=True,
                pull_data_first=False,  # 关键：不调 pipeline
                target_time=ts,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"  ❌ {ts.strftime('%H:%M')} 扫描失败: {exc}")
            continue

        marker = "💥" if stats.triggered_passed > 0 else "  "
        print(
            f"  {marker} {ts.strftime('%H:%M')} | bars={stats.bars_loaded:3d} | "
            f"passed={stats.triggered_passed} blocked={stats.triggered_blocked} "
            f"warmup_short={stats.skipped_warmup} no_data={stats.skipped_no_data}"
        )
        if stats.triggered_passed > 0:
            triggered_times.append(ts.strftime("%H:%M"))
            total_passed += stats.triggered_passed

    # ---- 5. 验证 signals.db 内容 ---- #
    _hr("验证 signals.db 落库")
    intraday_rows = sig_store_mod._DEFAULT.list_signals(kind="intraday")
    print(f"signals.db kind=intraday 共 {len(intraday_rows)} 条")
    for r in intraday_rows[:6]:
        print(
            f"  • run_at={r.get('run_at')} | {r.get('type')} {r.get('code')} "
            f"@ {r.get('price')} | strategy={r.get('strategy')} | reason={r.get('reason')}"
        )
    if len(intraday_rows) > 6:
        print(f"  … +{len(intraday_rows) - 6} more")

    # ---- 6. 验证飞书沙盒推送 ---- #
    _hr("验证飞书沙盒推送")
    msgs = feishu_mod.sandbox_messages(limit=50)
    print(f"沙盒 buffer 共 {len(msgs)} 条消息")
    for m in msgs[:3]:
        title = (
            m.get("payload", {})
            .get("card", {})
            .get("header", {})
            .get("title", {})
            .get("content", "")
        )
        print(f"  • at={m.get('at', '?')} | title={title[:80]}")

    # ---- 结果汇总 ---- #
    _hr("结果汇总")
    failures: list[str] = []
    if total_passed == 0:
        failures.append("0 触发 — DSL 没命中（检查 ema 阈值 / 数据）")
    if len(intraday_rows) == 0:
        failures.append("signals.db 无落库")
    if len(msgs) == 0:
        failures.append("飞书 sandbox 无消息")

    print(f"  • 触发 bar 时段: {triggered_times}")
    print(f"  • 累计 triggered_passed: {total_passed}")
    print(f"  • signals.db 行数: {len(intraday_rows)}")
    print(f"  • sandbox 消息数: {len(msgs)}")

    if failures:
        print("\n❌ 失败:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("\n✅ 端到端流程通过")
    return 0


if __name__ == "__main__":
    import logging

    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    sys.exit(main())
