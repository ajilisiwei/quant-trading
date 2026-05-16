"""每日收盘后强制刷新 watchlist 全部股票的日线数据.

为什么需要：
    ``backtest/feed.py::load_backtrader_data`` 用懒加载 —— 只有在你跑回测/扫
    描时才会触发增量。如果某只股票一周没跑过，下次回测会一次性拉一周数据，
    用户可能等几秒才看到结果。本脚本主动维护 watchlist 全部股票的日线缓存
    保持最新。

调用：

    python -m scripts.refresh_daily_data                # 拉所有 watchlist
    python -m scripts.refresh_daily_data --codes 600506,000001
    python -m scripts.refresh_daily_data --lookback-days 365  # 起始日 = today - 365

调度建议（cron, A 股 15:00 收盘后留 30 分钟容错）::

    35 15 * * 1-5  cd /app && python -m scripts.refresh_daily_data

注意：
    - 非交易日跑也无害（会快速 noop，因为 last_date 已经是最新交易日）
    - 单只股票失败不影响其它（fail-soft），最后汇总打印 ok / failed 计数
    - 本脚本只拉日线，分钟级见 ``scripts/intraday_data_pipeline``
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, timedelta

from data.fetcher import fetch_daily
from data.storage import (
    get_data_last_date,
    get_stock_path,
    save_dataframe,
    stock_data_exists,
)
from data.watchlist_store import get_default_store
from utils.clock import today as clock_today

logger = logging.getLogger("refresh_daily_data")


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def refresh_one(code: str, start_date: str, end_date: str) -> str:
    """刷新单只股票的日线缓存到 ``end_date``.

    Returns:
        ``"ok"`` 拉到新数据并落盘 / ``"skip"`` 本地已是最新 / ``"empty"``
        akshare 返回空 / ``"fail"`` 异常（已 log）.
    """
    try:
        if stock_data_exists(code):
            last = get_data_last_date(code)
            from pandas import Timestamp

            target = Timestamp(end_date[:8] if len(end_date) == 8 else end_date)
            # 容差 5 天：周末 + 节假日（含国庆/春节）容易让 last 比 today 早 3-5 天，
            # 这种情况视为 "已是最新交易日数据"，跳过远端拉取。
            if last is not None and last >= target - timedelta(days=5):
                return "skip"

        df = fetch_daily(code, start_date=start_date, end_date=end_date, adjust="qfq")
        if df.empty:
            return "empty"
        save_dataframe(df, get_stock_path(code))
        logger.info("✓ %s 落盘 %d 行 (last=%s)", code, len(df), df["date"].max())
        return "ok"
    except Exception as exc:  # noqa: BLE001
        logger.warning("✗ %s 刷新失败: %s", code, exc)
        return "fail"


def main(
    codes: list[str] | None = None,
    lookback_days: int = 730,
    end_date: date | None = None,
) -> dict[str, int]:
    _setup_logging()

    end = end_date or clock_today()
    start = end - timedelta(days=lookback_days)
    start_str = start.strftime("%Y%m%d")
    end_str = end.strftime("%Y%m%d")

    if codes is None:
        watchlist = get_default_store().list_all()
        codes = [str(item["code"]) for item in watchlist]
        if not codes:
            logger.warning("watchlist 为空，无事可做")
            return {"total": 0, "ok": 0, "skip": 0, "empty": 0, "fail": 0}

    logger.info(
        "刷新 watchlist 日线 — %d 只股票，区间 %s ~ %s",
        len(codes), start_str, end_str,
    )

    counts: dict[str, int] = {"total": len(codes), "ok": 0, "skip": 0, "empty": 0, "fail": 0}
    for code in codes:
        status = refresh_one(code, start_str, end_str)
        counts[status] = counts.get(status, 0) + 1

    logger.info(
        "完成 —— ok=%d skip=%d empty=%d fail=%d (共 %d)",
        counts["ok"], counts["skip"], counts["empty"], counts["fail"], counts["total"],
    )
    return counts


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="刷新 watchlist 日线缓存")
    p.add_argument(
        "--codes",
        type=str,
        default=None,
        help="逗号分隔的 6 位代码列表；缺省 = 全 watchlist",
    )
    p.add_argument(
        "--lookback-days",
        type=int,
        default=730,
        help="回看天数（决定 start_date = today - N），默认 730 天 ≈ 2 年",
    )
    return p.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    code_list = (
        [c.strip() for c in args.codes.split(",") if c.strip()]
        if args.codes
        else None
    )
    result = main(codes=code_list, lookback_days=args.lookback_days)
    # cron 用：失败 > 0 时返回非零退出码
    sys.exit(0 if result["fail"] == 0 else 1)
