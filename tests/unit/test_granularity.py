"""Sprint 16 — Granularity / DataFeed 单元测试."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from data.feed import ParquetFeed, REQUIRED_COLUMNS
from data.granularity import Granularity


# ---------------------------------------------------------------------- #
# Granularity 枚举
# ---------------------------------------------------------------------- #
class TestGranularity:
    def test_values(self) -> None:
        assert Granularity.DAILY.value == "daily"
        assert Granularity.MIN_5.value == "5min"
        assert Granularity.MIN_60.value == "60min"

    def test_bars_per_day(self) -> None:
        assert Granularity.DAILY.bars_per_day == 1
        assert Granularity.MIN_5.bars_per_day == 48
        assert Granularity.MIN_60.bars_per_day == 4

    def test_is_intraday(self) -> None:
        assert not Granularity.DAILY.is_intraday
        assert Granularity.MIN_5.is_intraday
        assert Granularity.MIN_60.is_intraday

    def test_akshare_period(self) -> None:
        assert Granularity.MIN_1.akshare_period == "1"
        assert Granularity.MIN_5.akshare_period == "5"
        assert Granularity.MIN_60.akshare_period == "60"
        # DAILY 没有对应的 akshare period
        assert Granularity.DAILY.akshare_period == ""

    def test_storage_dir_daily(self, tmp_path: Path) -> None:
        d = Granularity.DAILY.storage_dir(base_dir=tmp_path)
        assert d == tmp_path / "daily"

    def test_storage_dir_intraday(self, tmp_path: Path) -> None:
        d = Granularity.MIN_5.storage_dir(base_dir=tmp_path)
        assert d == tmp_path / "intraday" / "5min"

    def test_storage_path(self, tmp_path: Path) -> None:
        p = Granularity.MIN_15.storage_path("600506", base_dir=tmp_path)
        assert p == tmp_path / "intraday" / "15min" / "600506.parquet"

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("daily", Granularity.DAILY),
            ("d", Granularity.DAILY),
            ("day", Granularity.DAILY),
            ("1d", Granularity.DAILY),
            ("5min", Granularity.MIN_5),
            ("5m", Granularity.MIN_5),
            ("m5", Granularity.MIN_5),
            ("60min", Granularity.MIN_60),
            ("m60", Granularity.MIN_60),
        ],
    )
    def test_from_str_aliases(self, raw: str, expected: Granularity) -> None:
        assert Granularity.from_str(raw) == expected

    def test_from_str_invalid(self) -> None:
        with pytest.raises(ValueError):
            Granularity.from_str("4h")
        with pytest.raises(ValueError):
            Granularity.from_str("weekly")


# ---------------------------------------------------------------------- #
# ParquetFeed
# ---------------------------------------------------------------------- #
def _make_intraday_df(start: str, n: int, base_price: float = 100.0) -> pd.DataFrame:
    """造 N 根 5 分钟 bar，从 start 开始（每根 +5 分钟）."""
    times = pd.date_range(start, periods=n, freq="5min")
    return pd.DataFrame(
        {
            "date": times,
            "open": [base_price + i * 0.1 for i in range(n)],
            "high": [base_price + i * 0.1 + 0.05 for i in range(n)],
            "low": [base_price + i * 0.1 - 0.05 for i in range(n)],
            "close": [base_price + i * 0.1 for i in range(n)],
            "volume": [1000 + i for i in range(n)],
            "amount": [100000.0 + i for i in range(n)],
            "change_pct": [0.0 for _ in range(n)],
        }
    )


class TestParquetFeed:
    def test_get_recent_bars_empty_when_no_file(self, tmp_path: Path) -> None:
        feed = ParquetFeed(base_dir=tmp_path)
        df = feed.get_recent_bars("600506", Granularity.MIN_5, 100)
        assert df.empty
        # 列也对得上（空 DataFrame 也带 schema）
        for c in REQUIRED_COLUMNS:
            assert c in df.columns

    def test_latest_bar_time_none_when_no_file(self, tmp_path: Path) -> None:
        feed = ParquetFeed(base_dir=tmp_path)
        assert feed.latest_bar_time("600506", Granularity.MIN_5) is None

    def test_get_recent_bars_with_data(self, tmp_path: Path) -> None:
        df = _make_intraday_df("2026-04-30 09:35:00", 48)
        path = Granularity.MIN_5.storage_path("600506", base_dir=tmp_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path)

        feed = ParquetFeed(base_dir=tmp_path)
        recent = feed.get_recent_bars("600506", Granularity.MIN_5, 10)
        assert len(recent) == 10
        # 升序排列：第一根应该比最后一根早
        assert recent.iloc[0]["date"] < recent.iloc[-1]["date"]
        # tail 语义：取最后 10 根
        assert recent.iloc[-1]["date"] == df.iloc[-1]["date"]

    def test_get_recent_bars_with_end_time(self, tmp_path: Path) -> None:
        df = _make_intraday_df("2026-04-30 09:35:00", 48)
        path = Granularity.MIN_5.storage_path("600506", base_dir=tmp_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path)

        feed = ParquetFeed(base_dir=tmp_path)
        cutoff = datetime(2026, 4, 30, 11, 30, 0)
        recent = feed.get_recent_bars("600506", Granularity.MIN_5, 100, end_time=cutoff)
        # cutoff 之后的 bar 应该被排除
        assert (recent["date"] <= pd.Timestamp(cutoff)).all()
        # 09:35 ~ 11:30 应有 24 根 5 分钟 bar
        assert len(recent) == 24

    def test_latest_bar_time(self, tmp_path: Path) -> None:
        df = _make_intraday_df("2026-04-30 09:35:00", 5)
        path = Granularity.MIN_5.storage_path("600506", base_dir=tmp_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path)

        feed = ParquetFeed(base_dir=tmp_path)
        latest = feed.latest_bar_time("600506", Granularity.MIN_5)
        assert latest is not None
        assert latest == datetime(2026, 4, 30, 9, 55, 0)  # 第 5 根 = 09:55

    def test_missing_required_column_returns_empty(self, tmp_path: Path) -> None:
        # 故意构造一个缺 close 列的 parquet
        df = pd.DataFrame(
            {
                "date": pd.date_range("2026-04-30 09:35:00", periods=5, freq="5min"),
                "open": [100.0] * 5,
                "high": [100.5] * 5,
                "low": [99.5] * 5,
                # 缺 close
                "volume": [1000] * 5,
            }
        )
        path = Granularity.MIN_5.storage_path("600506", base_dir=tmp_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path)

        feed = ParquetFeed(base_dir=tmp_path)
        assert feed.get_recent_bars("600506", Granularity.MIN_5, 100).empty


# ---------------------------------------------------------------------- #
# signals.store kind 字段
# ---------------------------------------------------------------------- #
class TestSignalStoreKind:
    def test_record_intraday_kind(self, tmp_path: Path) -> None:
        from signals.store import SignalStore

        store = SignalStore(db_path=tmp_path / "signals.db")
        run_id = store.record_run(
            passed=[
                {
                    "type": "BUY",
                    "code": "600506",
                    "name": "统一股份",
                    "price": 22.64,
                    "strategy": "dsl_5",
                    "reason": "leg1 触发",
                }
            ],
            blocked=[],
            kind="intraday",
            granularity="5min",
        )
        assert run_id

        # 默认 kind=eod 时不应混入
        store.record_run(
            passed=[
                {"type": "SELL", "code": "002245", "price": 20.0, "strategy": "sma_cross"}
            ],
            blocked=[],
        )

        intraday_rows = store.list_signals(kind="intraday")
        eod_rows = store.list_signals(kind="eod")
        assert len(intraday_rows) == 1
        assert intraday_rows[0]["code"] == "600506"
        assert intraday_rows[0]["kind"] == "intraday"
        assert intraday_rows[0]["granularity"] == "5min"
        assert len(eod_rows) == 1
        assert eod_rows[0]["code"] == "002245"
        assert eod_rows[0]["kind"] == "eod"
        assert eod_rows[0]["granularity"] is None

    def test_migration_idempotent(self, tmp_path: Path) -> None:
        from signals.store import SignalStore

        # 起两个 store —— 第二次不应该再 ALTER（migration 是 IF NOT EXISTS 等价）
        s1 = SignalStore(db_path=tmp_path / "signals.db")
        s1.record_run(
            passed=[{"type": "BUY", "code": "001", "strategy": "x"}],
            blocked=[],
            kind="intraday",
        )
        s2 = SignalStore(db_path=tmp_path / "signals.db")
        rows = s2.list_signals(kind="intraday")
        assert len(rows) == 1
