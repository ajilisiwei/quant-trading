"""tests/api/test_account.py"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from broker import PaperBroker


pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------- #
# GET /api/account
# ---------------------------------------------------------------------- #
class TestAccountSummary:
    def test_empty_account(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        response = client.get("/api/account", headers=auth_headers)
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["type"] == "paper"
        assert data["currency"] == "RMB"
        assert data["cash"] == 1_000_000.0
        assert data["portfolio_value"] == 1_000_000.0
        assert data["positions_count"] == 0
        assert data["initial_cash"] == 1_000_000.0

    def test_after_buy(
        self,
        client: TestClient,
        auth_headers: dict,
        broker: PaperBroker,
    ) -> None:
        broker.submit_order("000001", "平安银行", "BUY", 10.0, 100)
        response = client.get("/api/account", headers=auth_headers)
        data = response.json()["data"]
        assert data["positions_count"] == 1
        assert data["cash"] < 1_000_000.0


# ---------------------------------------------------------------------- #
# GET /api/account/positions
# ---------------------------------------------------------------------- #
class TestPositions:
    def test_empty(self, client: TestClient, auth_headers: dict) -> None:
        response = client.get("/api/account/positions", headers=auth_headers)
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["items"] == []
        assert data["total"] == 0

    def test_with_position(
        self,
        client: TestClient,
        auth_headers: dict,
        broker: PaperBroker,
    ) -> None:
        broker.submit_order("600506", "统一", "BUY", 22.64, 100)
        response = client.get("/api/account/positions", headers=auth_headers)
        data = response.json()["data"]
        assert data["total"] == 1
        item = data["items"][0]
        assert item["code"] == "600506"
        assert item["name"] == "统一"
        assert item["qty"] == 100
        assert item["cost"] == pytest.approx(22.64)
        assert item["market"] == "ASHARE"
        assert item["currency"] == "RMB"


# ---------------------------------------------------------------------- #
# GET /api/account/trades
# ---------------------------------------------------------------------- #
class TestTrades:
    def test_empty(self, client: TestClient, auth_headers: dict) -> None:
        response = client.get("/api/account/trades", headers=auth_headers)
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["items"] == []

    def test_returns_in_reverse_order(
        self,
        client: TestClient,
        auth_headers: dict,
        broker: PaperBroker,
    ) -> None:
        broker.submit_order("000001", "A", "BUY", 10.0, 100)
        broker.submit_order("600519", "B", "BUY", 1700.0, 100)
        response = client.get("/api/account/trades", headers=auth_headers)
        items = response.json()["data"]["items"]
        assert len(items) == 2
        assert items[0]["code"] == "600519"  # 最新在前
        assert items[1]["code"] == "000001"

    def test_limit_parameter(
        self,
        client: TestClient,
        auth_headers: dict,
        broker: PaperBroker,
    ) -> None:
        for _ in range(5):
            broker.submit_order(
                "000001", "A", "BUY", 10.0, 1, enforce_ashare_rules=False
            )
        response = client.get(
            "/api/account/trades?limit=3", headers=auth_headers
        )
        assert response.status_code == 200
        assert len(response.json()["data"]["items"]) == 3

    def test_invalid_limit_returns_400(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        response = client.get(
            "/api/account/trades?limit=0", headers=auth_headers
        )
        assert response.status_code == 400
        body = response.json()
        assert body["ok"] is False
        assert body["error"]["code"] == "BAD_REQUEST"


# ---------------------------------------------------------------------- #
# GET /api/account/snapshots
# ---------------------------------------------------------------------- #
class TestSnapshots:
    def test_empty(self, client: TestClient, auth_headers: dict) -> None:
        response = client.get("/api/account/snapshots", headers=auth_headers)
        assert response.status_code == 200
        assert response.json()["data"]["total"] == 0

    def test_with_snapshots(
        self,
        client: TestClient,
        auth_headers: dict,
        broker: PaperBroker,
    ) -> None:
        broker.take_snapshot({}, date="2026-04-29")
        broker.take_snapshot({}, date="2026-04-30")
        response = client.get("/api/account/snapshots", headers=auth_headers)
        items = response.json()["data"]["items"]
        assert len(items) == 2
        assert items[0]["date"] == "2026-04-30"  # 倒序
        assert items[0]["currency"] == "RMB"


# ---------------------------------------------------------------------- #
# 信封格式
# ---------------------------------------------------------------------- #
class TestEnvelope:
    def test_success_envelope_shape(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        body = client.get("/api/account", headers=auth_headers).json()
        assert set(body.keys()) >= {"ok", "data", "meta"}
        assert body["ok"] is True
        assert "request_id" in body["meta"]
        assert "ts" in body["meta"]

    def test_validation_error_envelope_shape(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        body = client.get(
            "/api/account/trades?limit=-1", headers=auth_headers
        ).json()
        assert body["ok"] is False
        assert body["error"]["code"] == "BAD_REQUEST"
        assert "errors" in body["error"]["details"]


# ---------------------------------------------------------------------- #
# POST /api/account/manual_order
# ---------------------------------------------------------------------- #
class TestManualOrder:
    @pytest.fixture(autouse=True)
    def _disable_prev_close_lookup(self, monkeypatch):
        """Mock 本地 prev_close 查找返回 None，避开涨跌停校验干扰主流程测试.

        TestAShareRules 已专项覆盖涨跌停规则。
        """
        from api.routers import account as account_router
        monkeypatch.setattr(
            account_router, "_try_lookup_prev_close", lambda code, market: None
        )

    def test_buy_succeeds_and_persists(
        self, client: TestClient, auth_headers: dict, broker: PaperBroker
    ) -> None:
        body = {
            "code": "600519",
            "name": "贵州茅台",
            "side": "BUY",
            "price": 1700.0,
            "qty": 100,  # A 股 100 股粒度
            "note": "manual",
        }
        response = client.post(
            "/api/account/manual_order", json=body, headers=auth_headers
        )
        assert response.status_code == 200
        trade = response.json()["data"]
        assert trade["side"] == "BUY"
        assert trade["qty"] == 100
        assert trade["cash_delta"] < 0

        # broker 状态确实改变
        assert "600519" in broker.get_positions({})

    def test_insufficient_cash_returns_422(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        body = {
            "code": "600519",
            "name": "X",
            "side": "BUY",
            "price": 100000.0,
            "qty": 100,
        }
        response = client.post(
            "/api/account/manual_order", json=body, headers=auth_headers
        )
        assert response.status_code == 422
        envelope = response.json()
        assert envelope["ok"] is False
        assert envelope["error"]["code"] == "INSUFFICIENT_CASH"

    def test_insufficient_position_returns_422(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        body = {
            "code": "999999",
            "name": "X",
            "side": "SELL",
            "price": 10.0,
            "qty": 100,
        }
        response = client.post(
            "/api/account/manual_order", json=body, headers=auth_headers
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INSUFFICIENT_POSITION"

    def test_invalid_side_returns_400(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        body = {"code": "X", "side": "HOLD", "price": 10.0, "qty": 1}
        response = client.post(
            "/api/account/manual_order", json=body, headers=auth_headers
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "BAD_REQUEST"

    def test_zero_qty_returns_400(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        body = {"code": "X", "side": "BUY", "price": 10.0, "qty": 0}
        response = client.post(
            "/api/account/manual_order", json=body, headers=auth_headers
        )
        assert response.status_code == 400

    def test_crypto_fractional_qty(
        self, client: TestClient, auth_headers: dict, broker: PaperBroker
    ) -> None:
        body = {
            "code": "BTC/USDT",
            "name": "Bitcoin",
            "side": "BUY",
            "price": 50000.0,
            "qty": 0.001,
            "market": "BINANCE",
            "currency": "USDT",
        }
        response = client.post(
            "/api/account/manual_order", json=body, headers=auth_headers
        )
        assert response.status_code == 200
        trade = response.json()["data"]
        assert trade["qty"] == pytest.approx(0.001)
        assert trade["market"] == "BINANCE"
        assert trade["currency"] == "USDT"


# ---------------------------------------------------------------------- #
# POST /api/account/snapshot
# ---------------------------------------------------------------------- #
class TestTakeSnapshot:
    def test_default_today(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        response = client.post(
            "/api/account/snapshot", headers=auth_headers
        )
        assert response.status_code == 200
        snap = response.json()["data"]
        assert "date" in snap
        assert snap["portfolio_value"] == 1_000_000.0

    def test_explicit_date_and_prices(
        self,
        client: TestClient,
        auth_headers: dict,
        broker: PaperBroker,
    ) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        body = {"date": "2026-04-30", "prices": {"000001": 12.0}}
        response = client.post(
            "/api/account/snapshot", json=body, headers=auth_headers
        )
        snap = response.json()["data"]
        assert snap["date"] == "2026-04-30"
        # cash 98999.75 + market_value 1200 = 100199.75
        assert snap["portfolio_value"] == pytest.approx(1_000_199.75)


# ---------------------------------------------------------------------- #
# Phase A4 · manual_order 走风控
# ---------------------------------------------------------------------- #
class TestManualOrderRiskGate:
    def test_blacklist_blocks_manual_order(
        self,
        client: TestClient,
        auth_headers: dict,
        tmp_path,
        monkeypatch,
    ) -> None:
        # 临时 config 含黑名单
        from pathlib import Path
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            "risk:\n"
            "  max_position_pct: 0.30\n"
            "  daily_loss_limit_pct: -3.0\n"
            "  blacklist:\n"
            "    - code: '600519'\n"
            "      reason: '测试拉黑'\n",
            encoding="utf-8",
        )
        # 替换 risk 模块的 config 路径
        import risk.config_loader as rcl
        monkeypatch.setattr(rcl, "DEFAULT_CONFIG_PATH", cfg)

        body = {
            "code": "600519",
            "name": "贵州茅台",
            "side": "BUY",
            "price": 1500.0,
            "qty": 100,
        }
        resp = client.post("/api/account/manual_order", json=body, headers=auth_headers)
        assert resp.status_code == 422
        err = resp.json()["error"]
        assert err["code"] == "RISK_BLOCKED"
        assert "测试拉黑" in err["message"] or "黑名单" in err["message"]

    def test_normal_order_passes_through_risk(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        # 默认无规则，正常下单仍通过
        body = {
            "code": "000001",
            "name": "平安银行",
            "side": "BUY",
            "price": 11.0,
            "qty": 100,
        }
        resp = client.post("/api/account/manual_order", json=body, headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["data"]["code"] == "000001"
