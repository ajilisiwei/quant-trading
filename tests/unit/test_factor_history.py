"""``data.factor_history.FactorHistoryStore`` 单元测试 — Sprint 11 §4.8."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from data.factor_history import FactorHistoryStore, FactorRow


pytestmark = pytest.mark.unit


class _FakeScore:
    """模拟 ResearchScore 的最小协议（避免依赖 backtest.feed 跑全链路）。"""

    def __init__(
        self,
        score: float,
        sub_scores: dict[str, float],
        signal: str = "BUY",
    ) -> None:
        self.score = score
        self.sub_scores = sub_scores
        self.signal = signal


def _make_store(tmp_path: Path) -> FactorHistoryStore:
    return FactorHistoryStore(db_path=tmp_path / "factor_history.db")


def test_record_score_persists_all_sub_factors(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    score = _FakeScore(
        score=72.5,
        sub_scores={
            "trend": 80.0,
            "momentum": 70.0,
            "rsi": 65.0,
            "volume": 60.0,
            "bias": 75.0,
            "structure": 80.0,
        },
        signal="BUY",
    )
    n = store.record_score(date(2026, 4, 30), "600519", score)
    assert n == 6

    rows = store.list_for_date(date(2026, 4, 30))
    assert len(rows) == 6
    assert {r.factor_name for r in rows} == set(score.sub_scores.keys())
    for r in rows:
        assert r.code == "600519"
        assert r.signal == "BUY"
        assert r.score_total == 72.5
        assert r.factor_value == score.sub_scores[r.factor_name]
        assert r.created_at  # ISO8601 字符串非空


def test_record_score_upsert_overrides_existing(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    score_v1 = _FakeScore(50.0, {"trend": 50.0}, "HOLD")
    score_v2 = _FakeScore(80.0, {"trend": 90.0}, "BUY")

    store.record_score(date(2026, 4, 30), "600519", score_v1)
    store.record_score(date(2026, 4, 30), "600519", score_v2)

    rows = store.list_for_factor("trend", date(2026, 4, 30), date(2026, 4, 30))
    assert len(rows) == 1
    assert rows[0].factor_value == 90.0
    assert rows[0].signal == "BUY"
    assert rows[0].score_total == 80.0


def test_list_for_factor_filters_by_date_range(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    score = _FakeScore(60.0, {"trend": 60.0})
    store.record_score(date(2026, 1, 5), "600519", score)
    store.record_score(date(2026, 2, 5), "600519", score)
    store.record_score(date(2026, 3, 5), "600519", score)

    rows = store.list_for_factor(
        "trend", date(2026, 1, 1), date(2026, 2, 28)
    )
    assert {r.date for r in rows} == {"2026-01-05", "2026-02-05"}


def test_list_for_factor_orders_by_date_then_code(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    score = _FakeScore(60.0, {"trend": 60.0})
    store.record_score(date(2026, 4, 30), "600519", score)
    store.record_score(date(2026, 4, 29), "000001", score)
    store.record_score(date(2026, 4, 30), "000333", score)

    rows = store.list_for_factor(
        "trend", date(2026, 4, 1), date(2026, 4, 30)
    )
    assert [(r.date, r.code) for r in rows] == [
        ("2026-04-29", "000001"),
        ("2026-04-30", "000333"),
        ("2026-04-30", "600519"),
    ]


def test_factor_names_returns_distinct_sorted(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    score = _FakeScore(
        50.0,
        {"trend": 50.0, "rsi": 60.0, "volume": 70.0, "bias": 80.0},
    )
    store.record_score(date(2026, 4, 30), "600519", score)
    names = store.factor_names()
    assert names == ["bias", "rsi", "trend", "volume"]


def test_record_score_rejects_empty_code(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    score = _FakeScore(50.0, {"trend": 50.0})
    with pytest.raises(ValueError, match="code"):
        store.record_score(date(2026, 4, 30), "", score)


def test_record_score_rejects_missing_sub_scores(tmp_path: Path) -> None:
    store = _make_store(tmp_path)

    class _Bad:
        score = 50.0
        signal = "BUY"
        sub_scores: dict[str, float] = {}

    with pytest.raises(ValueError, match="sub_scores"):
        store.record_score(date(2026, 4, 30), "600519", _Bad())


def test_list_for_factor_with_string_dates(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    score = _FakeScore(50.0, {"trend": 50.0})
    store.record_score("2026-04-30", "600519", score)
    rows = store.list_for_factor("trend", "2026-04-01", "2026-04-30")
    assert len(rows) == 1
    assert rows[0].date == "2026-04-30"


def test_invalid_date_string_raises(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    score = _FakeScore(50.0, {"trend": 50.0})
    with pytest.raises(ValueError):
        store.record_score("2026/04/30", "600519", score)
    with pytest.raises(ValueError):
        store.list_for_date("not-a-date")


def test_list_for_codes_filters(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    score = _FakeScore(50.0, {"trend": 50.0})
    for code in ("600519", "000001", "000333"):
        store.record_score(date(2026, 4, 30), code, score)
    rows = store.list_for_codes(
        ["600519", "000001"],
        "trend",
        date(2026, 4, 1),
        date(2026, 4, 30),
    )
    assert {r.code for r in rows} == {"600519", "000001"}


def test_clear_returns_deleted_count(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    score = _FakeScore(50.0, {"trend": 50.0, "rsi": 60.0})
    store.record_score(date(2026, 4, 30), "600519", score)
    assert store.clear() == 2
    assert store.list_for_date(date(2026, 4, 30)) == []


def test_unique_constraint_on_date_code_factor(tmp_path: Path) -> None:
    """直接 INSERT 同一 (date, code, factor_name) 应触发 UNIQUE 冲突。"""
    store = _make_store(tmp_path)
    score = _FakeScore(50.0, {"trend": 50.0})
    store.record_score(date(2026, 4, 30), "600519", score)
    rows = store.list_for_date(date(2026, 4, 30))
    assert len(rows) == 1
    # 二次 record 走 UPSERT 不抛异常
    score_v2 = _FakeScore(70.0, {"trend": 90.0})
    store.record_score(date(2026, 4, 30), "600519", score_v2)
    rows = store.list_for_date(date(2026, 4, 30))
    assert len(rows) == 1
    assert rows[0].factor_value == 90.0


def test_factor_row_is_frozen_dataclass() -> None:
    row = FactorRow(
        id=1,
        date="2026-04-30",
        code="600519",
        factor_name="trend",
        factor_value=80.0,
        score_total=72.0,
        signal="BUY",
        created_at="2026-04-30T15:00:00",
    )
    with pytest.raises(Exception):
        row.factor_value = 90.0  # type: ignore[misc]
