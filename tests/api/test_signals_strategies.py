"""tests/api/test_signals_strategies.py — strategies + signals 端点"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------- #
# /api/strategies
# ---------------------------------------------------------------------- #
def test_list_strategies(client: TestClient, auth_headers: dict) -> None:
    resp = client.get("/api/strategies", headers=auth_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    ids = {s["id"] for s in items}
    assert "sma_cross" in ids
    assert "mean_reversion" in ids


# ---------------------------------------------------------------------- #
# /api/signals/today (initial empty)
# ---------------------------------------------------------------------- #
def test_today_initial(client: TestClient, auth_headers: dict) -> None:
    resp = client.get("/api/signals/today", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "items" in data
    assert "blocked_items" in data


def test_history_returns_list(client: TestClient, auth_headers: dict) -> None:
    """``/api/signals/history`` 现在返回 SQLite 中的真实数据.

    内容随测试环境变化（共用 ``data/signals.db``），因此只断言契约：
    items 是 list、total 是 int。
    """
    resp = client.get("/api/signals/history", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert isinstance(data["items"], list)
    assert isinstance(data["total"], int)


# ---------------------------------------------------------------------- #
# /api/signals/scan (mocked)
# ---------------------------------------------------------------------- #
def test_scan_with_mocked_results(
    client: TestClient, auth_headers: dict
) -> None:
    fake_signals = [
        {
            "type": "BUY",
            "code": "600506",
            "name": "统一股份",
            "price": 22.64,
            "date": "2026-04-30",
            "strategy": "SmaCross 双均线",
            "reason": "金叉",
        }
    ]
    with (
        patch(
            "scripts.daily_signal_scan._load_watchlist",
            return_value=[{"code": "600506", "name": "统一股份"}],
        ),
        patch(
            "scripts.daily_signal_scan._scan_all",
            return_value=(fake_signals, {"600506": 22.64}),
        ),
    ):
        resp = client.post("/api/signals/scan", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["passed"] == 1
    assert data["blocked"] == 0
    assert data["items"][0]["code"] == "600506"


def test_scan_empty_watchlist(
    client: TestClient, auth_headers: dict
) -> None:
    with patch(
        "scripts.daily_signal_scan._load_watchlist", return_value=[]
    ):
        resp = client.post("/api/signals/scan", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["total"] == 0
