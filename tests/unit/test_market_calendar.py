"""tests/unit/test_market_calendar.py — A 股交易日历核心方法.

历史 bug 防回归（previous_close off-by-one）：旧版用 ``>``（严格大于），
循环回溯一轮后 candidate 已被设为前一日 PM_CLOSE，``candidate > pm_close``
永远 False → 无脑回溯 15 个自然日后返回错误日期。
"""

from __future__ import annotations

from datetime import date, datetime, time

import pytest

from markets.calendar import AShareCalendar


pytestmark = pytest.mark.unit


@pytest.fixture
def cal() -> AShareCalendar:
    return AShareCalendar()


class TestIsTradingDay:
    def test_weekday_normal(self, cal: AShareCalendar) -> None:
        assert cal.is_trading_day(date(2026, 4, 30)) is True  # Wed

    def test_weekend(self, cal: AShareCalendar) -> None:
        assert cal.is_trading_day(date(2026, 5, 2)) is False  # Sat
        assert cal.is_trading_day(date(2026, 5, 3)) is False  # Sun

    def test_holiday(self, cal: AShareCalendar) -> None:
        # 劳动节
        assert cal.is_trading_day(date(2026, 5, 1)) is False
        assert cal.is_trading_day(date(2026, 5, 4)) is False
        assert cal.is_trading_day(date(2026, 5, 5)) is False


class TestPreviousClose:
    """previous_close 的核心契约：返回 dt 时刻或之前最近一次完整收盘."""

    def test_after_close_same_day(self, cal: AShareCalendar) -> None:
        """收盘后查询，返回当日收盘."""
        dt = datetime(2026, 4, 30, 16, 0)  # Wed 16:00
        assert cal.previous_close(dt) == datetime(2026, 4, 30, 15, 0)

    def test_exactly_at_close(self, cal: AShareCalendar) -> None:
        """正好 15:00 收盘瞬间（旧 bug 在此回归）."""
        dt = datetime(2026, 4, 30, 15, 0)
        assert cal.previous_close(dt) == datetime(2026, 4, 30, 15, 0)

    def test_before_close_same_day(self, cal: AShareCalendar) -> None:
        """盘中查询，应回上一交易日."""
        dt = datetime(2026, 4, 30, 14, 0)  # Wed 14:00
        # 上一交易日是 4/29 周二
        assert cal.previous_close(dt) == datetime(2026, 4, 29, 15, 0)

    def test_skip_weekend(self, cal: AShareCalendar) -> None:
        """周一开盘前查询，跳过周六周日回到上周五."""
        dt = datetime(2026, 5, 11, 9, 0)  # Mon 9:00
        # 上周五是 5/8（5/4-5/5 假期 + 5/9-5/10 周末）→ 5/8 close
        assert cal.previous_close(dt) == datetime(2026, 5, 8, 15, 0)

    def test_skip_long_holiday(self, cal: AShareCalendar) -> None:
        """劳动节后第一个交易日盘中（即用户实际场景）."""
        dt = datetime(2026, 5, 6, 10, 30)  # Wed 10:30
        # 5/1-5/5 假期 + 周末 → 上一交易日 4/30
        assert cal.previous_close(dt) == datetime(2026, 4, 30, 15, 0)

    def test_does_not_walk_15_days_back(self, cal: AShareCalendar) -> None:
        """旧 bug 回归：曾因 off-by-one 回溯 15 个自然日."""
        dt = datetime(2026, 5, 6, 13, 30)  # 5/1-5/5 假期后第一个交易日盘中
        result = cal.previous_close(dt)
        # 必须 ≥ 4/29，绝不能掉到 4/21（旧 bug 的 15-day-walk-back 结果）
        assert result >= datetime(2026, 4, 29, 0, 0), (
            f"previous_close 回溯过远：{result}（应当落在 4/29 或之后）"
        )


class TestStatus:
    def test_open_morning(self, cal: AShareCalendar) -> None:
        assert cal.status(datetime(2026, 4, 30, 10, 0)) == "open"

    def test_lunch(self, cal: AShareCalendar) -> None:
        assert cal.status(datetime(2026, 4, 30, 12, 0)) == "lunch"

    def test_post_close(self, cal: AShareCalendar) -> None:
        assert cal.status(datetime(2026, 4, 30, 16, 0)) == "post"

    def test_closed_holiday(self, cal: AShareCalendar) -> None:
        assert cal.status(datetime(2026, 5, 1, 10, 0)) == "closed"
