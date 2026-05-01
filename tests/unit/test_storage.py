"""data.storage 单元测试."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from data import storage

pytestmark = pytest.mark.unit


def _make_df(n: int = 3) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.date_range("2025-01-02", periods=n, freq="B"),
            "open": [10.0 + i for i in range(n)],
            "high": [11.0 + i for i in range(n)],
            "low": [9.0 + i for i in range(n)],
            "close": [10.5 + i for i in range(n)],
            "volume": [1_000 * (i + 1) for i in range(n)],
            "amount": [10_500.0 * (i + 1) for i in range(n)],
            "change_pct": [0.0] * n,
        }
    )


class TestGetStockPath:
    def test_default_data_type(self, tmp_path: Path) -> None:
        p = storage.get_stock_path("600519", base_dir=tmp_path)
        assert p == tmp_path / "daily" / "600519.parquet"

    def test_stock_list_data_type(self, tmp_path: Path) -> None:
        p = storage.get_stock_path("600519", data_type="stock_list", base_dir=tmp_path)
        assert p == tmp_path / "stock_list" / "600519.parquet"

    def test_invalid_data_type_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="data_type"):
            storage.get_stock_path("600519", data_type="bogus", base_dir=tmp_path)

    def test_uses_settings_when_no_base_dir(self, isolated_data_dir: Path) -> None:
        p = storage.get_stock_path("000001")
        assert p.parent == isolated_data_dir / "daily"


class TestSaveLoadRoundTrip:
    def test_roundtrip(self, tmp_path: Path) -> None:
        df = _make_df()
        path = tmp_path / "sub" / "x.parquet"
        storage.save_dataframe(df, path)
        assert path.exists()
        loaded = storage.load_dataframe(path)
        pd.testing.assert_frame_equal(
            loaded.reset_index(drop=True),
            df.reset_index(drop=True),
            check_dtype=False,
        )

    def test_save_creates_parents(self, tmp_path: Path) -> None:
        path = tmp_path / "a" / "b" / "c" / "x.parquet"
        storage.save_dataframe(_make_df(1), path)
        assert path.exists()

    def test_load_missing_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            storage.load_dataframe(tmp_path / "no.parquet")


class TestExistsAndLastDate:
    def test_exists_true_after_save(self, isolated_data_dir: Path) -> None:
        df = _make_df()
        storage.save_dataframe(df, storage.get_stock_path("600519"))
        assert storage.stock_data_exists("600519") is True

    def test_exists_false_when_missing(self, isolated_data_dir: Path) -> None:
        assert storage.stock_data_exists("999999") is False

    def test_last_date_returns_max(self, isolated_data_dir: Path) -> None:
        df = _make_df(5)
        storage.save_dataframe(df, storage.get_stock_path("600519"))
        last = storage.get_data_last_date("600519")
        assert last == df["date"].max()

    def test_last_date_none_when_missing(self, isolated_data_dir: Path) -> None:
        assert storage.get_data_last_date("999999") is None

    def test_last_date_none_when_empty_df(self, isolated_data_dir: Path) -> None:
        empty = pd.DataFrame(columns=["date", "close"])
        storage.save_dataframe(empty, storage.get_stock_path("600519"))
        assert storage.get_data_last_date("600519") is None
