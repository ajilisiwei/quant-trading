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
            broker.submit_order("000001", "A", "BUY", 10.0, 1)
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
