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


# ---------------------------------------------------------------------- #
# 半自动审核 (P1-12)
# ---------------------------------------------------------------------- #
def _seed_buy_signal(client: TestClient, auth_headers: dict, code: str = "600519") -> int:
    """触发一次 mock scan，落库一条 BUY 信号，返回 signal id。"""
    fake_signals = [
        {
            "type": "BUY",
            "code": code,
            "name": "test",
            "price": 100.0,
            "date": "2026-04-30",
            "strategy": "SmaCross",
            "reason": "金叉",
        }
    ]
    with (
        patch(
            "scripts.daily_signal_scan._load_watchlist",
            return_value=[{"code": code, "name": "test"}],
        ),
        patch(
            "scripts.daily_signal_scan._scan_all",
            return_value=(fake_signals, {code: 100.0}),
        ),
    ):
        client.post("/api/signals/scan", headers=auth_headers)
    # 取 history 找到刚落库的最新一条
    resp = client.get(
        f"/api/signals/history?type=BUY&code={code}", headers=auth_headers
    )
    items = resp.json()["data"]["items"]
    assert items, "scan 后应有至少一条 BUY 历史"
    return int(items[0]["id"])


def test_pending_lists_buy_signals(
    client: TestClient, auth_headers: dict
) -> None:
    sid = _seed_buy_signal(client, auth_headers, code="600100")
    resp = client.get("/api/signals/pending", headers=auth_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert any(it["id"] == sid for it in items)
    # 默认仅 BUY
    assert all(it["type"] == "BUY" for it in items)


def test_decide_approves_signal(
    client: TestClient, auth_headers: dict
) -> None:
    sid = _seed_buy_signal(client, auth_headers, code="600101")
    resp = client.post(
        f"/api/signals/{sid}/decide",
        headers=auth_headers,
        json={"decision": "approve", "note": "看好趋势"},
    )
    assert resp.status_code == 200
    d = resp.json()["data"]
    assert d["decision"] == "approve"
    assert d["decision_note"] == "看好趋势"
    assert d["decided_at"]
    # 决策后不再出现在 pending
    pending = client.get("/api/signals/pending", headers=auth_headers).json()
    assert all(it["id"] != sid for it in pending["data"]["items"])


def test_decide_rejects_signal(
    client: TestClient, auth_headers: dict
) -> None:
    sid = _seed_buy_signal(client, auth_headers, code="600102")
    resp = client.post(
        f"/api/signals/{sid}/decide",
        headers=auth_headers,
        json={"decision": "reject"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["decision"] == "reject"


def test_decide_invalid_decision(
    client: TestClient, auth_headers: dict
) -> None:
    sid = _seed_buy_signal(client, auth_headers, code="600103")
    resp = client.post(
        f"/api/signals/{sid}/decide",
        headers=auth_headers,
        json={"decision": "maybe"},
    )
    # 项目里 pydantic 校验失败被自定义 handler 转成 400
    assert resp.status_code in (400, 422)


def test_decide_unknown_signal_returns_404(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/signals/9999999/decide",
        headers=auth_headers,
        json={"decision": "approve"},
    )
    assert resp.status_code == 404
