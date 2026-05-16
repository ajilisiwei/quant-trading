"""data.index_fetcher 单元测试 (无需网络).

通过 mock _fetch_via_akshare 验证缓存读写、区间裁剪、buy-and-hold 基准生成。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from data import index_fetcher as ix


pytestmark = pytest.mark.unit


def _make_df(start: str, end: str, base: float = 1000.0) -> pd.DataFrame:
    dates = pd.date_range(start, end, freq="B")
    n = len(dates)
    closes = [base + i for i in range(n)]
    return pd.DataFrame(
        {
            "date": dates,
            "open": closes,
            "high": [c + 1 for c in closes],
            "low": [c - 1 for c in closes],
            "close": closes,
        }
    )


@pytest.fixture
def isolated_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把 INDEX_CACHE_DIR 重定向到临时目录，避免污染真实缓存。"""
    monkeypatch.setattr(ix, "INDEX_CACHE_DIR", tmp_path / "indexes")
    return tmp_path / "indexes"


class TestFetchIndexDaily:
    def test_returns_data_from_remote_then_caches(
        self, isolated_cache: Path
    ) -> None:
        df = _make_df("2026-01-01", "2026-01-31")
        with patch.object(ix, "_fetch_via_akshare", return_value=df) as mocked:
            out = ix.fetch_index_daily(
                symbol="000300",
                start_date="20260101",
                end_date="20260131",
            )
        assert not out.empty
        assert "close" in out.columns
        # 第二次调用应直接命中缓存
        with patch.object(ix, "_fetch_via_akshare") as mocked2:
            out2 = ix.fetch_index_daily(
                symbol="000300",
                start_date="20260101",
                end_date="20260131",
            )
        mocked2.assert_not_called()
        assert len(out2) == len(out)
        assert mocked.call_count == 1

    def test_returns_empty_on_remote_failure_no_cache(
        self, isolated_cache: Path
    ) -> None:
        with patch.object(ix, "_fetch_via_akshare", return_value=None):
            out = ix.fetch_index_daily(
                symbol="000300",
                start_date="20260101",
                end_date="20260131",
            )
        assert out.empty

    def test_falls_back_to_cache_on_remote_failure(
        self, isolated_cache: Path
    ) -> None:
        # 先建立缓存
        df = _make_df("2026-01-01", "2026-01-31")
        with patch.object(ix, "_fetch_via_akshare", return_value=df):
            ix.fetch_index_daily(
                "000300", start_date="20260101", end_date="20260131"
            )
        # 再次拉取，缓存覆盖期需要扩展，但远程失败 → 应使用旧缓存
        with patch.object(ix, "_fetch_via_akshare", return_value=None):
            out = ix.fetch_index_daily(
                "000300", start_date="20260101", end_date="20260228"
            )
        # 缓存里只有 1 月的数据，被回退使用
        assert not out.empty

    def test_slices_to_target_range(self, isolated_cache: Path) -> None:
        df = _make_df("2026-01-01", "2026-03-31")
        with patch.object(ix, "_fetch_via_akshare", return_value=df):
            out = ix.fetch_index_daily(
                "000300", start_date="20260201", end_date="20260228"
            )
        assert (out["date"] >= pd.Timestamp("2026-02-01")).all()
        assert (out["date"] <= pd.Timestamp("2026-02-28")).all()


class TestBuildIndexBaseline:
    def test_returns_equity_series_and_return_pct(
        self, isolated_cache: Path
    ) -> None:
        df = _make_df("2026-01-01", "2026-01-31")  # 22 个工作日
        with patch.object(ix, "_fetch_via_akshare", return_value=df):
            equity, ret_pct = ix.build_index_baseline(
                initial_value=100_000.0,
                start_date="20260101",
                end_date="20260131",
                symbol="000300",
            )
        assert len(equity) == len(df)
        # 每个 point 有 date + value
        assert all("date" in p and "value" in p for p in equity)
        # 起始日 value 应等于 initial_value
        assert equity[0]["value"] == pytest.approx(100_000.0, rel=1e-6)
        # 最终收益率应反映 close 涨跌（首日 1000 → 末日 ~1021）
        first_close = float(df["close"].iloc[0])
        last_close = float(df["close"].iloc[-1])
        expected_pct = (last_close / first_close - 1.0) * 100.0
        assert ret_pct == pytest.approx(expected_pct, rel=1e-3)

    def test_empty_when_data_missing(self, isolated_cache: Path) -> None:
        with patch.object(ix, "_fetch_via_akshare", return_value=None):
            equity, ret_pct = ix.build_index_baseline(
                initial_value=100_000.0,
                start_date="20260101",
                end_date="20260131",
            )
        assert equity == []
        assert ret_pct is None

    def test_zero_close_safe(self, isolated_cache: Path) -> None:
        bad_df = pd.DataFrame(
            {
                "date": pd.date_range("2026-01-01", periods=3, freq="B"),
                "open": [0, 0, 0],
                "high": [0, 0, 0],
                "low": [0, 0, 0],
                "close": [0.0, 0.0, 0.0],
            }
        )
        with patch.object(ix, "_fetch_via_akshare", return_value=bad_df):
            equity, ret_pct = ix.build_index_baseline(
                initial_value=100_000.0,
                start_date="20260101",
                end_date="20260105",
            )
        assert equity == []
        assert ret_pct is None


# ---------------------------------------------------------------------- #
# East Money → Sina fallback (网络层失败)
# ---------------------------------------------------------------------- #
class TestEastSinaFallback:
    def test_east_connection_error_falls_back_to_sina(
        self, isolated_cache: Path,
    ) -> None:
        from http.client import RemoteDisconnected

        sina_df = pd.DataFrame({
            "date": pd.date_range("2026-04-25", periods=5, freq="B"),
            "open": [3500.0, 3510, 3520, 3530, 3540],
            "high": [3510.0, 3520, 3530, 3540, 3550],
            "low": [3490.0, 3500, 3510, 3520, 3530],
            "close": [3505.0, 3515, 3525, 3535, 3545],
        })

        def _raise_east(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 closed")

        with patch("akshare.index_zh_a_hist", side_effect=_raise_east):
            with patch("akshare.stock_zh_index_daily", return_value=sina_df) as sina_mock:
                df = ix.fetch_index_daily(
                    symbol="000300",
                    start_date="20260425",
                    end_date="20260501",
                    use_cache=False,
                )

        sina_mock.assert_called_once_with(symbol="sh000300")
        assert not df.empty
        assert len(df) == 5

    def test_to_sina_symbol_prefix_mapping(self) -> None:
        assert ix._to_sina_symbol("000300") == "sh000300"
        assert ix._to_sina_symbol("399001") == "sz399001"
        assert ix._to_sina_symbol("000688") == "sh000688"
        # 非法 → None
        assert ix._to_sina_symbol("abc") is None
        assert ix._to_sina_symbol("12345") is None  # 长度不够
        assert ix._to_sina_symbol("") is None
