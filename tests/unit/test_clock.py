"""utils.clock 单元测试."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from utils import clock as clock_mod
from utils.clock import (
    Clock,
    VirtualClock,
    WallClock,
    get_clock,
    is_virtual,
    now,
    now_iso,
    reset_clock,
    set_clock,
    today,
    today_str,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_clock_between_tests():
    """每个测试结束都还原成 WallClock。"""
    yield
    reset_clock()


class TestWallClock:
    def test_returns_real_now(self) -> None:
        c = WallClock()
        before = datetime.now()
        out = c.now()
        after = datetime.now()
        assert before <= out <= after
        assert c.is_virtual() is False

    def test_satisfies_clock_protocol(self) -> None:
        c = WallClock()
        assert isinstance(c, Clock)


class TestVirtualClock:
    def test_returns_cursor(self) -> None:
        c = VirtualClock(date(2024, 1, 2))
        assert c.today() == date(2024, 1, 2)
        assert c.now().date() == date(2024, 1, 2)

    def test_default_intra_day_15_00(self) -> None:
        c = VirtualClock(date(2024, 1, 2))
        assert c.now().hour == 15
        assert c.now().minute == 0

    def test_advance(self) -> None:
        c = VirtualClock(date(2024, 1, 2))
        c.advance(days=1)
        assert c.today() == date(2024, 1, 3)
        c.advance(days=10)
        assert c.today() == date(2024, 1, 13)

    def test_advance_zero_or_negative_raises(self) -> None:
        c = VirtualClock(date(2024, 1, 2))
        with pytest.raises(ValueError, match="必须 > 0"):
            c.advance(days=0)
        with pytest.raises(ValueError, match="必须 > 0"):
            c.advance(days=-1)

    def test_set_to_date(self) -> None:
        c = VirtualClock(date(2024, 1, 2))
        c.set_to(date(2025, 6, 15))
        assert c.today() == date(2025, 6, 15)

    def test_set_to_datetime_keeps_time_components(self) -> None:
        c = VirtualClock(date(2024, 1, 2))
        c.set_to(datetime(2025, 6, 15, 9, 30, 5))
        assert c.now() == datetime(2025, 6, 15, 9, 30, 5)

    def test_set_intra_day(self) -> None:
        c = VirtualClock(date(2024, 1, 2))
        c.set_intra_day(9, 30)
        assert c.now() == datetime(2024, 1, 2, 9, 30, 0)

    def test_init_from_datetime_keeps_time(self) -> None:
        c = VirtualClock(datetime(2024, 1, 2, 14, 25, 10))
        assert c.now() == datetime(2024, 1, 2, 14, 25, 10)

    def test_is_virtual(self) -> None:
        assert VirtualClock(date(2024, 1, 1)).is_virtual() is True

    def test_satisfies_clock_protocol(self) -> None:
        assert isinstance(VirtualClock(date(2024, 1, 1)), Clock)


class TestGlobalClock:
    def test_default_is_wall_clock(self) -> None:
        assert isinstance(get_clock(), WallClock)
        assert is_virtual() is False

    def test_set_clock_replaces_global(self) -> None:
        v = VirtualClock(date(2024, 5, 1))
        set_clock(v)
        assert get_clock() is v
        assert is_virtual() is True
        assert today() == date(2024, 5, 1)

    def test_set_clock_returns_previous(self) -> None:
        prev = get_clock()
        v = VirtualClock(date(2024, 5, 1))
        returned = set_clock(v)
        assert returned is prev

    def test_reset_clock(self) -> None:
        set_clock(VirtualClock(date(2024, 5, 1)))
        assert is_virtual() is True
        reset_clock()
        assert is_virtual() is False
        assert isinstance(get_clock(), WallClock)


class TestConvenienceFunctions:
    def test_now_uses_global(self) -> None:
        set_clock(VirtualClock(date(2024, 5, 1)))
        assert now().date() == date(2024, 5, 1)

    def test_today_uses_global(self) -> None:
        set_clock(VirtualClock(date(2024, 5, 1)))
        assert today() == date(2024, 5, 1)

    def test_now_iso_with_virtual(self) -> None:
        set_clock(VirtualClock(date(2024, 5, 1)))
        s = now_iso()
        assert s.startswith("2024-05-01T15:00:00")

    def test_today_str_default_format(self) -> None:
        set_clock(VirtualClock(date(2024, 5, 1)))
        assert today_str() == "2024-05-01"

    def test_today_str_custom_format(self) -> None:
        set_clock(VirtualClock(date(2024, 5, 1)))
        assert today_str("%Y%m%d") == "20240501"


class TestThreadSafety:
    """并发场景下 advance / set_to 不应丢更新或撕裂状态."""

    def test_advance_concurrent(self) -> None:
        import threading

        c = VirtualClock(date(2024, 1, 1))
        n_threads = 50
        per_thread = 10

        def worker():
            for _ in range(per_thread):
                c.advance(days=1)

        threads = [threading.Thread(target=worker) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # 总共应推进 50 * 10 = 500 天
        expected = date(2024, 1, 1).toordinal() + n_threads * per_thread
        assert c.today().toordinal() == expected
