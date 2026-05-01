"""scripts.account_report 单元测试."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scripts import account_report as ar


pytestmark = pytest.mark.unit


class TestLoadWatchlist:
    def test_reads(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            'portfolio:\n'
            '  watchlist:\n'
            '    - {code: "600519", name: "贵州茅台"}\n'
            '    - {code: "000001", name: "平安银行"}\n',
            encoding="utf-8",
        )
        result = ar._load_watchlist(cfg)
        assert result == [
            {"code": "600519", "name": "贵州茅台"},
            {"code": "000001", "name": "平安银行"},
        ]

    def test_missing_returns_empty(self, tmp_path: Path) -> None:
        assert ar._load_watchlist(tmp_path / "missing.yaml") == []


class TestBuildStats:
    def test_with_positions(self, tmp_path: Path) -> None:
        from broker import PaperBroker

        broker = PaperBroker(db_path=tmp_path / "p.db", initial_cash=100_000.0)
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        # 价格上涨到 12
        prices = {"000001": 12.0}
        stats = ar._build_stats(broker, prices)
        assert stats["positions"] == 1
        # 净值 = 现金 (98999.75) + 市值 (1200) = 100199.75
        assert stats["net_value"] == pytest.approx(100_199.75)
        assert stats["positions_detail"][0]["code"] == "000001"

    def test_empty_account(self, tmp_path: Path) -> None:
        from broker import PaperBroker

        broker = PaperBroker(db_path=tmp_path / "p.db", initial_cash=50_000.0)
        stats = ar._build_stats(broker, {})
        assert stats["positions"] == 0
        assert stats["net_value"] == pytest.approx(50_000.0)


class TestMain:
    def test_skips_when_no_webhook(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ar, "get_webhook_url", lambda: "")
        with patch.object(ar, "open_paper_broker") as mocked_open:
            ar.main()
        mocked_open.assert_not_called()

    def test_sends_summary(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from broker import PaperBroker

        broker = PaperBroker(db_path=tmp_path / "p.db", initial_cash=100_000.0)
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)

        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            'portfolio:\n  watchlist:\n    - {code: "000001", name: "平安"}\n',
            encoding="utf-8",
        )
        monkeypatch.setattr(ar, "DEFAULT_CONFIG_PATH", cfg)
        monkeypatch.setattr(ar, "get_webhook_url", lambda: "https://x")
        monkeypatch.setattr(ar, "open_paper_broker", lambda: broker)
        monkeypatch.setattr(ar, "_collect_prices", lambda codes: {"000001": 11.0})

        with patch.object(
            ar, "send_daily_summary", return_value=True
        ) as mocked_send:
            ar.main()

        mocked_send.assert_called_once()
        kwargs = mocked_send.call_args.kwargs
        assert kwargs["stats"]["positions"] == 1
        assert "000001" in [
            p["code"] for p in kwargs["stats"]["positions_detail"]
        ]


class TestCollectPrices:
    def test_skips_failed_loads(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # 让 _last_close_for 对部分代码返回 None
        def fake_last_close(code: str):
            if code == "BAD":
                return None
            return 10.5

        monkeypatch.setattr(ar, "_last_close_for", fake_last_close)
        result = ar._collect_prices(["A", "BAD", "C"])
        assert result == {"A": 10.5, "C": 10.5}
