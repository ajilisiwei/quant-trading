"""tests/api/test_market.py"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration


@pytest.fixture
def seeded_watchlist():
    """通过 API 种子一条数据，验证 GET 链路；DB 由 client fixture 隔离到 tmp_path."""
    # 在测试本身里 add，省得 fixture 间依赖太复杂
    return [{"code": "000001", "name": "平安银行", "market": "ASHARE"}]


def test_get_watchlist(
    client: TestClient, auth_headers: dict
) -> None:
    # 先添加一条
    resp = client.post(
        "/api/market/watchlist",
        json={"code": "000001", "name": "平安银行", "market": "ASHARE"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    # 再 GET
    resp = client.get("/api/market/watchlist", headers=auth_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert any(it["code"] == "000001" for it in items)


def test_add_and_remove_watchlist(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/market/watchlist",
        json={"code": "600519", "name": "贵州茅台", "market": "ASHARE"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    codes = [it["code"] for it in resp.json()["data"]["items"]]
    assert "600519" in codes

    # 重复 → 409
    resp = client.post(
        "/api/market/watchlist",
        json={"code": "600519", "name": "X"},
        headers=auth_headers,
    )
    assert resp.status_code == 409

    # 删除
    resp = client.delete(
        "/api/market/watchlist/600519", headers=auth_headers
    )
    assert resp.status_code == 200
    codes = [it["code"] for it in resp.json()["data"]["items"]]
    assert "600519" not in codes

    # 删不存在 → 404
    resp = client.delete(
        "/api/market/watchlist/999999", headers=auth_headers
    )
    assert resp.status_code == 404


def test_cached_stocks_list(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.get(
        "/api/market/stocks/cached", headers=auth_headers
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "items" in data


def test_stock_daily_not_found(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.get(
        "/api/market/stocks/999999/daily", headers=auth_headers
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
