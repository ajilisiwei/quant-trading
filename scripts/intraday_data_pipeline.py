"""分钟级行情数据增量更新（Sprint 16）.

每天收盘后 / 中午半场后 cron 触发一次，对 watchlist 全部股票拉指定粒度的
分钟 K 线，append + 去重落到 ``data/intraday/{period}/<code>.parquet``。

调用：

    python -m scripts.intraday_data_pipeline                  # 5min（默认）
    python -m scripts.intraday_data_pipeline --period 15min   # 其他粒度
    python -m scripts.intraday_data_pipeline --codes 600506,002245
    python -m scripts.intraday_data_pipeline --lookback-days 30  # 拉最近 30 天

调度建议（cron）::

    40 15 * * 1-5 cd /opt/quant && .venv/bin/python -m scripts.intraday_data_pipeline

Env：
- ``QT_INTRADAY_PERIOD``：默认粒度（``5min`` / ``15min`` / ``30min`` / ``60min``）
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pandas as pd

from data.fetcher import fetch_kline
from data.granularity import Granularity
from data.storage import load_dataframe, save_dataframe
from utils.clock import today as clock_today

logger = logging.getLogger(__name__)


# 默认回看（分钟级数据较稠密，30 天 ≈ 1500 根 5min bar，够大多数策略 warmup）
DEFAULT_LOOKBACK_DAYS = 30


@dataclass(frozen=True)
class IntradayPipelineStats:
    """单次 pipeline 跑完的统计."""

    period: str
    total: int
    fetched: int
    appended: int
    skipped_empty: int
    failed: int
    failed_codes: tuple[str, ...]

    def as_dict(self) -> dict:
        return {
            "period": self.period,
            "total": self.total,
            "fetched": self.fetched,
            "appended": self.appended,
            "skipped_empty": self.skipped_empty,
            "failed": self.failed,
            "failed_codes": self.failed_codes,
        }


def _load_watchlist_codes() -> list[str]:
    """从 SQLite watchlist 取代码列表."""
    from data.watchlist_store import get_default_store

    items = get_default_store().list_all()
    return [str(it["code"]) for it in items]


def _merge_and_dedup(
    code: str,
    granularity: Granularity,
    new_df: pd.DataFrame,
) -> tuple[int, int]:
    """把 new_df 增量追加到对应 parquet（按 ``date`` 去重）.

    :returns: (合并后总条数, 本次新增条数)
    """
    path = granularity.storage_path(code)
    if path.exists():
        try:
            existing = load_dataframe(path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("加载旧 parquet 失败 %s: %s — 视为重头写", path, exc)
            existing = pd.DataFrame(columns=new_df.columns)
        existing["date"] = pd.to_datetime(existing["date"])
        new_df["date"] = pd.to_datetime(new_df["date"])
        merged = (
            pd.concat([existing, new_df], ignore_index=True)
            .drop_duplicates(subset=["date"], keep="last")
            .sort_values("date")
            .reset_index(drop=True)
        )
        appended = len(merged) - len(existing)
    else:
        new_df["date"] = pd.to_datetime(new_df["date"])
        merged = new_df.sort_values("date").reset_index(drop=True)
        appended = len(merged)
    save_dataframe(merged, path)
    return len(merged), appended


def _fetch_and_save_one(
    code: str,
    granularity: Granularity,
    start_date: str,
    end_date: str,
    adjust: str,
) -> tuple[str, int, int]:
    """单股一次拉取 + 落盘。返回 ``(code, total_after, appended)`` 或抛异常."""
    df = fetch_kline(
        code,
        granularity=granularity,
        start_date=start_date,
        end_date=end_date,
        adjust=adjust,
    )
    if df.empty:
        return (code, 0, 0)
    total, appended = _merge_and_dedup(code, granularity, df)
    return (code, total, appended)


def run(
    *,
    granularity: Granularity = Granularity.MIN_5,
    codes: list[str] | None = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    adjust: str = "qfq",
    workers: int = 4,
) -> IntradayPipelineStats:
    """跑一次分钟级数据增量同步."""
    if granularity == Granularity.DAILY:
        raise ValueError("intraday_data_pipeline 只支持分钟级粒度")

    today = clock_today()
    start = (today - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    end = today.strftime("%Y-%m-%d")

    if codes is None:
        codes = _load_watchlist_codes()
    if not codes:
        logger.warning("watchlist 为空，跳过")
        return IntradayPipelineStats(
            period=granularity.value, total=0, fetched=0,
            appended=0, skipped_empty=0, failed=0, failed_codes=(),
        )

    logger.info(
        "开始拉分钟级数据 period=%s codes=%d lookback=%dd 区间=%s ~ %s",
        granularity.value, len(codes), lookback_days, start, end,
    )

    fetched = 0
    appended_total = 0
    skipped_empty = 0
    failed_codes: list[str] = []

    started = time.perf_counter()

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {
            ex.submit(
                _fetch_and_save_one, code, granularity, start, end, adjust,
            ): code
            for code in codes
        }
        for fut in as_completed(futures):
            code = futures[fut]
            try:
                _, total_after, appended = fut.result()
                if total_after == 0:
                    skipped_empty += 1
                else:
                    fetched += 1
                    appended_total += appended
                    logger.info(
                        "  ✓ %s: 总 %d 行 (本次新增 %d)",
                        code, total_after, appended,
                    )
            except Exception as exc:  # noqa: BLE001
                failed_codes.append(code)
                logger.warning("  ✗ %s: %s", code, exc)

    elapsed = time.perf_counter() - started

    stats = IntradayPipelineStats(
        period=granularity.value,
        total=len(codes),
        fetched=fetched,
        appended=appended_total,
        skipped_empty=skipped_empty,
        failed=len(failed_codes),
        failed_codes=tuple(failed_codes),
    )
    logger.info(
        "intraday pipeline 完成 period=%s 总 %d / 拉到 %d / 跳过 %d / 失败 %d / 总新增 bar %d / 耗时 %.1fs",
        granularity.value, stats.total, stats.fetched, stats.skipped_empty,
        stats.failed, stats.appended, elapsed,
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
        help="K 线粒度 (1min / 5min / 15min / 30min / 60min)，默认 5min",
    )
    p.add_argument(
        "--codes", default="", help="逗号分隔的代码列表（默认 = watchlist）",
    )
    p.add_argument(
        "--lookback-days", type=int, default=DEFAULT_LOOKBACK_DAYS,
    )
    p.add_argument("--adjust", default="qfq", choices=["qfq", "hfq", ""])
    p.add_argument("--workers", type=int, default=4)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    args = _parse_args(argv)
    granularity = Granularity.from_str(args.period)
    codes_arg = args.codes.strip()
    codes = [c.strip() for c in codes_arg.split(",") if c.strip()] or None

    stats = run(
        granularity=granularity,
        codes=codes,
        lookback_days=args.lookback_days,
        adjust=args.adjust,
        workers=args.workers,
    )
    return 0 if stats.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
