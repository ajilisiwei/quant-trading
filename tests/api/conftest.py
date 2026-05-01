"""API 测试 fixtures.

每个测试用一个隔离的 PaperBroker（临时 SQLite），通过 ``api.deps.get_broker``
依赖覆盖注入到 FastAPI 应用。
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.auth import ENV_TOKEN
from api.deps import get_broker, reset_caches
from api.main import app
from broker import PaperBroker


TEST_TOKEN = "test-token-fixture"


@pytest.fixture
def auth_headers() -> dict[str, str]:
    """带 Bearer token 的 headers，所有受保护端点都需要."""
    return {"Authorization": f"Bearer {TEST_TOKEN}"}


@pytest.fixture
def broker(tmp_path: Path) -> PaperBroker:
    """临时 PaperBroker（每个测试独立 db）."""
    return PaperBroker(
        db_path=tmp_path / "paper.db",
        initial_cash=1_000_000.0,
        commission=2.5e-4,
    )


@pytest.fixture
def client(
    broker: PaperBroker,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    """带依赖覆盖 + token 已设置 的 TestClient."""
    monkeypatch.setenv(ENV_TOKEN, TEST_TOKEN)
    reset_caches()
    app.dependency_overrides[get_broker] = lambda: broker
    try:
        with TestClient(app) as c:
            yield c
    finally:
        app.dependency_overrides.clear()
        reset_caches()
