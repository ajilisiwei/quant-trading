"""tests/api/test_auth.py — Bearer token 鉴权"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration


def test_protected_endpoint_no_token_returns_401(client: TestClient) -> None:
    response = client.get("/api/account")
    assert response.status_code == 401
    body = response.json()
    # 由于使用 HTTPException(detail=...), FastAPI 会用 detail 作为信封内容
    detail = body.get("detail", body)
    assert detail.get("ok") is False
    assert detail["error"]["code"] == "UNAUTHORIZED"


def test_protected_endpoint_wrong_token_returns_401(client: TestClient) -> None:
    response = client.get(
        "/api/account",
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert response.status_code == 401


def test_protected_endpoint_malformed_authorization(client: TestClient) -> None:
    response = client.get(
        "/api/account",
        headers={"Authorization": "NotBearer xyz"},
    )
    assert response.status_code == 401
    body = response.json()
    detail = body.get("detail", body)
    assert "Bearer" in detail["error"]["message"]


def test_protected_endpoint_valid_token_passes(
    client: TestClient, auth_headers: dict
) -> None:
    response = client.get("/api/account", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True


def test_health_remains_public(client: TestClient) -> None:
    """/api/health 必须永远公开，否则启动时无法验证后端在线."""
    response = client.get("/api/health")
    assert response.status_code == 200
