"""Backtrader 数据馈送适配层.

将本地 Parquet 中的 A 股日线行情转换为 Backtrader 可消费的
:class:`bt.feeds.PandasData` 数据源。

典型用法::

    cerebro = bt.Cerebro()
    feed = load_backtrader_data("600519", "20250101", "20251231")
    cerebro.adddata(feed, name="600519")
"""

from __future__ import annotations

import logging
from datetime import datetime

import backtrader as bt
import pandas as pd

from data.fetcher import fetch_daily
from data.storage import (
    get_data_last_date,
    get_stock_path,
    load_dataframe,
    save_dataframe,
    stock_data_exists,
)

logger = logging.getLogger(__name__)


# A 股日线在 Parquet 中的列名 → Backtrader 字段约定的映射
class AStockData(bt.feeds.PandasData):
    """A 股日线数据馈送（输入为 ``date`` 列做索引的 DataFrame）.

    字段映射：

    - ``datetime`` -> 索引（``date``，已转为 ``DatetimeIndex``）
    - ``open`` / ``high`` / ``low`` / ``close`` / ``volume`` -> 同名列
    - ``openinterest`` -> ``None``（A 股不存在持仓兴趣概念）
    """

    params = (
        ("datetime", None),  # 用 DataFrame 的索引
        ("open", "open"),
        ("high", "high"),
        ("low", "low"),
        ("close", "close"),
        ("volume", "volume"),
        ("openinterest", None),
    )


# ---------------------------------------------------------------------- #
# 工具
# ---------------------------------------------------------------------- #
def _yyyymmdd(date_str: str) -> datetime:
    """``YYYYMMDD`` 字符串解析为 ``datetime``."""
    return datetime.strptime(date_str, "%Y%m%d")


def _need_refresh(stock_code: str, end_date: str) -> bool:
    """根据本地数据判断是否需要重新拉取.

    若本地缺失，或本地最新交易日早于 ``end_date - 1 天``，视作需要刷新。
    """
    if not stock_data_exists(stock_code):
        return True
    last = get_data_last_date(stock_code)
    if last is None:
        return True
    target = pd.to_datetime(end_date, format="%Y%m%d")
    # 留 1 天容差：周末或节假日导致的最新数据日期略早于 end_date 属正常
    return last < target - pd.Timedelta(days=1)


def _ensure_local_data(
    stock_code: str,
    start_date: str,
    end_date: str,
    adjust: str,
) -> pd.DataFrame:
    """保证本地存在覆盖 ``[start_date, end_date]`` 的日线数据，返回 DataFrame.

    若本地缺失或区间不足，则调用 :func:`fetch_daily` 拉取并落地。
    本地存在但区间不够时，扩大区间到 [min(local_start, start), max(local_end, end)]。
    """
    path = get_stock_path(stock_code)
    fetch_start = start_date
    fetch_end = end_date

    if stock_data_exists(stock_code):
        local = load_dataframe(path)
        local_start = pd.to_datetime(local["date"]).min()
        local_end = pd.to_datetime(local["date"]).max()
        wanted_start = pd.to_datetime(start_date, format="%Y%m%d")
        wanted_end = pd.to_datetime(end_date, format="%Y%m%d")
        if local_start <= wanted_start and not _need_refresh(stock_code, end_date):
            logger.info(
                "命中本地缓存: %s [%s ~ %s]",
                stock_code,
                local_start.date(),
                local_end.date(),
            )
            return local
        # 区间不够 → 拉取覆盖区间
        fetch_start = min(local_start, wanted_start).strftime("%Y%m%d")
        fetch_end = max(local_end, wanted_end).strftime("%Y%m%d")
        logger.info(
            "本地区间不足，重新下载 %s [%s ~ %s]", stock_code, fetch_start, fetch_end
        )
    else:
        logger.info("本地无数据，下载 %s [%s ~ %s]", stock_code, fetch_start, fetch_end)

    df = fetch_daily(stock_code, start_date=fetch_start, end_date=fetch_end, adjust=adjust)
    if df.empty:
        raise RuntimeError(
            f"股票 {stock_code} 在 {fetch_start} ~ {fetch_end} 区间无数据"
        )
    save_dataframe(df, path)
    return df


def _slice_to_range(
    df: pd.DataFrame, start_date: str | None, end_date: str | None
) -> pd.DataFrame:
    """按 ``[start_date, end_date]`` 截取 DataFrame 子集（包含端点）."""
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"])
    if start_date:
        out = out[out["date"] >= _yyyymmdd(start_date)]
    if end_date:
        out = out[out["date"] <= _yyyymmdd(end_date)]
    return out.sort_values("date").reset_index(drop=True)


# ---------------------------------------------------------------------- #
# 对外入口
# ---------------------------------------------------------------------- #
def load_backtrader_data(
    stock_code: str,
    start_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "qfq",
    name: str | None = None,
) -> AStockData:
    """从本地 Parquet（必要时自动下载）加载股票数据并包装为 Backtrader 数据馈送.

    :param stock_code: 6 位 A 股代码，如 ``"600519"``。
    :param start_date: ``YYYYMMDD``；为 ``None`` 时使用本地数据全部区间。
    :param end_date: ``YYYYMMDD``；为 ``None`` 时使用本地数据全部区间。
    :param adjust: 复权方式，``"qfq"`` / ``"hfq"`` / ``""``。
    :param name: 数据馈送名称（仅做标记，不影响装载）。
    :returns: 已就绪的 :class:`AStockData` 实例，可直接 ``cerebro.adddata``。
    :raises RuntimeError: 区间内无数据。
    """
    if start_date is None or end_date is None:
        # 兜底：缺少日期时不主动下载，要求本地必须存在
        if not stock_data_exists(stock_code):
            raise RuntimeError(
                f"未提供日期且本地无 {stock_code} 数据，请显式传入 start_date/end_date"
            )
        df = load_dataframe(get_stock_path(stock_code))
    else:
        df = _ensure_local_data(stock_code, start_date, end_date, adjust)

    df = _slice_to_range(df, start_date, end_date)
    if df.empty:
        raise RuntimeError(
            f"股票 {stock_code} 在 {start_date} ~ {end_date} 区间内无可用数据"
        )

    # 转为 Backtrader 期望的形态：DatetimeIndex + 数值列
    df = df.set_index(pd.DatetimeIndex(df["date"]))
    df = df[["open", "high", "low", "close", "volume"]].astype(float)

    feed = AStockData(
        dataname=df,
        fromdate=_yyyymmdd(start_date) if start_date else None,
        todate=_yyyymmdd(end_date) if end_date else None,
        name=name or stock_code,
    )
    return feed
