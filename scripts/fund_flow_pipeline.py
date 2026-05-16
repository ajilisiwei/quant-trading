"""Sprint 18 Phase B M1 · 资金流向每日 cron 入口（北向 + 个股 + 板块）.

每个交易日盘后 17:30 跑一次：
  cd /app && python -m scripts.fund_flow_pipeline
"""

from __future__ import annotations

import argparse
import logging
import sys

import scripts  # noqa: F401  load .env

from utils.clock import today as clock_today

from data.fund_flow_fetcher import (
    fetch_individual_flow,
    fetch_north_flow_today,
    fetch_sector_flow,
    main_money_flow_bottom,
    main_money_flow_top,
    save_individual_flow,
    save_north_flow,
    save_sector_flow,
    sector_money_flow_top,
)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("fund_flow_pipeline")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    target = args.date or clock_today().isoformat()
    logger.info("开始抓资金流向 date=%s", target)

    # 1. 北向资金
    north = fetch_north_flow_today(target)
    save_north_flow(north)

    # 2. 个股资金流入排行
    individual = fetch_individual_flow(target)
    save_individual_flow(individual)

    # 3. 板块资金流（行业 + 概念）
    industry_flow = fetch_sector_flow(target, sector_type="行业资金流")
    save_sector_flow(industry_flow, sector_type="industry")

    concept_flow = fetch_sector_flow(target, sector_type="概念资金流")
    save_sector_flow(concept_flow, sector_type="concept")

    if not args.quiet:
        print()
        print("=" * 60)
        print(f"💰 {target} 资金流向摘要")
        print("=" * 60)
        if north.today_net_inflow_yi is not None:
            print(f"北向: 沪 {north.sh_net_inflow_yi or 0:+.2f} 亿 / "
                  f"深 {north.sz_net_inflow_yi or 0:+.2f} 亿 / "
                  f"合计 {north.today_net_inflow_yi:+.2f} 亿  ({north.trend})")
            if north.last_5d_net_inflow_yi is not None:
                print(f"近 5 日累计: {north.last_5d_net_inflow_yi:+.2f} 亿")
        else:
            print(f"北向: 数据未取到（盘中可能未更新）")

        print()
        print("主力资金净流入 Top 5:")
        for it in main_money_flow_top(individual, 5):
            net = (it.get("今日主力净流入-净额") or 0) / 1e8
            print(f"  {it.get('代码')} {it.get('名称'):<10} "
                  f"{net:+6.2f} 亿  ({it.get('今日主力净流入-净占比') or 0:+5.2f}%)  "
                  f"涨 {it.get('今日涨跌幅') or 0:+5.2f}%")
        print()
        print("主力资金净流出 Top 5:")
        for it in main_money_flow_bottom(individual, 5):
            net = (it.get("今日主力净流入-净额") or 0) / 1e8
            print(f"  {it.get('代码')} {it.get('名称'):<10} "
                  f"{net:+6.2f} 亿  ({it.get('今日主力净流入-净占比') or 0:+5.2f}%)")
        print()
        print("行业板块净流入 Top 5:")
        for it in sector_money_flow_top(industry_flow, 5):
            print(f"  {it.get('名称', '?'):<12} 净流入 {it['_net_flow']/1e8:+6.2f} 亿")

    return 0


if __name__ == "__main__":
    sys.exit(main())
