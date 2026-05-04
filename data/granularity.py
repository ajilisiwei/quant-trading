"""K 线颗粒度（granularity）抽象 —— Sprint 16 引入.

让数据层 / 信号扫描器 / 回测都能复用同一套粒度枚举。日线之外引入分钟级
（5/15/30/60 分钟）。1 分钟也支持，但 AKShare 仅回溯近 5 个交易日，长期
策略别指望它。

设计：
- ``DAILY`` 维持原 ``data/daily/<code>.parquet`` 路径（向后兼容）
- 分钟级走 ``data/intraday/{period}/<code>.parquet``，每个粒度一个子目录
- ``bars_per_day`` 用于"等价参数映射"（日线 SMA20 → 5min SMA(20×48)）
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path

from config.settings import get_settings


class Granularity(str, Enum):
    """K 线颗粒度枚举.

    值用字符串便于序列化到 API / DB / config。

    >>> Granularity("5min")
    <Granularity.MIN_5: '5min'>
    """

    DAILY = "daily"
    MIN_1 = "1min"
    MIN_5 = "5min"
    MIN_15 = "15min"
    MIN_30 = "30min"
    MIN_60 = "60min"

    @property
    def bars_per_day(self) -> int:
        """A 股每日交易时长 4 小时 = 240 分钟，按粒度切的 bar 数."""
        return {
            "daily": 1,
            "1min": 240,
            "5min": 48,
            "15min": 16,
            "30min": 8,
            "60min": 4,
        }[self.value]

    @property
    def is_intraday(self) -> bool:
        """True = 分钟级；False = 日线及以上."""
        return self != Granularity.DAILY

    @property
    def akshare_period(self) -> str:
        """对应 AKShare ``stock_zh_a_hist_min_em.period`` 取值.

        DAILY 没对应（走 ``stock_zh_a_hist``），调用方应避免传 daily 进来.
        """
        return {
            "1min": "1",
            "5min": "5",
            "15min": "15",
            "30min": "30",
            "60min": "60",
        }.get(self.value, "")

    def storage_dir(self, base_dir: Path | None = None) -> Path:
        """该粒度的 parquet 存储目录.

        - DAILY → ``<data>/daily/``（与历史一致）
        - 其它  → ``<data>/intraday/<period>/``
        """
        base = base_dir if base_dir is not None else get_settings().data_dir
        if self == Granularity.DAILY:
            return base / "daily"
        return base / "intraday" / self.value

    def storage_path(self, code: str, base_dir: Path | None = None) -> Path:
        """该粒度下指定股票的 parquet 文件路径."""
        return self.storage_dir(base_dir=base_dir) / f"{code}.parquet"

    @classmethod
    def from_str(cls, value: str) -> "Granularity":
        """容错解析：支持 ``5m`` / ``5min`` / ``m5`` 三种写法.

        - ``daily`` / ``day`` / ``d`` → DAILY
        - ``5m`` / ``5min`` / ``m5`` → MIN_5
        """
        v = value.strip().lower()
        if v in ("daily", "day", "d", "1d"):
            return cls.DAILY
        # 标准化 5min / m5 / 5m → 5min
        if v.startswith("m") and v[1:].isdigit():
            v = f"{v[1:]}min"
        elif v.endswith("m") and not v.endswith("min") and v[:-1].isdigit():
            v = f"{v[:-1]}min"
        try:
            return cls(v)
        except ValueError as exc:
            raise ValueError(
                f"非法 granularity: {value!r}；可选: "
                f"{[g.value for g in cls]}"
            ) from exc


__all__ = ["Granularity"]
