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


# ---------------------------------------------------------------------- #
# token 持久化（D1）
# ---------------------------------------------------------------------- #
def test_token_persisted_across_simulated_restart(
    tmp_path, monkeypatch
) -> None:
    """模拟"重启"：清掉 env + 把 TOKEN_FILE 指到临时目录，验证两次调用拿到同一 token."""
    import api.auth as auth_module

    fake_file = tmp_path / ".api_token"
    monkeypatch.setattr(auth_module, "TOKEN_FILE", fake_file)
    monkeypatch.delenv("QT_API_TOKEN", raising=False)

    t1 = auth_module.get_or_create_token()
    assert fake_file.exists(), "首次生成应落盘"
    assert len(t1) >= 32

    # 模拟重启：清掉 env，再次取应复用文件
    monkeypatch.delenv("QT_API_TOKEN", raising=False)
    t2 = auth_module.get_or_create_token()
    assert t2 == t1


def test_env_token_takes_precedence_over_file(
    tmp_path, monkeypatch
) -> None:
    """显式 env 优先于持久化文件 — 用户配置应能覆盖默认行为."""
    import api.auth as auth_module

    fake_file = tmp_path / ".api_token"
    fake_file.write_text("a" * 64, encoding="utf-8")
    monkeypatch.setattr(auth_module, "TOKEN_FILE", fake_file)
    monkeypatch.setenv("QT_API_TOKEN", "explicit_user_token")

    assert auth_module.get_or_create_token() == "explicit_user_token"


def test_invalid_token_file_falls_back_to_generation(
    tmp_path, monkeypatch
) -> None:
    """文件内容不合法时应忽略并重新生成，不抛."""
    import api.auth as auth_module

    fake_file = tmp_path / ".api_token"
    fake_file.write_text("not-hex-garbage", encoding="utf-8")
    monkeypatch.setattr(auth_module, "TOKEN_FILE", fake_file)
    monkeypatch.delenv("QT_API_TOKEN", raising=False)

    t = auth_module.get_or_create_token()
    assert t and t != "not-hex-garbage"
    assert fake_file.read_text(encoding="utf-8") == t  # 重写
