"""DataFeed 协议 —— 数据源抽象.

让信号扫描器 / 评估器与"数据从哪来"解耦。当前实现是 :class:`ParquetFeed`
（从本地缓存读）；未来切换 ticker 长连接时，加一个 :class:`TickerFeed`
即可，上层不动。

强制项（设计契约）：

- 所有 feed 返回的 DataFrame **schema 一致**：``date`` / ``open`` / ``high`` /
  ``low`` / ``close`` / ``volume``，date 列为 ``datetime64[ns]``，按时间升序
- 不存在 / 数据不足时返回**空 DataFrame**（不抛异常），调用方自己 ``len() < N`` 判断
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

import pandas as pd

from data.granularity import Granularity
from data.storage import load_dataframe

logger = logging.getLogger(__name__)


# 标准列名（所有 feed 都要满足）
REQUIRED_COLUMNS: tuple[str, ...] = ("date", "open", "high", "low", "close", "volume")


@runtime_checkable
class DataFeed(Protocol):
    """数据源抽象。"""

    def get_recent_bars(
        self,
        code: str,
        granularity: Granularity,
        count: int,
        end_time: datetime | None = None,
    ) -> pd.DataFrame:
        """取最近 ``count`` 根 bar，时间 ≤ ``end_time``（None = 最新）.

        :returns: DataFrame，列见 :data:`REQUIRED_COLUMNS`，时间升序；
                  数据不足或不存在时返回空 DataFrame.
        """
        ...

    def latest_bar_time(
        self,
        code: str,
        granularity: Granularity,
    ) -> datetime | None:
        """最新 bar 的时间戳；不存在时返回 None."""
        ...


class ParquetFeed:
    """读 ``data/{daily,intraday}/.../<code>.parquet`` 的 feed.

    Sprint 16 默认 feed。Ticker 阶段保留并继续承担 "历史数据" 角色。
    """

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir

    def _load(
        self, code: str, granularity: Granularity
    ) -> pd.DataFrame:
        path = granularity.storage_path(code, base_dir=self._base_dir)
        if not path.exists():
            return pd.DataFrame(columns=list(REQUIRED_COLUMNS))
        try:
            df = load_dataframe(path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("ParquetFeed 加载失败 %s: %s", path, exc)
            return pd.DataFrame(columns=list(REQUIRED_COLUMNS))
        # 列存在性兜底（旧文件可能缺 amount/turnover 等附加列，但核心 OHLCV 必须有）
        for col in REQUIRED_COLUMNS:
            if col not in df.columns:
                logger.warning(
                    "ParquetFeed: %s 缺列 %s，返回空", path, col
                )
                return pd.DataFrame(columns=list(REQUIRED_COLUMNS))
        # 标准化 date 列为 datetime64
        if not pd.api.types.is_datetime64_any_dtype(df["date"]):
            df = df.copy()
            df["date"] = pd.to_datetime(df["date"])
        return df.sort_values("date").reset_index(drop=True)

    def get_recent_bars(
        self,
        code: str,
        granularity: Granularity,
        count: int,
        end_time: datetime | None = None,
    ) -> pd.DataFrame:
        df = self._load(code, granularity)
        if df.empty:
            return df
        if end_time is not None:
            df = df[df["date"] <= pd.Timestamp(end_time)]
        return df.tail(count).reset_index(drop=True)

    def latest_bar_time(
        self, code: str, granularity: Granularity
    ) -> datetime | None:
        df = self._load(code, granularity)
        if df.empty:
            return None
        return pd.Timestamp(df["date"].iloc[-1]).to_pydatetime()


# ---------------------------------------------------------------------- #
# 进程级单例（懒加载）
# ---------------------------------------------------------------------- #
_DEFAULT: DataFeed | None = None


def get_default_feed() -> DataFeed:
    """全局共享 ParquetFeed."""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = ParquetFeed()
    return _DEFAULT


def set_default_feed(feed: DataFeed) -> DataFeed:
    """替换全局 feed —— 测试 / mock / 切换 TickerFeed 时用. 返回旧 feed."""
    global _DEFAULT
    previous = _DEFAULT or ParquetFeed()
    _DEFAULT = feed
    return previous


__all__ = [
    "DataFeed",
    "ParquetFeed",
    "REQUIRED_COLUMNS",
    "get_default_feed",
    "set_default_feed",
]
