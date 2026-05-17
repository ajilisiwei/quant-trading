"""scripts._check_account_health 单元测试."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Iterator
from unittest.mock import patch

import pytest

from broker.accounts import AccountManager
from broker.paper import PaperBroker
from scripts import _check_account_health as hc


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# fixtures
# ---------------------------------------------------------------------- #
@pytest.fixture()
def isolated_manager(tmp_path: Path) -> Iterator[AccountManager]:
    mgr = AccountManager(
        registry_path=tmp_path / "accounts.db",
        accounts_dir=tmp_path / "accounts",
    )
    yield mgr


# ---------------------------------------------------------------------- #
# 工具函数
# ---------------------------------------------------------------------- #
class TestBusinessDays:
    def test_zero_when_end_equals_start(self) -> None:
        assert hc._business_days_between(date(2026, 5, 17), date(2026, 5, 17)) == 0

    def test_skips_weekend(self) -> None:
        # 周五 → 下周一：仅 1 个交易日（周六周日不算）
        assert hc._business_days_between(date(2026, 5, 15), date(2026, 5, 18)) == 1

    def test_full_week(self) -> None:
        # 周一 → 下周一：5 个交易日
        assert hc._business_days_between(date(2026, 5, 11), date(2026, 5, 18)) == 5


class TestParseDate:
    def test_iso_date(self) -> None:
        assert hc._parse_date("2026-05-17") == date(2026, 5, 17)

    def test_iso_datetime(self) -> None:
        assert hc._parse_date("2026-05-17T09:30:00") == date(2026, 5, 17)

    def test_invalid_returns_none(self) -> None:
        assert hc._parse_date("not-a-date") is None
        assert hc._parse_date(None) is None
        assert hc._parse_date("") is None


# ---------------------------------------------------------------------- #
# _evaluate
# ---------------------------------------------------------------------- #
class TestEvaluate:
    def test_never_traded_empty_account_flags(
        self, isolated_manager: AccountManager
    ) -> None:
        spec = isolated_manager.create(
            name="[AI] never-traded",
            initial_cash=100_000.0,
            strategy_id="dsl_99",
        )
        broker = isolated_manager.get_broker(spec.id)

        health = hc._evaluate(
            spec,
            broker,
            today_d=date(2026, 5, 17),
            max_no_trade_days=5,
            max_snapshot_gap_days=2,
        )

        assert health.account_id == spec.id
        assert health.positions_count == 0
        assert health.last_trade_date is None
        assert health.last_snapshot_date is None
        assert "NEVER_TRADED" in health.flags
        assert "NO_SNAPSHOT" in health.flags

    def test_active_holder_no_flags(self, isolated_manager: AccountManager) -> None:
        spec = isolated_manager.create(
            name="[AI] holder",
            initial_cash=100_000.0,
            strategy_id="dsl_55",
        )
        broker = isolated_manager.get_broker(spec.id)
        # 持仓中 + 最近 snapshot
        broker.submit_order("600506", "统一股份", "BUY", 18.0, 100)
        broker.take_snapshot({"600506": 19.0})

        # 假装今天是 trade 当天的下一天，gap=1
        from utils.clock import today as _today

        target = _today()

        health = hc._evaluate(
            spec,
            broker,
            today_d=target,
            max_no_trade_days=5,
            max_snapshot_gap_days=2,
        )

        assert health.positions_count == 1
        assert health.last_trade_date is not None
        assert health.last_snapshot_date is not None
        # 有持仓 + 有 snapshot → 不应该红旗
        assert health.flags == []

    def test_empty_long_idle_flags_no_entry(
        self, isolated_manager: AccountManager
    ) -> None:
        spec = isolated_manager.create(
            name="[AI] idle",
            initial_cash=100_000.0,
            strategy_id="dsl_56",
        )
        broker = isolated_manager.get_broker(spec.id)
        # 模拟成交：买入然后释放 T+1 锁再卖光（持仓=0）
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        # 释放 T+1（在 today+1 这个语义下解锁）
        broker.release_t1_locks(today="2099-01-01")
        broker.submit_order("000001", "平安", "SELL", 12.0, 100)

        from utils.clock import today as _today

        last_trade_day = _today()
        # 让 today_d 距 last_trade_day 远超阈值（推算成 +30 天后）
        far_future = date.fromordinal(last_trade_day.toordinal() + 30)

        health = hc._evaluate(
            spec,
            broker,
            today_d=far_future,
            max_no_trade_days=5,
            max_snapshot_gap_days=999,
        )

        assert health.positions_count == 0
        assert health.no_trade_business_days is not None
        assert health.no_trade_business_days > 5
        assert any(f.startswith("NO_ENTRY_OVER_") for f in health.flags)

    def test_snapshot_gap_flag(self, isolated_manager: AccountManager) -> None:
        spec = isolated_manager.create(
            name="[AI] stale-snap",
            initial_cash=100_000.0,
            strategy_id="dsl_57",
        )
        broker = isolated_manager.get_broker(spec.id)
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        broker.take_snapshot({"000001": 10.0}, date="2026-05-10")

        # today=2026-05-17 → gap=7 (> 2)
        health = hc._evaluate(
            spec,
            broker,
            today_d=date(2026, 5, 17),
            max_no_trade_days=999,
            max_snapshot_gap_days=2,
        )

        assert health.snapshot_gap_days == 7
        assert any(f.startswith("SNAPSHOT_GAP_") for f in health.flags)


# ---------------------------------------------------------------------- #
# collect_health + CLI
# ---------------------------------------------------------------------- #
class TestCollectHealth:
    def test_collects_for_all_active_accounts(
        self, isolated_manager: AccountManager
    ) -> None:
        isolated_manager.create(name="acc-a", initial_cash=10_000.0, strategy_id="dsl_1")
        isolated_manager.create(name="acc-b", initial_cash=10_000.0, strategy_id="dsl_2")
        rows = hc.collect_health(
            manager=isolated_manager,
            today_d=date(2026, 5, 17),
        )
        assert len(rows) == 2
        assert {r.name for r in rows} == {"acc-a", "acc-b"}

    def test_skips_archived(self, isolated_manager: AccountManager) -> None:
        keep = isolated_manager.create(name="keep", initial_cash=10_000.0)
        gone = isolated_manager.create(name="gone", initial_cash=10_000.0)
        isolated_manager.archive(gone.id)
        rows = hc.collect_health(
            manager=isolated_manager, today_d=date(2026, 5, 17)
        )
        assert [r.account_id for r in rows] == [keep.id]


class TestRender:
    def test_text_render_contains_flag_label(self) -> None:
        row = hc.AccountHealth(
            account_id=5,
            name="[AI] flagged",
            strategy_id="dsl_55",
            cash=1234.56,
            positions_count=0,
            last_trade_date=None,
            last_snapshot_date=None,
            no_trade_business_days=None,
            snapshot_gap_days=None,
            flags=["NEVER_TRADED", "NO_SNAPSHOT"],
        )
        out = hc.render_text([row], color=False)
        assert "NEVER_TRADED" in out
        assert "NO_SNAPSHOT" in out
        assert "1 个红旗" in out


class TestMainCLI:
    def test_main_returns_zero_when_clean(
        self, isolated_manager: AccountManager, capsys: pytest.CaptureFixture[str]
    ) -> None:
        spec = isolated_manager.create(
            name="[AI] clean", initial_cash=100_000.0, strategy_id="dsl_1"
        )
        broker = isolated_manager.get_broker(spec.id)
        broker.submit_order("600506", "统一", "BUY", 18.0, 100)
        broker.take_snapshot({"600506": 18.0})

        with patch.object(hc, "get_default_manager", return_value=isolated_manager):
            from utils.clock import today as _today

            with patch.object(hc, "clock_today", return_value=_today()):
                rc = hc.main(["--max-no-trade-days", "999", "--no-color"])

        assert rc == 0
        captured = capsys.readouterr()
        assert "[AI] clean" in captured.out

    def test_main_returns_one_when_flagged(
        self, isolated_manager: AccountManager, capsys: pytest.CaptureFixture[str]
    ) -> None:
        isolated_manager.create(
            name="[AI] dead", initial_cash=100_000.0, strategy_id="dsl_99"
        )

        with patch.object(hc, "get_default_manager", return_value=isolated_manager):
            rc = hc.main(["--no-color"])

        assert rc == 1
        captured = capsys.readouterr()
        assert "NEVER_TRADED" in captured.out or "NO_SNAPSHOT" in captured.out
