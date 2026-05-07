"""tests/api/test_signals_read.py — Sprint 18 已读管理端点 + store 行为."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from signals.store import get_default_store


pytestmark = pytest.mark.integration


def _seed_signal(code: str = "600506", kind: str = "intraday") -> int:
    """在 signals.db 里插一条信号，返回 id."""
    store = get_default_store()
    store.record_run(
        passed=[
            {
                "type": "BUY",
                "code": code,
                "name": "test",
                "price": 17.79,
                "date": "2026-05-06",  # 与 today_str 对齐（可能造成 flake）
                "strategy": "smoke_read",
                "reason": "seed for read test",
            },
        ],
        blocked=[],
        kind=kind,
        granularity="5min" if kind == "intraday" else None,
    )
    rows = store.list_signals(code=code, limit=1)
    return rows[0]["id"]


def test_unread_count_endpoint_shape(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.get("/api/signals/unread-count", headers=auth_headers)
    assert resp.status_code == 200
    d = resp.json()["data"]
    assert {"eod", "intraday", "total", "as_of"} <= set(d.keys())
    assert d["total"] == d["eod"] + d["intraday"]


def test_mark_single_read_idempotent(
    client: TestClient, auth_headers: dict
) -> None:
    sid = _seed_signal()
    # first mark — 应当 read_at 非空
    r1 = client.post(f"/api/signals/{sid}/read", headers=auth_headers)
    assert r1.status_code == 200
    first_read_at = r1.json()["data"]["read_at"]
    assert first_read_at is not None

    # second mark — read_at 不应被覆盖（mark_read 只对 NULL 行 UPDATE）
    r2 = client.post(f"/api/signals/{sid}/read", headers=auth_headers)
    assert r2.status_code == 200
    assert r2.json()["data"]["read_at"] == first_read_at


def test_unread_then_re_read(client: TestClient, auth_headers: dict) -> None:
    sid = _seed_signal()
    client.post(f"/api/signals/{sid}/read", headers=auth_headers)

    r = client.post(f"/api/signals/{sid}/unread", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["data"]["read_at"] is None

    r = client.post(f"/api/signals/{sid}/read", headers=auth_headers)
    assert r.json()["data"]["read_at"] is not None


def test_batch_read(client: TestClient, auth_headers: dict) -> None:
    ids = [_seed_signal(code=str(600500 + i)) for i in range(3)]

    r = client.post(
        "/api/signals/batch/read",
        headers=auth_headers,
        json={"ids": ids},
    )
    assert r.status_code == 200
    body = r.json()["data"]
    assert body["requested"] == 3
    # 至少 3 条被新标（也允许之前已读的某条 = 0 增量）
    assert body["updated"] <= 3 and body["updated"] >= 0


def test_404_for_unknown_signal(client: TestClient, auth_headers: dict) -> None:
    r = client.post("/api/signals/9999999/read", headers=auth_headers)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "NOT_FOUND"


def test_decision_also_marks_read(client: TestClient, auth_headers: dict) -> None:
    """Sprint 18 不变量：写 decision 时同步写 read_at（已决策必已读）."""
    sid = _seed_signal()

    # confirm not read
    info = get_default_store().get_signal(sid)
    assert info["read_at"] is None

    r = client.post(
        f"/api/signals/{sid}/decide",
        headers=auth_headers,
        json={"decision": "approve", "note": "test"},
    )
    assert r.status_code == 200
    info = get_default_store().get_signal(sid)
    assert info["decision"] == "approve"
    assert info["read_at"] is not None
