"""tests/api/test_settings.py"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration


def test_get_config(client: TestClient, auth_headers: dict) -> None:
    resp = client.get("/api/settings/config", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "config" in data
    assert "path" in data


def test_get_config_raw(client: TestClient, auth_headers: dict) -> None:
    resp = client.get("/api/settings/config/raw", headers=auth_headers)
    assert resp.status_code == 200
    assert "text" in resp.json()["data"]


def test_env_lists_qt_vars(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QT_TEST_FLAG", "yes")
    resp = client.get("/api/settings/env", headers=auth_headers)
    assert resp.status_code == 200
    keys = [it["key"] for it in resp.json()["data"]["items"]]
    assert "QT_TEST_FLAG" in keys


def test_feishu_status(client: TestClient, auth_headers: dict) -> None:
    resp = client.get("/api/settings/feishu", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "configured" in data


def test_feishu_test_no_webhook(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.delenv("QT_FEISHU_WEBHOOK", raising=False)
    from signals import feishu
    # 让 yaml 中的 webhook 也不生效
    monkeypatch.setattr(feishu, "DEFAULT_CONFIG_PATH", tmp_path / "missing.yaml")
    resp = client.post("/api/settings/feishu/test", json={}, headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["sent"] is False


def test_system_health(client: TestClient, auth_headers: dict) -> None:
    resp = client.get("/api/settings/system", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    for key in ("data", "broker", "feishu", "tasks"):
        assert key in data


# ---------------------------------------------------------------------- #
# 危险操作（C3）
# ---------------------------------------------------------------------- #
def test_broker_reset_requires_confirm(
    client: TestClient, auth_headers: dict
) -> None:
    """无 confirm / 错 confirm 必须 BAD_REQUEST."""
    resp = client.post(
        "/api/settings/broker/reset",
        json={"confirm": "wrong"},
        headers=auth_headers,
    )
    assert resp.status_code == 400


def test_broker_reset_with_correct_confirm(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/settings/broker/reset",
        json={"confirm": "broker_reset"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["ok"] is True
    assert data["cash"] == data["initial_cash"]


def test_signals_clear_requires_confirm(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/settings/signals/clear",
        json={"confirm": "nope"},
        headers=auth_headers,
    )
    assert resp.status_code == 400


def test_signals_clear_returns_deleted_count(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/settings/signals/clear",
        json={"confirm": "signals_clear"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["ok"] is True
    assert isinstance(data["deleted"], int)


def test_cache_clear_requires_confirm(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/settings/cache/clear",
        json={"confirm": "wrong"},
        headers=auth_headers,
    )
    assert resp.status_code == 400


def test_cache_clear_with_correct_confirm(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/settings/cache/clear",
        json={"confirm": "cache_clear"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["ok"] is True
    assert isinstance(data["files_removed"], int)
    assert isinstance(data["bytes_freed"], int)
