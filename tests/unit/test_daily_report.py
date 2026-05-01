"""scripts.daily_report 单元测试."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from scripts import daily_report

pytestmark = pytest.mark.unit


def _df_two_days(prev_close: float, last_close: float) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.to_datetime(["2026-04-29", "2026-04-30"]),
            "open": [prev_close, last_close * 0.99],
            "high": [prev_close * 1.01, last_close * 1.01],
            "low": [prev_close * 0.99, last_close * 0.98],
            "close": [prev_close, last_close],
            "volume": [1_000_000.0, 1_200_000.0],
            "amount": [1e7, 1.2e7],
            "change_pct": [0.0, 0.0],
        }
    )


class TestLoadWatchlist:
    def test_reads_codes_and_names(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            "portfolio:\n"
            "  watchlist:\n"
            '    - {code: "600519", name: "贵州茅台"}\n'
            '    - {code: "000001", name: "平安银行"}\n',
            encoding="utf-8",
        )
        result = daily_report._load_watchlist(cfg)
        assert result == [
            {"code": "600519", "name": "贵州茅台"},
            {"code": "000001", "name": "平安银行"},
        ]

    def test_missing_file_returns_empty(self, tmp_path: Path) -> None:
        assert daily_report._load_watchlist(tmp_path / "missing.yaml") == []

    def test_invalid_entries_filtered(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            "portfolio:\n"
            "  watchlist:\n"
            '    - {code: "600519"}\n'      # 缺 name → 仍保留 (name 默认为 "")
            "    - bogus_string\n"          # 非 dict → 丢弃
            '    - {name: "无代码"}\n',     # 缺 code → 丢弃
            encoding="utf-8",
        )
        result = daily_report._load_watchlist(cfg)
        assert result == [{"code": "600519", "name": ""}]

    def test_no_portfolio_key(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text("other_key: 1\n", encoding="utf-8")
        assert daily_report._load_watchlist(cfg) == []


class TestSummarizeStock:
    def test_computes_change_pct(self) -> None:
        df = _df_two_days(prev_close=10.0, last_close=10.5)
        with patch.object(daily_report, "fetch_daily", return_value=df):
            snap = daily_report._summarize_stock("600519", "贵州茅台")
        assert snap is not None
        assert snap["code"] == "600519"
        assert snap["close"] == pytest.approx(10.5)
        assert snap["prev_close"] == pytest.approx(10.0)
        assert snap["change_pct"] == pytest.approx(5.0, abs=0.01)
        assert snap["date"] == "2026-04-30"

    def test_single_row_yields_zero_pct(self) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-04-30"]),
                "close": [11.0],
            }
        )
        with patch.object(daily_report, "fetch_daily", return_value=df):
            snap = daily_report._summarize_stock("600519", "贵州茅台")
        assert snap is not None
        assert snap["change_pct"] == 0.0

    def test_empty_returns_none(self) -> None:
        with patch.object(daily_report, "fetch_daily", return_value=pd.DataFrame()):
            assert daily_report._summarize_stock("600519", "贵州茅台") is None

    def test_fetch_exception_returns_none(self) -> None:
        with patch.object(
            daily_report, "fetch_daily", side_effect=RuntimeError("network")
        ):
            assert daily_report._summarize_stock("600519", "贵州茅台") is None


class TestBuildStats:
    def test_empty(self) -> None:
        stats = daily_report._build_stats([])
        assert stats["positions"] == 0
        assert stats["daily_pnl"] == 0.0

    def test_average(self) -> None:
        snapshots = [
            {"code": "600519", "name": "贵州茅台", "close": 1700.0, "change_pct": 2.0},
            {"code": "000001", "name": "平安银行", "close": 11.5, "change_pct": -1.0},
        ]
        stats = daily_report._build_stats(snapshots)
        assert stats["positions"] == 2
        assert stats["daily_pnl"] == pytest.approx(0.5)
        assert stats["daily_pnl_pct"] == pytest.approx(0.5)
        assert len(stats["positions_detail"]) == 2
        # 持仓明细包含格式化后的价格 + 涨跌幅
        first = stats["positions_detail"][0]
        assert "+2.00%" in first["qty"]


class TestMain:
    def test_skips_when_no_webhook(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(
            daily_report, "DEFAULT_CONFIG_PATH", tmp_path / "missing.yaml"
        )
        monkeypatch.setattr(daily_report, "get_webhook_url", lambda: "")
        with patch.object(daily_report, "send_daily_summary") as mocked:
            daily_report.main()
        mocked.assert_not_called()

    def test_skips_when_watchlist_empty(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text("portfolio:\n  watchlist: []\n", encoding="utf-8")
        monkeypatch.setattr(daily_report, "DEFAULT_CONFIG_PATH", cfg)
        monkeypatch.setattr(daily_report, "get_webhook_url", lambda: "https://x")
        with patch.object(daily_report, "send_daily_summary") as mocked:
            daily_report.main()
        mocked.assert_not_called()

    def test_sends_summary_for_each_watchlist_entry(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            "portfolio:\n"
            "  watchlist:\n"
            '    - {code: "600519", name: "贵州茅台"}\n'
            '    - {code: "000001", name: "平安银行"}\n',
            encoding="utf-8",
        )
        monkeypatch.setattr(daily_report, "DEFAULT_CONFIG_PATH", cfg)
        monkeypatch.setattr(daily_report, "get_webhook_url", lambda: "https://x")

        df = _df_two_days(prev_close=10.0, last_close=10.5)
        with (
            patch.object(daily_report, "fetch_daily", return_value=df),
            patch.object(
                daily_report, "send_daily_summary", return_value=True
            ) as mocked_send,
        ):
            daily_report.main()

        mocked_send.assert_called_once()
        kwargs = mocked_send.call_args.kwargs
        assert kwargs["date"] == "2026-04-30"
        assert kwargs["stats"]["positions"] == 2
        assert kwargs["signals_today"] == []

    def test_skips_when_all_fetches_fail(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            'portfolio:\n  watchlist:\n    - {code: "600519", name: "x"}\n',
            encoding="utf-8",
        )
        monkeypatch.setattr(daily_report, "DEFAULT_CONFIG_PATH", cfg)
        monkeypatch.setattr(daily_report, "get_webhook_url", lambda: "https://x")
        with (
            patch.object(daily_report, "fetch_daily", side_effect=RuntimeError("net")),
            patch.object(daily_report, "send_daily_summary") as mocked_send,
        ):
            daily_report.main()
        mocked_send.assert_not_called()
