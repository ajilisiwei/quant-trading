"""scripts.intraday_signal_scan 的当日去重逻辑."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from scripts.intraday_signal_scan import _filter_already_seen_today
from signals import store as sig_store_mod


@pytest.fixture
def isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    store = sig_store_mod.SignalStore(db_path=tmp_path / "signals.db")
    monkeypatch.setattr(sig_store_mod, "_DEFAULT", store)
    yield store


def test_first_signal_passes_through(isolated_store) -> None:
    sig = {"type": "BUY", "code": "600506", "strategy": "dsl_1", "date": "2026-04-30"}
    out = _filter_already_seen_today(
        [sig], datetime(2026, 4, 30, 14, 45), "intraday"
    )
    assert out == [sig]


def test_duplicate_signal_filtered(isolated_store) -> None:
    sig = {"type": "BUY", "code": "600506", "strategy": "dsl_1", "date": "2026-04-30"}
    # 模拟 14:45 首发已落库
    isolated_store.record_run(
        passed=[sig],
        blocked=[],
        kind="intraday",
        granularity="5min",
        run_at="2026-04-30T14:45:00",
    )
    # 14:50 同组合再来一次
    out = _filter_already_seen_today(
        [sig], datetime(2026, 4, 30, 14, 50), "intraday"
    )
    assert out == []


def test_different_type_not_filtered(isolated_store) -> None:
    """同 (code, strategy) 但不同 type（BUY vs SELL）应该都能触发."""
    isolated_store.record_run(
        passed=[
            {"type": "BUY", "code": "600506", "strategy": "dsl_1", "date": "2026-04-30"}
        ],
        blocked=[],
        kind="intraday",
        granularity="5min",
        run_at="2026-04-30T09:35:00",
    )
    sell = {"type": "SELL", "code": "600506", "strategy": "dsl_1", "date": "2026-04-30"}
    out = _filter_already_seen_today(
        [sell], datetime(2026, 4, 30, 14, 50), "intraday"
    )
    assert out == [sell]


def test_different_strategy_not_filtered(isolated_store) -> None:
    isolated_store.record_run(
        passed=[
            {"type": "BUY", "code": "600506", "strategy": "dsl_1", "date": "2026-04-30"}
        ],
        blocked=[],
        kind="intraday",
        granularity="5min",
        run_at="2026-04-30T09:35:00",
    )
    other = {"type": "BUY", "code": "600506", "strategy": "dsl_5", "date": "2026-04-30"}
    out = _filter_already_seen_today(
        [other], datetime(2026, 4, 30, 14, 50), "intraday"
    )
    assert out == [other]


def test_yesterday_signal_does_not_block_today(isolated_store) -> None:
    """昨天发过的不影响今天；用 date 字段精确匹配，不是滑窗."""
    isolated_store.record_run(
        passed=[
            {"type": "BUY", "code": "600506", "strategy": "dsl_1", "date": "2026-04-29"}
        ],
        blocked=[],
        kind="intraday",
        granularity="5min",
        run_at="2026-04-29T14:45:00",
    )
    today_sig = {
        "type": "BUY", "code": "600506", "strategy": "dsl_1", "date": "2026-04-30",
    }
    out = _filter_already_seen_today(
        [today_sig], datetime(2026, 4, 30, 14, 45), "intraday"
    )
    assert out == [today_sig]


def test_within_same_batch_dedup(isolated_store) -> None:
    """同一次 record_run 调用里同组合重复也只留 1 条."""
    sig1 = {"type": "BUY", "code": "600506", "strategy": "dsl_1", "date": "2026-04-30"}
    sig2 = dict(sig1)  # 完全一样
    out = _filter_already_seen_today(
        [sig1, sig2], datetime(2026, 4, 30, 14, 45), "intraday"
    )
    assert len(out) == 1
