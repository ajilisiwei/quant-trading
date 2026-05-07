"""交易日历抽象.

所有"市场是否在开市"、"距下次开盘还有多久"的逻辑都收敛到 :class:`TradingCalendar`，
信号扫描、UI 顶部状态栏、定时任务调度都使用同一份判定，避免硬编码"周一到周五 15:00"。

实现：
- :class:`AShareCalendar`  —— A 股工作日 + 主要法定假日 + 上下午盘
- :class:`AlwaysOpenCalendar` —— 24/7 加密市场
- 通过 :func:`get_calendar` 按 ``market_id`` 获取实例

注意：
    法定假日列表是简化版（覆盖最近 1-2 年）；生产请用
    ``chinese_calendar`` 或 ``exchange_calendars`` 库做权威判定。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal, Protocol, runtime_checkable

from markets.types import (
    CRYPTO_MARKETS,
    MARKET_ASHARE,
    MARKET_HK,
    MARKET_US,
)


MarketStatus = Literal["open", "closed", "pre", "post", "lunch"]


# ---------------------------------------------------------------------- #
# Protocol
# ---------------------------------------------------------------------- #
@runtime_checkable
class TradingCalendar(Protocol):
    """交易日历契约."""

    market_id: str
    timezone: str

    def is_trading_day(self, dt: date) -> bool: ...

    def status(self, dt: datetime) -> MarketStatus: ...

    def next_open(self, dt: datetime) -> datetime: ...

    def previous_close(self, dt: datetime) -> datetime: ...


# ---------------------------------------------------------------------- #
# AlwaysOpenCalendar (crypto)
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class AlwaysOpenCalendar:
    """24/7 永远开盘的市场（加密货币）."""

    market_id: str = "ALWAYS_OPEN"
    timezone: str = "UTC"

    def is_trading_day(self, dt: date) -> bool:
        return True

    def status(self, dt: datetime) -> MarketStatus:
        return "open"

    def next_open(self, dt: datetime) -> datetime:
        return dt

    def previous_close(self, dt: datetime) -> datetime:
        # 不存在"上一个收盘"概念；返回入参以便调用方有值
        return dt


# ---------------------------------------------------------------------- #
# AShareCalendar
# ---------------------------------------------------------------------- #
# 简化版法定假日（2026）。生产建议替换为 chinese_calendar / exchange_calendars
_ASHARE_HOLIDAYS_2026: frozenset[date] = frozenset({
    date(2026, 1, 1),                                                # 元旦
    date(2026, 2, 17), date(2026, 2, 18), date(2026, 2, 19),
    date(2026, 2, 20), date(2026, 2, 23), date(2026, 2, 24),         # 春节
    date(2026, 4, 6),                                                # 清明
    date(2026, 5, 1), date(2026, 5, 4), date(2026, 5, 5),            # 劳动节
    date(2026, 6, 19),                                               # 端午
    date(2026, 9, 25),                                               # 中秋
    date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 5),
    date(2026, 10, 6), date(2026, 10, 7), date(2026, 10, 8),         # 国庆
})


@dataclass(frozen=True)
class AShareCalendar:
    """A 股交易日历.

    交易时段：
    - 上午：09:30 - 11:30
    - 下午：13:00 - 15:00
    - 周六日 + 法定假日休市
    """

    market_id: str = MARKET_ASHARE
    timezone: str = "Asia/Shanghai"

    AM_OPEN: time = time(9, 30)
    AM_CLOSE: time = time(11, 30)
    PM_OPEN: time = time(13, 0)
    PM_CLOSE: time = time(15, 0)

    def is_trading_day(self, dt: date) -> bool:
        if dt.weekday() >= 5:
            return False
        return dt not in _ASHARE_HOLIDAYS_2026

    def status(self, dt: datetime) -> MarketStatus:
        d = dt.date()
        t = dt.time()
        if not self.is_trading_day(d):
            return "closed"
        if t < self.AM_OPEN:
            return "pre"
        if self.AM_OPEN <= t <= self.AM_CLOSE:
            return "open"
        if self.AM_CLOSE < t < self.PM_OPEN:
            return "lunch"
        if self.PM_OPEN <= t <= self.PM_CLOSE:
            return "open"
        return "post"

    def next_open(self, dt: datetime) -> datetime:
        """返回 ``dt`` 之后下一次开盘的精确时刻."""
        candidate = dt
        for _ in range(15):  # 最多向后试 15 天，足够跨春节长假
            d = candidate.date()
            if self.is_trading_day(d):
                am_start = datetime.combine(d, self.AM_OPEN)
                pm_start = datetime.combine(d, self.PM_OPEN)
                if candidate < am_start:
                    return am_start
                if self.AM_CLOSE < candidate.time() < self.PM_OPEN:
                    return pm_start
                # 当日已收盘 → 跳到下一个交易日
            candidate = datetime.combine(d + timedelta(days=1), self.AM_OPEN)
        return candidate  # 兜底（不会发生）

    def previous_close(self, dt: datetime) -> datetime:
        """返回 ``dt`` 时刻或之前最近一次完整收盘时刻 (PM_CLOSE).

        语义：
        - dt < 当日收盘 → 返回上一交易日的收盘
        - dt == 当日收盘 → 返回当日收盘（"刚收盘"也算完整收盘完成）
        - dt > 当日收盘 → 返回当日收盘
        - 周末 / 节假日 → 跳到最近的交易日

        BUG 修复（旧版用 ``>`` 严格大于）：循环回溯第二轮起 candidate 的
        time 已被设为 PM_CLOSE，导致 ``candidate > pm_close`` 永远 False，
        无脑回溯 15 天后返回错误日期。改用 ``>=`` 修复。
        """
        candidate = dt
        for _ in range(15):
            d = candidate.date()
            if self.is_trading_day(d):
                pm_close = datetime.combine(d, self.PM_CLOSE)
                if candidate >= pm_close:
                    return pm_close
            candidate = datetime.combine(d - timedelta(days=1), self.PM_CLOSE)
        return candidate


# ---------------------------------------------------------------------- #
# Registry
# ---------------------------------------------------------------------- #
_REGISTRY: dict[str, TradingCalendar] = {
    MARKET_ASHARE: AShareCalendar(),
    "ALWAYS_OPEN": AlwaysOpenCalendar(),
}


def get_calendar(market_id: str) -> TradingCalendar:
    """根据市场标识返回对应日历；未知市场默认 24/7."""
    key = market_id.upper()
    if key in _REGISTRY:
        return _REGISTRY[key]
    if key in CRYPTO_MARKETS:
        return AlwaysOpenCalendar(market_id=key)
    if key in (MARKET_HK, MARKET_US):
        # 港股 / 美股暂未实现，先用 A 股日历兜底（粗略）
        return AShareCalendar()
    return AlwaysOpenCalendar(market_id=key)


def register_calendar(market_id: str, calendar: TradingCalendar) -> None:
    """运行时注册自定义日历."""
    _REGISTRY[market_id.upper()] = calendar


__all__ = [
    "MarketStatus",
    "TradingCalendar",
    "AShareCalendar",
    "AlwaysOpenCalendar",
    "get_calendar",
    "register_calendar",
]
