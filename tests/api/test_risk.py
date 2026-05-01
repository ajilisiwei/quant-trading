"""tests/api/test_risk.py"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration


@pytest.fixture
def isolated_yaml(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """每个测试用一个隔离的 config.yaml，避免污染真实文件."""
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        yaml.safe_dump(
            {
                "risk": {
                    "max_position_pct": 0.30,
                    "daily_loss_limit_pct": -3.0,
                    "blacklist": [],
                },
                "portfolio": {"watchlist": []},
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    from api.routers import risk as risk_router
    from risk import config_loader

    monkeypatch.setattr(risk_router, "CONFIG_YAML", cfg)
    monkeypatch.setattr(config_loader, "DEFAULT_CONFIG_PATH", cfg)
    return cfg


def test_get_rules(
    client: TestClient, auth_headers: dict, isolated_yaml: Path
) -> None:
    resp = client.get("/api/risk/rules", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["max_position_pct"] == 0.30
    assert data["daily_loss_limit_pct"] == -3.0
    assert data["blacklist"] == []


def test_patch_rules(
    client: TestClient, auth_headers: dict, isolated_yaml: Path
) -> None:
    resp = client.patch(
        "/api/risk/rules",
        json={"max_position_pct": 0.25, "daily_loss_limit_pct": -2.0},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["max_position_pct"] == 0.25
    assert data["daily_loss_limit_pct"] == -2.0


def test_blacklist_add_and_remove(
    client: TestClient, auth_headers: dict, isolated_yaml: Path
) -> None:
    # 添加
    resp = client.post(
        "/api/risk/blacklist",
        json={"code": "688999", "reason": "ST 风险"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert any(it["code"] == "688999" for it in items)

    # 重复添加 → 409
    resp = client.post(
        "/api/risk/blacklist",
        json={"code": "688999", "reason": ""},
        headers=auth_headers,
    )
    assert resp.status_code == 409

    # 删除
    resp = client.delete(
        "/api/risk/blacklist/688999", headers=auth_headers
    )
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert all(it["code"] != "688999" for it in items)

    # 删除不存在 → 404
    resp = client.delete(
        "/api/risk/blacklist/999999", headers=auth_headers
    )
    assert resp.status_code == 404


def test_get_blocked_returns_empty(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.get("/api/risk/blocked", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["items"] == []
