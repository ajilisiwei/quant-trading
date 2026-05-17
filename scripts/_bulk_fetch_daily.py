"""一次性 / 维护脚本：批量拉取大池子的日线数据 (>= 500 只).

策略：

1. 通过 akshare 拉取以下指数成分（去重后约 1100 只）：

   - 沪深 300 (``index_stock_cons_csindex('000300')``) — 大盘蓝筹
   - 创业板指 (``index_stock_cons('399006')``) — 100 只
   - 科创 50 (``index_stock_cons('000688')``) — 50 只
   - 中证 500 (``index_stock_cons_csindex('000905')``) — 中盘

2. 按 [HS300, CYB, KC50, CSI500] 顺序去重，截断到 ``--limit``（默认 500）。
3. 串行调用 ``data.fetcher.fetch_daily``（akshare/curl_cffi 多线程不安全）。
4. 每只之间限速 ``--rate`` 秒（默认 0.3s）规避 sina 限流。
5. 已存在且 ``last_date`` >= 今天 - 5 日的跳过。
6. 失败 code 追加到 ``data/daily/_fetch_failed.log``。
7. 进度条用 stdlib 简单实现（不依赖 tqdm）。

用法::

    .venv/bin/python -m scripts._bulk_fetch_daily               # 默认 500
    .venv/bin/python -m scripts._bulk_fetch_daily --limit 800   # 拉前 800
    .venv/bin/python -m scripts._bulk_fetch_daily --codes 600519,000001 --rate 0.5

注意：500 只 × 0.3s ≈ 150s 限速 + 实际 IO（每只约 1-2s）≈ 总耗时 20-40 分钟。
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

from data.fetcher import fetch_daily
from data.storage import (
    get_data_last_date,
    get_stock_path,
    save_dataframe,
    stock_data_exists,
)
from utils.clock import today as clock_today

logger = logging.getLogger("bulk_fetch_daily")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DAILY_DIR = PROJECT_ROOT / "data" / "daily"
FAIL_LOG = DAILY_DIR / "_fetch_failed.log"

# A 股个股代码前缀（与 api.routers.market._INDIVIDUAL_STOCK_PREFIXES 保持一致）
_INDIVIDUAL_STOCK_PREFIXES = ("60", "00", "30", "68")


def _setup_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _is_valid_a_share(code: str) -> bool:
    """6 位数字 + 主流前缀 (60/00/30/68)."""
    return (
        code.isdigit()
        and len(code) == 6
        and code[:2] in _INDIVIDUAL_STOCK_PREFIXES
    )


def collect_universe(limit: int = 500) -> list[str]:
    """按优先级拉指数成分，去重 + 截断到 ``limit``."""
    import akshare as ak

    buckets: list[tuple[str, list[str]]] = []

    try:
        df = ak.index_stock_cons_csindex(symbol="000300")
        codes = [str(c).strip() for c in df["成分券代码"].tolist()]
        buckets.append(("HS300", codes))
        logger.info("HS300: %d", len(codes))
    except Exception as exc:  # noqa: BLE001
        logger.warning("HS300 拉取失败: %s", exc)

    try:
        df = ak.index_stock_cons(symbol="399006")
        codes = [str(c).strip() for c in df["品种代码"].tolist()]
        buckets.append(("CYB", codes))
        logger.info("CYB: %d", len(codes))
    except Exception as exc:  # noqa: BLE001
        logger.warning("CYB 拉取失败: %s", exc)

    try:
        df = ak.index_stock_cons(symbol="000688")
        codes = [str(c).strip() for c in df["品种代码"].tolist()]
        buckets.append(("KC50", codes))
        logger.info("KC50: %d", len(codes))
    except Exception as exc:  # noqa: BLE001
        logger.warning("KC50 拉取失败: %s", exc)

    try:
        df = ak.index_stock_cons_csindex(symbol="000905")
        codes = [str(c).strip() for c in df["成分券代码"].tolist()]
        buckets.append(("CSI500", codes))
        logger.info("CSI500: %d", len(codes))
    except Exception as exc:  # noqa: BLE001
        logger.warning("CSI500 拉取失败: %s", exc)

    seen: set[str] = set()
    out: list[str] = []
    for name, codes in buckets:
        added = 0
        for c in codes:
            if not _is_valid_a_share(c) or c in seen:
                continue
            seen.add(c)
            out.append(c)
            added += 1
            if len(out) >= limit:
                logger.info("达到 limit=%d (停在 %s)", limit, name)
                return out
        logger.info("%s 贡献 %d 只新代码 (累计 %d)", name, added, len(out))
    return out


def should_skip(code: str, today_ts: datetime, freshness_days: int = 5) -> bool:
    """已存在且 last_date >= today - freshness_days 视为最新，跳过."""
    if not stock_data_exists(code):
        return False
    last = get_data_last_date(code)
    if last is None:
        return False
    # last 是 pandas Timestamp
    last_date = last.to_pydatetime().date() if hasattr(last, "to_pydatetime") else last.date()
    target = today_ts.date() - timedelta(days=freshness_days)
    return last_date >= target


def append_fail_log(code: str, reason: str) -> None:
    DAILY_DIR.mkdir(parents=True, exist_ok=True)
    with FAIL_LOG.open("a", encoding="utf-8") as fh:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        fh.write(f"{ts}\t{code}\t{reason}\n")


def fetch_one(code: str, start_date: str, end_date: str) -> str:
    """单只拉取，返回 ``ok|empty|fail``."""
    try:
        df = fetch_daily(code, start_date=start_date, end_date=end_date, adjust="qfq")
    except Exception as exc:  # noqa: BLE001
        logger.warning("✗ %s 拉取异常: %s", code, exc)
        append_fail_log(code, f"exception: {exc}")
        return "fail"
    if df.empty:
        append_fail_log(code, "empty")
        return "empty"
    try:
        save_dataframe(df, get_stock_path(code))
    except Exception as exc:  # noqa: BLE001
        logger.warning("✗ %s 落盘失败: %s", code, exc)
        append_fail_log(code, f"save: {exc}")
        return "fail"
    return "ok"


def _progress_bar(i: int, total: int, code: str, status: str, width: int = 30) -> None:
    pct = i / total if total else 1.0
    filled = int(pct * width)
    bar = "#" * filled + "-" * (width - filled)
    sys.stderr.write(
        f"\r[{bar}] {i}/{total} ({pct*100:5.1f}%) last={code} {status:<5}"
    )
    sys.stderr.flush()
    if i == total:
        sys.stderr.write("\n")


def run(
    codes: Iterable[str],
    *,
    lookback_days: int = 730,
    rate: float = 0.3,
    freshness_days: int = 5,
) -> dict[str, int]:
    codes_list = list(codes)
    today = clock_today()
    today_ts = datetime.combine(today, datetime.min.time())
    start = (today_ts - timedelta(days=lookback_days)).strftime("%Y%m%d")
    end = today_ts.strftime("%Y%m%d")

    counts = {"total": len(codes_list), "ok": 0, "skip": 0, "empty": 0, "fail": 0}
    logger.info(
        "开始批量拉取 — %d 只，区间 %s~%s，rate=%.2fs",
        len(codes_list), start, end, rate,
    )

    for i, code in enumerate(codes_list, 1):
        if should_skip(code, today_ts, freshness_days=freshness_days):
            counts["skip"] += 1
            _progress_bar(i, len(codes_list), code, "skip")
            continue
        status = fetch_one(code, start, end)
        counts[status] = counts.get(status, 0) + 1
        _progress_bar(i, len(codes_list), code, status)
        if rate > 0 and i < len(codes_list):
            time.sleep(rate)

    logger.info(
        "批量拉取完成 — ok=%d skip=%d empty=%d fail=%d (共 %d)",
        counts["ok"], counts["skip"], counts["empty"], counts["fail"], counts["total"],
    )
    if counts["fail"] or counts["empty"]:
        logger.info("失败 / 空 code 已记入 %s", FAIL_LOG)
    return counts


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--limit", type=int, default=500,
        help="批量拉取上限（按 HS300→CYB→KC50→CSI500 顺序去重后取前 N，默认 500）",
    )
    p.add_argument(
        "--lookback-days", type=int, default=730,
        help="回看天数（默认 730 = 2 年）",
    )
    p.add_argument(
        "--rate", type=float, default=0.3,
        help="每只之间睡眠秒数，规避 sina 限流（默认 0.3）",
    )
    p.add_argument(
        "--freshness-days", type=int, default=5,
        help="本地 last_date >= today - N 视为最新，跳过（默认 5，容忍周末/节假日）",
    )
    p.add_argument(
        "--codes", type=str, default=None,
        help="逗号分隔代码（指定则跳过指数 universe 收集）",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    _setup_logging()
    args = _build_parser().parse_args(argv)
    if args.codes:
        codes = [c.strip() for c in args.codes.split(",") if c.strip()]
        codes = [c for c in codes if _is_valid_a_share(c)]
    else:
        codes = collect_universe(limit=args.limit)
    if not codes:
        logger.error("universe 为空，退出")
        return 2
    result = run(
        codes,
        lookback_days=args.lookback_days,
        rate=args.rate,
        freshness_days=args.freshness_days,
    )
    return 0 if result["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
