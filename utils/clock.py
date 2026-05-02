"""时间抽象 — 让"现在是什么时候"成为可注入依赖.

设计目的：

- **生产环境** 用 :class:`WallClock`，``now()`` 返回 ``datetime.now()``；
- **回放 / 测试** 用 :class:`VirtualClock`，``now()`` 返回当前游标日期，
  通过 ``advance(days=N)`` 推进时钟，使整套日内 / 日级流水能在历史数据上
  快速回放，不受真实时间约束。

代码层规则（严格执行）：

1. **业务代码禁止直接 ``import datetime; datetime.now()``**，
   全部通过 :func:`get_clock` 获取时钟实例后调用 ``clock.now()`` / ``clock.today()``。
2. 单元测试若依赖时间，应在 setup 阶段 ``set_clock(VirtualClock(...))``，
   teardown 阶段 ``reset_clock()`` 恢复 :class:`WallClock`。
3. 历史代码（``datetime.now()``）会被逐步收敛到本模块；过渡期允许 ``datetime``
   读取真实墙钟，但禁止用于"判断今天是哪天"。

回放路径示意::

    from utils.clock import VirtualClock, set_clock, reset_clock
    from datetime import date

    clock = VirtualClock(date(2024, 1, 2))
    set_clock(clock)
    try:
        for _ in range(252):  # 一年交易日
            run_eod_pipeline()  # 内部所有 .now() 都返回 cursor
            clock.advance(days=1)
    finally:
        reset_clock()
"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Protocol, runtime_checkable


logger = logging.getLogger(__name__)


@runtime_checkable
class Clock(Protocol):
    """时钟协议 — 所有业务代码读取时间的唯一入口."""

    def now(self) -> datetime:
        """当前时间（含时分秒）."""

    def today(self) -> date:
        """当前日期（不含时分秒）."""

    def is_virtual(self) -> bool:
        """True = VirtualClock；False = 真实墙钟."""


class WallClock:
    """生产时钟：返回真实墙钟时间."""

    def now(self) -> datetime:
        return datetime.now()

    def today(self) -> date:
        return date.today()

    def is_virtual(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "WallClock()"


class VirtualClock:
    """回放 / 测试时钟：返回 ``cursor`` 对应的时间.

    内部状态：

    - ``cursor``: 当前虚拟日期；
    - ``intra_day_offset``: 当日时分（默认 15:00 收盘后），便于在同一虚拟日内
      调用 ``now()`` 也能拿到相对真实的时间字符串。

    线程安全：``advance`` / ``set_to`` 受 ``_lock`` 保护，避免回放过程中并发推进。
    """

    def __init__(
        self,
        start: date | datetime,
        intra_day_hour: int = 15,
        intra_day_minute: int = 0,
        intra_day_second: int = 0,
    ) -> None:
        self._lock = threading.Lock()
        if isinstance(start, datetime):
            self._cursor: date = start.date()
            self._h = start.hour
            self._m = start.minute
            self._s = start.second
        else:
            self._cursor = start
            self._h = intra_day_hour
            self._m = intra_day_minute
            self._s = intra_day_second

    @property
    def cursor(self) -> date:
        return self._cursor

    def now(self) -> datetime:
        with self._lock:
            return datetime(
                self._cursor.year,
                self._cursor.month,
                self._cursor.day,
                self._h,
                self._m,
                self._s,
            )

    def today(self) -> date:
        with self._lock:
            return self._cursor

    def is_virtual(self) -> bool:
        return True

    def advance(self, days: int = 1) -> None:
        """推进虚拟日期 ``days`` 天."""
        if days <= 0:
            raise ValueError("advance days 必须 > 0")
        with self._lock:
            self._cursor = self._cursor + timedelta(days=days)

    def set_to(self, target: date | datetime) -> None:
        """直接跳转到指定日期 / 时间."""
        with self._lock:
            if isinstance(target, datetime):
                self._cursor = target.date()
                self._h = target.hour
                self._m = target.minute
                self._s = target.second
            else:
                self._cursor = target

    def set_intra_day(self, hour: int, minute: int = 0, second: int = 0) -> None:
        """改变当日时分（保持日期不变）."""
        with self._lock:
            self._h = int(hour)
            self._m = int(minute)
            self._s = int(second)

    def __repr__(self) -> str:
        return (
            f"VirtualClock(cursor={self._cursor}, "
            f"intra={self._h:02d}:{self._m:02d}:{self._s:02d})"
        )


# ---------------------------------------------------------------------- #
# 全局单例
# ---------------------------------------------------------------------- #
_GLOBAL_CLOCK: Clock = WallClock()
_GLOBAL_LOCK = threading.Lock()


def get_clock() -> Clock:
    """返回当前进程使用的全局时钟（默认 WallClock）."""
    return _GLOBAL_CLOCK


def set_clock(clock: Clock) -> Clock:
    """替换全局时钟，返回旧时钟（便于 try/finally 还原）.

    线程安全。仅在 replay / 测试场景调用。
    """
    global _GLOBAL_CLOCK
    with _GLOBAL_LOCK:
        previous = _GLOBAL_CLOCK
        _GLOBAL_CLOCK = clock
        if clock.is_virtual():
            logger.info("时钟切换到虚拟模式: %r", clock)
        else:
            logger.info("时钟还原为墙钟: %r", clock)
        return previous


def reset_clock() -> None:
    """把全局时钟恢复为 :class:`WallClock`."""
    set_clock(WallClock())


# ---------------------------------------------------------------------- #
# 便捷函数 — 业务代码使用入口
# ---------------------------------------------------------------------- #
def now() -> datetime:
    """全局时钟当前时间，**业务代码读时间的唯一入口**."""
    return _GLOBAL_CLOCK.now()


def today() -> date:
    """全局时钟今天."""
    return _GLOBAL_CLOCK.today()


def now_iso(seconds: bool = True) -> str:
    """ISO8601 字符串，常用于 SQLite 时间字段."""
    return now().isoformat(timespec="seconds" if seconds else "microseconds")


def today_str(fmt: str = "%Y-%m-%d") -> str:
    """格式化字符串。默认 YYYY-MM-DD。"""
    return today().strftime(fmt)


def is_virtual() -> bool:
    return _GLOBAL_CLOCK.is_virtual()


def utc_now() -> datetime:
    """UTC 时区当前时间，独立于全局时钟（用于服务端日志、跨时区比对）."""
    return datetime.now(timezone.utc)


__all__ = [
    "Clock",
    "WallClock",
    "VirtualClock",
    "get_clock",
    "set_clock",
    "reset_clock",
    "now",
    "today",
    "now_iso",
    "today_str",
    "is_virtual",
    "utc_now",
]
