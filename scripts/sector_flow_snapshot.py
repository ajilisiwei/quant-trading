"""板块资金流快照入库.

每日 15:30 跑一次，把行业 / 概念 × 今日 / 5日 / 10日 各 80 条榜单存档到
``llm.db::sector_flow_snapshots``，用于趋势折线和轮动雷达。

调用::

    python -m scripts.sector_flow_snapshot
    python -m scripts.sector_flow_snapshot --kinds industry --windows today,5d

cron 示例（A 股 15:00 收盘，盘后 15:30 拉取最稳定）::

    30 15 * * 1-5 cd /opt/quant && .venv/bin/python -m scripts.sector_flow_snapshot \\
        >> /var/log/quant/sector_flow.log 2>&1

退出码：``0`` 成功，``1`` 全部子任务失败（局部失败仍是 0，便于 cron 不发噪）。
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime

from data import news_fetcher
from llm.session import get_session_store

logger = logging.getLogger(__name__)


_VALID_KIND = {"industry", "concept"}
_VALID_WINDOW = {"today", "5d", "10d"}


def main() -> int:
    parser = argparse.ArgumentParser(description="板块资金流快照入库")
    parser.add_argument(
        "--kinds", default="industry,concept",
        help="逗号分隔: industry,concept (默认全跑)",
    )
    parser.add_argument(
        "--windows", default="today,5d,10d",
        help="逗号分隔: today,5d,10d (默认全跑)",
    )
    parser.add_argument(
        "--top", type=int, default=80,
        help="每组拉取条数 (默认 80)",
    )
    parser.add_argument(
        "--date", default=None,
        help="覆盖 snapshot_date (YYYY-MM-DD，默认 today)",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s :: %(message)s",
    )

    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    windows = [w.strip() for w in args.windows.split(",") if w.strip()]
    bad_k = [k for k in kinds if k not in _VALID_KIND]
    bad_w = [w for w in windows if w not in _VALID_WINDOW]
    if bad_k:
        logger.error("非法 kinds: %s", bad_k)
        return 2
    if bad_w:
        logger.error("非法 windows: %s", bad_w)
        return 2

    snapshot_date = args.date or datetime.now().strftime("%Y-%m-%d")
    store = get_session_store()

    total_rows = 0
    successes = 0
    skipped_degraded = 0
    failures: list[tuple[str, str, str]] = []
    for kind in kinds:
        for window in windows:
            try:
                payload = news_fetcher.fetch_sector_flow_rank(
                    kind=kind, window=window, top=args.top,
                )
                # 跳过降级数据（Sina 没主力净流入，入库会污染历史折线）
                if payload.get("degraded"):
                    logger.warning(
                        "snapshot %s/%s SKIPPED degraded source=%s err=%s",
                        kind, window,
                        payload.get("source"),
                        (payload.get("error") or "")[:100],
                    )
                    skipped_degraded += 1
                    continue
                items = payload.get("items") or []
                n = store.save_sector_snapshots(
                    snapshot_date=snapshot_date,
                    kind=kind,
                    window=window,
                    as_of=str(payload.get("as_of", "")),
                    items=items,
                    source=str(payload.get("source", "east_money")),
                )
                logger.info(
                    "snapshot %s/%s ok rows=%d source=%s as_of=%s",
                    kind, window, n, payload.get("source"), payload.get("as_of"),
                )
                total_rows += n
                successes += 1
            except Exception as exc:  # noqa: BLE001
                logger.exception("snapshot %s/%s failed", kind, window)
                failures.append((kind, window, str(exc)[:200]))

    logger.info(
        "done date=%s total_rows=%d ok=%d/%d skipped_degraded=%d failures=%d",
        snapshot_date, total_rows, successes, len(kinds) * len(windows),
        skipped_degraded, len(failures),
    )
    # successes == 0 且全是 degraded 也算 fail（让 cron 日志能发现东财长期挂）
    if successes == 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
