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


def test_env_masks_sensitive_keys(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """API key / 飞书 secret / token / password / webhook 一律视为敏感，不回显原值."""
    monkeypatch.setenv("QT_DEEPSEEK_KEY", "sk-secret-deepseek-1234567890")
    monkeypatch.setenv("QT_FEISHU_SECRET", "feishu-signing-secret-xyz")
    monkeypatch.setenv("QT_FEISHU_WEBHOOK", "https://open.feishu.cn/abc123")
    monkeypatch.setenv("QT_DB_PASSWORD", "p@ssw0rd!")
    # 不动 QT_API_TOKEN（fixture 已设为 test-token-fixture）；本 case 验证它本身也被识别
    sensitive_keys = (
        "QT_DEEPSEEK_KEY",
        "QT_FEISHU_SECRET",
        "QT_API_TOKEN",
        "QT_FEISHU_WEBHOOK",
        "QT_DB_PASSWORD",
    )
    # 非敏感对照：BASE_URL / DATA_DIR / 普通配置项
    monkeypatch.setenv("QT_DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("QT_FEISHU_SANDBOX", "1")

    resp = client.get("/api/settings/env", headers=auth_headers)
    assert resp.status_code == 200
    by_key = {it["key"]: it for it in resp.json()["data"]["items"]}

    # 敏感 key 必须 sensitive=True 且 value 不含原值
    for k in sensitive_keys:
        item = by_key[k]
        assert item["sensitive"] is True, f"{k} 应该被识别为敏感"
        assert item["configured"] is True
        # 原值不能完整出现在回显里
        assert item["value"] != ""
        assert "secret" not in item["value"].lower()
        assert "p@ssw0rd" not in item["value"]
        assert "feishu.cn/abc123" not in item["value"]
        assert "test-token-fixture" not in item["value"]

    # 非敏感 key：value 应回显原文
    base_url = by_key["QT_DEEPSEEK_BASE_URL"]
    assert base_url["sensitive"] is False
    assert base_url["value"] == "https://api.deepseek.com"
    sandbox = by_key["QT_FEISHU_SANDBOX"]
    assert sandbox["sensitive"] is False
    assert sandbox["value"] == "1"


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
