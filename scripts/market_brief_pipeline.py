"""Sprint 18 Phase B M2 · 市场速览 cron 入口.

每个交易日盘后 17:30 跑一次（17:30 龙虎榜尚未出，可推迟到 18:00；本脚本
本身串行 fetch zt_pool / lhb / fund_flow → 调聚合层 → 落盘 JSON）。

::

    cd /app && python -m scripts.market_brief_pipeline --enrich-top 20

也可以指定历史日：

::

    python -m scripts.market_brief_pipeline --date 2026-04-30 --enrich-top 8 --quiet

落盘：``data/market_brief/{YYYY-MM-DD}.json`` —— 一份完整
:class:`MarketBriefSnapshot`（含 KPI + raw 表 + sources_status）。
"""

from __future__ import annotations

import argparse
import logging
import sys

import scripts  # noqa: F401  load .env

from analytics.market_brief import build_market_snapshot, save_snapshot
from utils.clock import today as clock_today
from data.fund_flow_fetcher import (
    fetch_individual_flow,
    fetch_north_flow_today,
    fetch_sector_flow,
    save_individual_flow,
    save_north_flow,
    save_sector_flow,
)
from data.lhb_fetcher import fetch_lhb_day, save_lhb_day
from data.zt_pool_fetcher import (
    fetch_dt_pool,
    fetch_strong_pool,
    fetch_zb_pool,
    fetch_zt_pool,
    save_zt_pool_day,
)


logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("market_brief_pipeline")


def _ensure_zt_pool(target: str) -> None:
    """跑 M1 zt_pool fetcher 并落盘（4 池合一 parquet）."""
    logger.info("zt_pool fetch start (%s)", target)
    zt = fetch_zt_pool(target)
    dt = fetch_dt_pool(target)
    zb = fetch_zb_pool(target)
    strong = fetch_strong_pool(target)
    save_zt_pool_day(zt, dt, zb, strong)
    logger.info(
        "zt_pool: zt=%d dt=%d zb=%d strong=%d",
        len(zt.items), len(dt.items), len(zb.items), len(strong.items),
    )


def _ensure_lhb(target: str, enrich_top_n: int) -> None:
    logger.info("lhb fetch start (%s, enrich_top_n=%d)", target, enrich_top_n)
    lhb = fetch_lhb_day(target, enrich_top_n=enrich_top_n)
    save_lhb_day(lhb)
    logger.info("lhb: total=%d famous=%d", len(lhb.items), lhb.famous_seat_count)


def _ensure_fund_flow(target: str) -> None:
    logger.info("fund_flow fetch start (%s)", target)
    north = fetch_north_flow_today(target)
    save_north_flow(north)
    individual = fetch_individual_flow(target)
    save_individual_flow(individual)
    industry_flow = fetch_sector_flow(target, sector_type="行业资金流")
    save_sector_flow(industry_flow, sector_type="industry")
    concept_flow = fetch_sector_flow(target, sector_type="概念资金流")
    save_sector_flow(concept_flow, sector_type="concept")
    logger.info(
        "fund_flow: north_today=%s individual=%d industry=%d concept=%d",
        north.today_net_inflow_yi, len(individual.items),
        len(industry_flow.items), len(concept_flow.items),
    )


def _print_summary(target: str, snap) -> None:  # type: ignore[no-untyped-def]
    """终端摘要：KPI + 数据健康度."""
    print()
    print("=" * 64)
    print(f"📊 {target} 市场速览摘要")
    print("=" * 64)
    print(f"涨停 {snap.market_breadth.zt_count:>3}  "
          f"跌停 {snap.market_breadth.dt_count:>3}  "
          f"炸板 {snap.market_breadth.zb_count:>3}  "
          f"炸板率 {(snap.market_breadth.zb_rate_pct or 0):.1f}%")
    print(f"涨家 {snap.market_breadth.advance:>4} / 跌家 {snap.market_breadth.decline:>4}")
    if snap.indices:
        print()
        print("大盘指数:")
        for idx in snap.indices:
            print(f"  {idx.code} {idx.name:<8} "
                  f"{(idx.close or 0):>10.2f}  {(idx.change_pct or 0):+5.2f}%  "
                  f"成交 {(idx.volume_yi or 0):>7.1f}亿")
    nf = snap.north_flow
    if nf.today_net_inflow_yi is not None:
        print()
        print(f"北向: 沪 {(nf.sh_net_inflow_yi or 0):+.2f}亿 / "
              f"深 {(nf.sz_net_inflow_yi or 0):+.2f}亿 / "
              f"合计 {nf.today_net_inflow_yi:+.2f}亿  ({nf.trend})")
    if snap.zt_pool.ladder:
        print()
        print("连板梯队:")
        for it in snap.zt_pool.ladder:
            print(f"  {it.level:<5} {it.count:>3}")
    if snap.lhb.total:
        print()
        print(f"龙虎榜: {snap.lhb.total} 只  含知名席位 {snap.lhb.famous_seat_count} 条  "
              f"机构净额 {snap.lhb.institution_net_buy_yi - snap.lhb.institution_net_sell_yi:+.2f} 亿")
    print()
    print(f"情绪: {snap.sentiment.label}  ({snap.sentiment.score}/100)")
    print()
    print("数据源状态:")
    for k, v in sorted(snap.sources_status.items()):
        flag = "✅" if v in ("ok", "cached") else ("⚠️ " if v.startswith("partial") or v == "empty" else "❌")
        print(f"  {flag} {k:<20} {v}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="目标日期 YYYY-MM-DD；默认今天")
    parser.add_argument(
        "--enrich-top", type=int, default=20,
        help="龙虎榜对净买额 Top N enrich 营业部明细；默认 20",
    )
    parser.add_argument("--quiet", action="store_true", help="静默模式，不打 summary")
    parser.add_argument(
        "--skip-fetch", action="store_true",
        help="跳过 M1 fetcher 落盘步骤，直接走聚合（仅当 parquet 已存在时使用）",
    )
    args = parser.parse_args()

    target = args.date or clock_today().isoformat()
    logger.info("market_brief pipeline start: target=%s", target)

    # 1. 跑 M1 三件 fetcher 落盘
    if not args.skip_fetch:
        try:
            _ensure_zt_pool(target)
        except Exception as exc:  # noqa: BLE001
            logger.warning("zt_pool 跑失败（忽略，继续聚合）: %s", exc)
        try:
            _ensure_lhb(target, enrich_top_n=args.enrich_top)
        except Exception as exc:  # noqa: BLE001
            logger.warning("lhb 跑失败（忽略，继续聚合）: %s", exc)
        try:
            _ensure_fund_flow(target)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fund_flow 跑失败（忽略，继续聚合）: %s", exc)

    # 2. 聚合 + 落盘
    snap = build_market_snapshot(target, enrich_top_n=0)  # 已在 M1 enrich 过
    save_snapshot(snap)
    logger.info("market_brief snapshot saved (%s)", target)

    # 3. 打 summary
    if not args.quiet:
        _print_summary(target, snap)

    return 0


if __name__ == "__main__":
    sys.exit(main())
