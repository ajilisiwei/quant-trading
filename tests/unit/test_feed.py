"""backtest.feed 单元测试."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from backtest import feed as feed_mod
from data import storage

pytestmark = pytest.mark.unit


def _df(start: str, days: int = 30) -> pd.DataFrame:
    dates = pd.date_range(start, periods=days, freq="B")
    return pd.DataFrame(
        {
            "date": dates,
            "open": [10.0] * days,
            "high": [10.5] * days,
            "low": [9.5] * days,
            "close": [10.2] * days,
            "volume": [1_000_000.0] * days,
            "amount": [1.02e7] * days,
            "change_pct": [0.0] * days,
        }
    )


class TestNeedRefresh:
    def test_missing_data_needs_refresh(self, isolated_data_dir: Path) -> None:
        assert feed_mod._need_refresh("999999", "20250131") is True

    def test_recent_data_does_not_refresh(self, isolated_data_dir: Path) -> None:
        storage.save_dataframe(_df("2025-01-02", 30), storage.get_stock_path("600519"))
        # 本地数据延伸到 ~2025-02-12, 请求 end=20250115 → 不刷新
        assert feed_mod._need_refresh("600519", "20250115") is False

    def test_stale_data_needs_refresh(self, isolated_data_dir: Path) -> None:
        storage.save_dataframe(_df("2024-12-01", 5), storage.get_stock_path("600519"))
        assert feed_mod._need_refresh("600519", "20250201") is True


class TestSliceToRange:
    def test_inclusive_endpoints(self) -> None:
        df = _df("2025-01-02", 10)
        sliced = feed_mod._slice_to_range(df, "20250106", "20250108")
        assert len(sliced) == 3
        assert pd.to_datetime(sliced["date"]).min().strftime("%Y%m%d") >= "20250106"
        assert pd.to_datetime(sliced["date"]).max().strftime("%Y%m%d") <= "20250108"

    def test_no_bounds(self) -> None:
        df = _df("2025-01-02", 5)
        sliced = feed_mod._slice_to_range(df, None, None)
        assert len(sliced) == 5

    def test_only_start(self) -> None:
        df = _df("2025-01-02", 10)
        sliced = feed_mod._slice_to_range(df, "20250108", None)
        assert pd.to_datetime(sliced["date"]).min().strftime("%Y%m%d") >= "20250108"


class TestEnsureLocalData:
    def test_uses_local_when_available(self, isolated_data_dir: Path) -> None:
        df = _df("2025-01-02", 30)
        storage.save_dataframe(df, storage.get_stock_path("600519"))
        with patch.object(feed_mod, "fetch_daily") as mocked:
            out = feed_mod._ensure_local_data(
                "600519", "20250105", "20250115", "qfq"
            )
        mocked.assert_not_called()
        assert len(out) == 30

    def test_downloads_when_missing(self, isolated_data_dir: Path) -> None:
        with patch.object(
            feed_mod, "fetch_daily", return_value=_df("2025-01-02", 10)
        ) as mocked:
            out = feed_mod._ensure_local_data(
                "600519", "20250101", "20250115", "qfq"
            )
        mocked.assert_called_once()
        assert not out.empty
        # 应已落地到本地
        assert storage.stock_data_exists("600519")

    def test_raises_when_remote_returns_empty(self, isolated_data_dir: Path) -> None:
        with patch.object(feed_mod, "fetch_daily", return_value=pd.DataFrame()):
            with pytest.raises(RuntimeError, match="无数据"):
                feed_mod._ensure_local_data(
                    "600519", "20250101", "20250115", "qfq"
                )


class TestLoadBacktraderData:
    def test_returns_feed_when_data_present(self, isolated_data_dir: Path) -> None:
        storage.save_dataframe(_df("2025-01-02", 30), storage.get_stock_path("600519"))
        feed = feed_mod.load_backtrader_data(
            "600519", "20250102", "20250131"
        )
        assert isinstance(feed, feed_mod.AStockData)

    def test_no_dates_no_local_raises(self, isolated_data_dir: Path) -> None:
        with pytest.raises(RuntimeError, match="未提供日期"):
            feed_mod.load_backtrader_data("999999")

    def test_empty_range_raises(self, isolated_data_dir: Path) -> None:
        storage.save_dataframe(_df("2025-01-02", 10), storage.get_stock_path("600519"))
        with patch.object(
            feed_mod, "_ensure_local_data", return_value=_df("2025-06-01", 5)
        ):
            with pytest.raises(RuntimeError, match="无可用数据"):
                feed_mod.load_backtrader_data(
                    "600519", "20250101", "20250105"
                )
