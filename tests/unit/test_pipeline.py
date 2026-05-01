"""data.pipeline 单元测试 (mock fetch_daily / fetch_stock_list)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from data import pipeline, storage

pytestmark = pytest.mark.unit


def _df(days: int = 3, start: str = "2025-01-02") -> pd.DataFrame:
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


# ---------------------------------------------------------------------- #
# _should_skip
# ---------------------------------------------------------------------- #
class TestShouldSkip:
    def test_skip_when_local_data_recent(self, isolated_data_dir: Path) -> None:
        storage.save_dataframe(_df(3, "2025-02-01"), storage.get_stock_path("600519"))
        # 本地最新 2025-02-05，请求起点 2025-01-01 → 应跳过
        assert pipeline._should_skip("600519", "20250101") is True

    def test_no_skip_when_local_too_old(self, isolated_data_dir: Path) -> None:
        storage.save_dataframe(_df(3, "2024-12-01"), storage.get_stock_path("600519"))
        # 本地最新约 2024-12-03 < 起点 20250201 → 不跳过
        assert pipeline._should_skip("600519", "20250201") is False

    def test_no_skip_when_missing(self, isolated_data_dir: Path) -> None:
        assert pipeline._should_skip("999999", "20250101") is False


# ---------------------------------------------------------------------- #
# _download_one
# ---------------------------------------------------------------------- #
class TestDownloadOne:
    def test_returns_skipped_when_local_fresh(self, isolated_data_dir: Path) -> None:
        storage.save_dataframe(_df(3, "2025-02-01"), storage.get_stock_path("600519"))
        with patch.object(pipeline, "fetch_daily") as mocked:
            status = pipeline._download_one("600519", "20250101", "20250131")
        assert status == "skipped"
        mocked.assert_not_called()

    def test_returns_ok_and_writes_file(self, isolated_data_dir: Path) -> None:
        with patch.object(pipeline, "fetch_daily", return_value=_df(5)):
            status = pipeline._download_one("600519", "20250101", "20250131")
        assert status == "ok"
        assert storage.stock_data_exists("600519")

    def test_returns_empty_when_no_data(self, isolated_data_dir: Path) -> None:
        with patch.object(pipeline, "fetch_daily", return_value=pd.DataFrame()):
            status = pipeline._download_one("600519", "20250101", "20250131")
        assert status == "empty"
        # 空数据不应写文件
        assert not storage.stock_data_exists("600519")


# ---------------------------------------------------------------------- #
# download_all_stocks
# ---------------------------------------------------------------------- #
class TestDownloadAllStocks:
    def test_explicit_codes(self, isolated_data_dir: Path) -> None:
        with patch.object(pipeline, "fetch_daily", return_value=_df(3)):
            stats = pipeline.download_all_stocks(
                "20250101",
                "20250131",
                max_workers=1,
                stock_codes=["600519", "000001"],
            )
        assert stats.total == 2
        assert stats.success == 2
        assert stats.skipped == 0
        assert stats.failed == 0
        assert stats.failed_codes == ()

    def test_uses_fetch_stock_list_when_codes_none(
        self, isolated_data_dir: Path
    ) -> None:
        list_df = pd.DataFrame({"code": ["600519", "000001"], "name": ["A", "B"]})
        with (
            patch.object(pipeline, "fetch_stock_list", return_value=list_df),
            patch.object(pipeline, "fetch_daily", return_value=_df(3)),
        ):
            stats = pipeline.download_all_stocks(
                "20250101", "20250131", max_workers=1
            )
        assert stats.total == 2
        assert stats.success == 2

    def test_failure_recorded(self, isolated_data_dir: Path) -> None:
        def fake_fetch(code, start_date, end_date, **_):
            if code == "000001":
                raise RuntimeError("api down")
            return _df(3)

        with patch.object(pipeline, "fetch_daily", side_effect=fake_fetch):
            stats = pipeline.download_all_stocks(
                "20250101",
                "20250131",
                max_workers=1,
                stock_codes=["600519", "000001"],
            )
        assert stats.failed == 1
        assert stats.failed_codes == ("000001",)
        assert stats.success == 1

    def test_skip_counted_separately(self, isolated_data_dir: Path) -> None:
        # 预先写一份"够新"的本地缓存
        storage.save_dataframe(_df(3, "2025-02-01"), storage.get_stock_path("600519"))
        with patch.object(pipeline, "fetch_daily", return_value=_df(3)) as mocked:
            stats = pipeline.download_all_stocks(
                "20250101",
                "20250131",
                max_workers=1,
                stock_codes=["600519", "000001"],
            )
        assert stats.skipped == 1
        assert stats.success == 1
        # 仅未跳过的那只调用了 fetch_daily
        mocked.assert_called_once()


class TestDownloadStatsAsDict:
    def test_dict_keys(self) -> None:
        stats = pipeline.DownloadStats(
            total=10, success=7, skipped=2, failed=1, failed_codes=("000001",)
        )
        d = stats.as_dict()
        assert d == {
            "total": 10,
            "success": 7,
            "skipped": 2,
            "failed": 1,
            "failed_codes": ("000001",),
        }
