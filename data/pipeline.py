"""一站式数据下载入口.

封装"获取列表 → 并发下载 → 落地 Parquet"的标准流程。
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

import pandas as pd
from tqdm import tqdm

from config.settings import get_settings
from data.fetcher import fetch_daily, fetch_stock_list
from data.storage import (
    get_data_last_date,
    get_stock_path,
    save_dataframe,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DownloadStats:
    """批量下载结果统计."""

    total: int
    success: int
    skipped: int
    failed: int
    failed_codes: tuple[str, ...]

    def as_dict(self) -> dict[str, int | tuple[str, ...]]:
        return {
            "total": self.total,
            "success": self.success,
            "skipped": self.skipped,
            "failed": self.failed,
            "failed_codes": self.failed_codes,
        }


def _should_skip(stock_code: str, start_date: str) -> bool:
    """根据已有数据判断是否跳过下载.

    跳过条件：本地文件存在且最新一条交易日 ``>= start_date``。
    """
    last = get_data_last_date(stock_code)
    if last is None:
        return False
    threshold = pd.to_datetime(start_date, format="%Y%m%d")
    return last >= threshold


def _download_one(
    stock_code: str,
    start_date: str,
    end_date: str,
) -> str:
    """下载单只股票数据并落地，返回状态字符串.

    :returns: ``"ok"`` / ``"skipped"`` / ``"empty"`` 三种之一。
        失败时抛出异常由调用方捕获。
    """
    if _should_skip(stock_code, start_date):
        return "skipped"

    df = fetch_daily(stock_code, start_date=start_date, end_date=end_date)
    if df.empty:
        return "empty"

    save_dataframe(df, get_stock_path(stock_code))
    return "ok"


def download_all_stocks(
    start_date: str,
    end_date: str,
    max_workers: int | None = None,
    stock_codes: list[str] | None = None,
) -> DownloadStats:
    """批量下载 A 股日线数据.

    :param start_date: 起始日期（``YYYYMMDD``）。
    :param end_date: 结束日期（``YYYYMMDD``）。
    :param max_workers: 并发数，默认取配置中的 :attr:`Settings.max_workers`。
        注意：macOS 上 curl_cffi 的 mini_racer 引擎不支持多线程，
        设为 1 可避免崩溃。后续可迁移到 HTTPX/requests 替代。
    :param stock_codes: 指定下载的股票代码列表；为 ``None`` 时下载全部 A 股。
    :returns: :class:`DownloadStats` 统计结果。
    """
    settings = get_settings()
    workers = max_workers if max_workers is not None else settings.max_workers

    if stock_codes is None:
        logger.info("获取全市场股票列表…")
        stock_list = fetch_stock_list(with_industry=False)
        codes = stock_list["code"].astype(str).tolist()
    else:
        codes = [str(c) for c in stock_codes]

    total = len(codes)
    logger.info(
        "开始下载 %d 只股票（%s ~ %s），并发数 %d", total, start_date, end_date, workers
    )

    success = 0
    skipped = 0
    failed_codes: list[str] = []

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(_download_one, code, start_date, end_date): code
            for code in codes
        }
        for fut in tqdm(as_completed(futures), total=total, desc="下载进度", ncols=80):
            code = futures[fut]
            try:
                status = fut.result()
                if status == "skipped":
                    skipped += 1
                elif status == "ok":
                    success += 1
                else:  # empty
                    # 视为成功完成（接口返回为空），不计入失败
                    success += 1
            except Exception as exc:
                failed_codes.append(code)
                logger.warning("下载 %s 失败: %s", code, exc)

    stats = DownloadStats(
        total=total,
        success=success,
        skipped=skipped,
        failed=len(failed_codes),
        failed_codes=tuple(failed_codes),
    )
    logger.info(
        "下载完成: 总计 %d / 成功 %d / 跳过 %d / 失败 %d",
        stats.total,
        stats.success,
        stats.skipped,
        stats.failed,
    )
    return stats
