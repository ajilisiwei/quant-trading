"""Sprint 18 Phase B M1 · 涨停 / 跌停 / 炸板 / 强势 池每日 cron 入口.

每个交易日盘后 17:30（仅在 Phase B 后续接入 cron 时启用），跑一次本脚本：
  cd /app && python -m scripts.zt_pool_pipeline

落盘到 ``data/zt_pool/{YYYY-MM-DD}.parquet``（4 池合一，按 _kind 区分）。
"""

from __future__ import annotations

import argparse
import logging
import sys

import scripts  # noqa: F401  load .env

from utils.clock import today as clock_today

from data.zt_pool_fetcher import (
    fetch_dt_pool,
    fetch_strong_pool,
    fetch_zb_pool,
    fetch_zt_pool,
    industry_distribution,
    lianban_ladder,
    save_zt_pool_day,
    zb_rate,
)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("zt_pool_pipeline")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--date", help="指定交易日（YYYY-MM-DD 或 YYYYMMDD）；默认今天",
    )
    parser.add_argument("--quiet", action="store_true", help="静默模式，不打 summary")
    args = parser.parse_args()

    target = args.date or clock_today().isoformat()
    logger.info("开始抓涨跌停四池 date=%s", target)

    zt = fetch_zt_pool(target)
    dt = fetch_dt_pool(target)
    zb = fetch_zb_pool(target)
    strong = fetch_strong_pool(target)

    save_zt_pool_day(zt, dt, zb, strong)

    if not args.quiet:
        rate = zb_rate(zt, zb)
        ladder = lianban_ladder(zt)
        ind_dist = industry_distribution(zt)[:5]
        print()
        print("=" * 60)
        print(f"📊 {target} 涨跌停摘要")
        print("=" * 60)
        print(f"涨停 {len(zt.items):>3}  跌停 {len(dt.items):>3}  "
              f"炸板 {len(zb.items):>3}  强势 {len(strong.items):>3}  "
              f"炸板率 {rate*100:.1f}%" if rate is not None else "")
        print()
        print("连板梯队:")
        for k, v in ladder.items():
            print(f"  {k:<5} {len(v):>3}")
        print()
        print("涨停板块 Top 5:")
        for d in ind_dist:
            leaders = " / ".join(
                f"{l['name']}({l['lianban']}板)" for l in d["leaders"]
            )
            print(f"  {d['industry']:<10} {d['count']:>3}  龙头: {leaders}")

    return 0 if all(p.error is None for p in (zt, dt, zb, strong)) else 0


if __name__ == "__main__":
    sys.exit(main())
