"""tests/api/test_health.py"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration


def test_health_no_token_required(client: TestClient) -> None:
    # /api/health 是公开端点，不带 token 也能访问
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["data"]["status"] == "ok"
    assert body["data"]["service"] == "quant-trading-api"
    assert "version" in body["data"]


def test_envelope_meta_present(client: TestClient) -> None:
    response = client.get("/api/health")
    body = response.json()
    assert "meta" in body
    assert "request_id" in body["meta"]
    assert len(body["meta"]["request_id"]) >= 8
    assert "ts" in body["meta"]


def test_health_broker_returns_summary(
    client: TestClient, auth_headers: dict
) -> None:
    response = client.get("/api/health/broker")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["data"]["status"] == "ok"
    assert body["data"]["cash"] == 1_000_000.0
    assert body["data"]["trades_count"] == 0
    assert body["data"]["currency"] == "RMB"


def test_openapi_json_accessible(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    assert spec["info"]["title"] == "Quant Trading API"
    paths = spec["paths"]
    assert "/api/health" in paths
    assert "/api/account" in paths


def test_docs_page_accessible(client: TestClient) -> None:
    response = client.get("/docs")
    assert response.status_code == 200
    assert "Swagger UI" in response.text or "swagger-ui" in response.text
