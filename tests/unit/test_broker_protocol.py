"""Sprint 18 P0-0 · BrokerProtocol 契约 + PaperBroker 标注实现该 Protocol.

为后续 EasyTraderBroker / xtquant Broker 等实盘适配提供统一接口；任何
新的 broker 实现必须满足这组方法，否则 ``isinstance(b, BrokerProtocol)``
为 False，CI 直接拦截。
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from broker.paper import PaperBroker
from broker.protocol import (
    AccountSnapshot,
    BrokerProtocol,
    Trade,
)


pytestmark = pytest.mark.unit


@pytest.fixture
def paper_broker(tmp_path: Path) -> PaperBroker:
    return PaperBroker(
        db_path=tmp_path / "paper.db",
        initial_cash=100_000,
        commission=2.5e-4,
    )


class TestBrokerProtocolContract:
    """PaperBroker 必须满足 BrokerProtocol 全部签名."""

    def test_paper_broker_satisfies_protocol(
        self, paper_broker: PaperBroker
    ) -> None:
        """runtime_checkable Protocol 校验."""
        assert isinstance(paper_broker, BrokerProtocol)

    def test_protocol_methods_complete(self) -> None:
        """新 broker 实现 checklist —— 防止漏方法."""
        required = {
            # 查询
            "get_cash",
            "get_initial_cash",
            "get_positions",
            "get_portfolio_value",
            "get_daily_pnl_pct",
            "get_risk_context",
            "list_trades",
            # 写
            "submit_order",
            "take_snapshot",
            "release_t1_locks",
        }
        protocol_attrs = {
            name
            for name in dir(BrokerProtocol)
            if not name.startswith("_") and callable(getattr(BrokerProtocol, name, None))
        }
        missing = required - protocol_attrs
        assert not missing, f"BrokerProtocol 缺方法: {missing}"

    def test_paper_broker_implements_each_method(
        self, paper_broker: PaperBroker
    ) -> None:
        """逐方法校验签名兼容（ducktyping）."""
        for method in [
            "get_cash",
            "get_initial_cash",
            "get_positions",
            "get_portfolio_value",
            "get_daily_pnl_pct",
            "get_risk_context",
            "list_trades",
            "submit_order",
            "take_snapshot",
            "release_t1_locks",
        ]:
            assert hasattr(paper_broker, method), f"PaperBroker 漏 {method}"
            assert callable(getattr(paper_broker, method)), f"{method} 不可调用"


class TestProtocolReturnTypes:
    """端到端类型契约：协议方法返回的对象必须是协议宣告的类型."""

    def test_submit_order_returns_trade(
        self, paper_broker: PaperBroker
    ) -> None:
        trade = paper_broker.submit_order(
            code="000001",
            name="平安银行",
            side="BUY",
            price=12.0,
            qty=100,
        )
        assert isinstance(trade, Trade)
        assert trade.code == "000001"
        assert trade.side == "BUY"

    def test_take_snapshot_returns_account_snapshot(
        self, paper_broker: PaperBroker
    ) -> None:
        snap = paper_broker.take_snapshot({}, date="2026-05-06")
        assert isinstance(snap, AccountSnapshot)
        assert snap.date == "2026-05-06"

    def test_list_trades_returns_list_of_trade(
        self, paper_broker: PaperBroker
    ) -> None:
        paper_broker.submit_order(
            code="000002", name="万科A", side="BUY", price=10.0, qty=100,
        )
        trades = paper_broker.list_trades(limit=10)
        assert isinstance(trades, list)
        assert all(isinstance(t, Trade) for t in trades)
