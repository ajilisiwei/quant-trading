"""Sprint 18 Phase B M1 · 龙虎榜每日 cron 入口.

每个交易日盘后 18:00（龙虎榜 17:30 才出，错峰）跑一次：
  cd /app && python -m scripts.lhb_pipeline

落盘到 ``data/lhb/{YYYY-MM-DD}.parquet``，含席位白名单匹配后的 famous_seat。
"""

from __future__ import annotations

import argparse
import logging
import sys

import scripts  # noqa: F401  load .env

from utils.clock import today as clock_today

from data.lhb_fetcher import (
    famous_seat_active_today,
    fetch_lhb_day,
    institution_net_position,
    save_lhb_day,
    top_net_buy,
)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("lhb_pipeline")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--date", help="指定交易日（YYYY-MM-DD 或 YYYYMMDD）；默认今天",
    )
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument(
        "--enrich-top", type=int, default=20,
        help="对净买额 Top N 调单股营业部明细做席位 enrich（每次 ~1-2s，"
             "默认 20 → ~20-40s 总耗时）",
    )
    args = parser.parse_args()

    target = args.date or clock_today().isoformat()
    logger.info("开始抓龙虎榜 date=%s enrich_top=%d", target, args.enrich_top)

    lhb = fetch_lhb_day(target, enrich_top_n=args.enrich_top)
    save_lhb_day(lhb)

    if not args.quiet:
        net_top = top_net_buy(lhb, n=5)
        famous = famous_seat_active_today(lhb)
        inst = institution_net_position(lhb)
        print()
        print("=" * 60)
        print(f"📊 {target} 龙虎榜摘要")
        print("=" * 60)
        print(f"上榜: {len(lhb.items)} 只 · 含知名席位活动: {lhb.famous_seat_count} 条")
        print(f"机构席位: 净买 {inst['institution_net_buy']/1e8:.2f} 亿 / "
              f"净卖 {inst['institution_net_sell']/1e8:.2f} 亿 / "
              f"净额 {inst['institution_net_total']/1e8:+.2f} 亿")
        print()
        print("净买额 Top 5:")
        for it in net_top:
            print(f"  {it.get('代码'):<7} {(it.get('名称') or ''):<10}  "
                  f"净买 {(it.get('龙虎榜净买额') or 0)/1e8:>+6.2f} 亿  "
                  f"涨幅 {it.get('涨跌幅') or 0:+5.2f}%  "
                  f"原因: {(it.get('上榜原因') or '')[:30]}")
        if famous:
            print()
            print(f"知名席位活动:")
            for it in famous[:8]:
                seat = it.get("famous_seat") or {}
                print(f"  {it.get('代码'):<7} {(it.get('名称') or ''):<10}  "
                      f"[{seat.get('alias') or '?'}] {seat.get('type') or '?'}  "
                      f"净买 {(it.get('龙虎榜净买额') or 0)/1e8:+.2f} 亿")

    return 0 if lhb.error is None else 0


if __name__ == "__main__":
    sys.exit(main())
