"""scripts.account_report 单元测试（Sprint 18 多账户重写后）."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from unittest.mock import MagicMock, patch

import pytest

from scripts import account_report as ar


pytestmark = pytest.mark.unit


class _MockSpec:
    def __init__(self, id_: int, name: str, strategy_id: str = "", initial_cash: float = 100_000.0):
        self.id = id_
        self.name = name
        self.strategy_id = strategy_id
        self.initial_cash = initial_cash


# ---------------------------------------------------------------------- #
# _build_account_summary
# ---------------------------------------------------------------------- #
class TestBuildAccountSummary:
    def test_with_positions(self, tmp_path: Path) -> None:
        from broker import PaperBroker

        broker = PaperBroker(db_path=tmp_path / "p.db", initial_cash=100_000.0)
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        prices = {"000001": 12.0}
        spec = _MockSpec(5, "[AI] 测试账户", "dsl_2", 100_000.0)
        summary = ar._build_account_summary(spec, broker, prices)

        assert summary["id"] == 5
        assert summary["name"] == "[AI] 测试账户"
        assert summary["strategy_id"] == "dsl_2"
        # 净值 = 现金（接近 99_000）+ 市值 1200
        assert summary["net_value"] == pytest.approx(100_199.75, abs=1.0)
        assert len(summary["positions"]) == 1
        pos = summary["positions"][0]
        assert pos["code"] == "000001"
        assert pos["last_price"] == 12.0
        # cost=10 → last=12 → +20%
        assert pos["pnl_pct"] == pytest.approx(20.0, abs=0.5)

    def test_empty_account(self, tmp_path: Path) -> None:
        from broker import PaperBroker

        broker = PaperBroker(db_path=tmp_path / "p.db", initial_cash=50_000.0)
        spec = _MockSpec(11, "[基准] 空", "benchmark_hs300", 50_000.0)
        summary = ar._build_account_summary(spec, broker, {})
        assert summary["positions"] == []
        assert summary["net_value"] == pytest.approx(50_000.0)
        assert summary["cumulative_pnl_pct"] == pytest.approx(0.0)


# ---------------------------------------------------------------------- #
# _collect_prices
# ---------------------------------------------------------------------- #
class TestCollectPrices:
    def test_skips_failed_loads(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_last_close(code: str):
            if code == "BAD":
                return None
            return 10.5

        monkeypatch.setattr(ar, "_last_close_for", fake_last_close)
        result = ar._collect_prices(["A", "BAD", "C"])
        assert result == {"A": 10.5, "C": 10.5}


# ---------------------------------------------------------------------- #
# main()
# ---------------------------------------------------------------------- #
class TestMain:
    def test_skips_when_no_webhook(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ar, "get_webhook_url", lambda: "")
        with patch.object(ar, "get_default_manager") as mocked:
            ar.main()
        mocked.assert_not_called()

    def test_skips_when_no_accounts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(ar, "get_webhook_url", lambda: "https://x")
        fake_mgr = MagicMock()
        fake_mgr.list.return_value = []
        monkeypatch.setattr(ar, "get_default_manager", lambda: fake_mgr)
        with patch.object(ar, "send_multi_account_summary") as mocked_send:
            ar.main()
        mocked_send.assert_not_called()

    def test_aggregates_multi_accounts_and_pushes(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from broker import PaperBroker

        # 两个账户：一个有持仓，一个空
        b1 = PaperBroker(db_path=tmp_path / "a1.db", initial_cash=100_000.0)
        b1.submit_order("000001", "平安", "BUY", 10.0, 100)
        b2 = PaperBroker(db_path=tmp_path / "a2.db", initial_cash=50_000.0)

        spec1 = _MockSpec(5, "[AI] A1", "dsl_2", 100_000.0)
        spec2 = _MockSpec(6, "[AI] A2", "dsl_47", 50_000.0)

        fake_mgr = MagicMock()
        fake_mgr.list.return_value = [spec1, spec2]
        fake_mgr.get_broker.side_effect = lambda aid: {5: b1, 6: b2}[aid]
        monkeypatch.setattr(ar, "get_default_manager", lambda: fake_mgr)

        monkeypatch.setattr(ar, "get_webhook_url", lambda: "https://x")
        monkeypatch.setattr(ar, "_collect_prices", lambda codes: {"000001": 11.0})

        with patch.object(
            ar, "send_multi_account_summary", return_value=True
        ) as mocked_send:
            ar.main()

        mocked_send.assert_called_once()
        kwargs = mocked_send.call_args.kwargs
        accounts = kwargs["accounts"]
        assert len(accounts) == 2
        # 第一个账户应有持仓
        a1 = next(a for a in accounts if a["id"] == 5)
        assert len(a1["positions"]) == 1
        assert a1["positions"][0]["code"] == "000001"
        # 第二个空
        a2 = next(a for a in accounts if a["id"] == 6)
        assert a2["positions"] == []

    def test_take_snapshot_uses_real_prices_not_cost(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """C1 回归：account_report 必须把真实价传给 take_snapshot，
        而不是让 PaperBroker 退化到 avg_cost 兜底（连续多日 portfolio_value 冻结）。
        """
        from broker import PaperBroker

        broker = PaperBroker(db_path=tmp_path / "p.db", initial_cash=100_000.0)
        broker.submit_order("600506", "统一股份", "BUY", 18.45, 5400)

        spec = _MockSpec(5, "[AI] 600506", "dsl_55", 100_000.0)
        fake_mgr = MagicMock()
        fake_mgr.list.return_value = [spec]
        fake_mgr.get_broker.side_effect = lambda aid: broker
        monkeypatch.setattr(ar, "get_default_manager", lambda: fake_mgr)
        monkeypatch.setattr(ar, "get_webhook_url", lambda: "https://x")
        # 关键：模拟真实 last close 与 avg_cost(18.45) 不一样
        real_last_close = 22.64
        monkeypatch.setattr(ar, "_collect_prices", lambda codes: {"600506": real_last_close})

        with patch.object(ar, "send_multi_account_summary", return_value=True):
            ar.main()

        # 验证 daily_snapshots 写入的 positions_value 基于真实价（22.64），
        # 而不是 avg_cost 18.45 × 5400 = 99630
        with closing(sqlite3.connect(tmp_path / "p.db")) as conn:
            row = conn.execute(
                "SELECT positions_value, portfolio_value FROM daily_snapshots "
                "ORDER BY date DESC LIMIT 1"
            ).fetchone()
        assert row is not None, "应当至少写一条 snapshot"
        positions_value, portfolio_value = row
        expected_positions_value = real_last_close * 5400  # = 122_256
        assert positions_value == pytest.approx(expected_positions_value, rel=1e-6), (
            f"positions_value={positions_value} 没用真实价，疑似 avg_cost 兜底（应为 {expected_positions_value}）"
        )
        # 兜底反例：99630 一定不应该出现
        assert abs(positions_value - 18.45 * 5400) > 1.0, (
            "positions_value 恰好等于 avg_cost × qty，C1 bug 复现"
        )
