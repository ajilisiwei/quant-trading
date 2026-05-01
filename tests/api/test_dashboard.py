"""tests/api/test_dashboard.py — Dashboard 聚合接口"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from broker import PaperBroker


pytestmark = pytest.mark.integration


class TestDashboardSummary:
    def test_empty_account(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        response = client.get("/api/dashboard/summary", headers=auth_headers)
        assert response.status_code == 200
        data = response.json()["data"]
        assert "account" in data
        assert "system_health" in data
        assert data["account"]["cash"] == 1_000_000.0
        assert data["account"]["positions_count"] == 0

    def test_with_position_and_trade(
        self,
        client: TestClient,
        auth_headers: dict,
        broker: PaperBroker,
    ) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        broker.take_snapshot({}, date="2026-04-30")

        response = client.get("/api/dashboard/summary", headers=auth_headers)
        data = response.json()["data"]
        assert data["account"]["positions_count"] == 1
        assert data["trades_count"] == 1
        assert data["snapshots_count"] == 1
        assert data["last_snapshot"] == "2026-04-30"

    def test_health_subsystems_present(
        self, client: TestClient, auth_headers: dict
    ) -> None:
        body = client.get(
            "/api/dashboard/summary", headers=auth_headers
        ).json()["data"]
        assert set(body["system_health"]) == {"data", "broker", "feishu", "tasks"}

    def test_no_token_returns_401(self, client: TestClient) -> None:
        response = client.get("/api/dashboard/summary")
        assert response.status_code == 401
