"""tests/api/test_signal_subscriptions.py — /api/signals/subscriptions 端点."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def test_list_empty(client: TestClient, auth_headers: dict) -> None:
    resp = client.get("/api/signals/subscriptions", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["items"] == []
    assert body["total"] == 0
    assert body["mode"] == "fallback"


def test_upsert_then_list(client: TestClient, auth_headers: dict) -> None:
    resp = client.post(
        "/api/signals/subscriptions",
        headers=auth_headers,
        json={
            "code": "600506",
            "strategy_id": "sma_cross",
            "kind": "eod",
        },
    )
    assert resp.status_code == 200
    sub = resp.json()["data"]
    assert sub["code"] == "600506"
    assert sub["enabled"] is True

    listed = client.get(
        "/api/signals/subscriptions", headers=auth_headers
    ).json()["data"]
    assert listed["total"] == 1
    assert listed["mode"] == "subscription"


def test_upsert_invalid_kind(client: TestClient, auth_headers: dict) -> None:
    resp = client.post(
        "/api/signals/subscriptions",
        headers=auth_headers,
        json={"code": "600506", "strategy_id": "x", "kind": "weekly"},
    )
    assert resp.status_code == 400


def test_update_and_delete(client: TestClient, auth_headers: dict) -> None:
    create = client.post(
        "/api/signals/subscriptions",
        headers=auth_headers,
        json={"code": "600506", "strategy_id": "macd", "kind": "eod"},
    ).json()["data"]
    sub_id = create["id"]

    upd = client.put(
        f"/api/signals/subscriptions/{sub_id}",
        headers=auth_headers,
        json={"enabled": False, "note": "暂停"},
    ).json()["data"]
    assert upd["enabled"] is False
    assert upd["note"] == "暂停"

    delete = client.delete(
        f"/api/signals/subscriptions/{sub_id}", headers=auth_headers
    )
    assert delete.status_code == 200

    miss = client.delete(
        f"/api/signals/subscriptions/{sub_id}", headers=auth_headers
    )
    assert miss.status_code == 404


def test_matrix_view(client: TestClient, auth_headers: dict) -> None:
    client.post(
        "/api/signals/subscriptions",
        headers=auth_headers,
        json={"code": "600506", "strategy_id": "sma_cross", "kind": "eod"},
    )
    client.post(
        "/api/signals/subscriptions",
        headers=auth_headers,
        json={"code": "600506", "strategy_id": "dsl_42", "kind": "intraday"},
    )

    resp = client.get(
        "/api/signals/subscriptions/matrix", headers=auth_headers
    )
    body = resp.json()["data"]
    assert body["total"] == 2
    assert body["cells"]["600506"]["sma_cross"]["kinds"]["eod"]["enabled"] is True


def test_bulk_apply(client: TestClient, auth_headers: dict) -> None:
    resp = client.post(
        "/api/signals/subscriptions/bulk",
        headers=auth_headers,
        json={
            "operations": [
                {
                    "op": "upsert",
                    "code": "600506",
                    "strategy_id": "sma_cross",
                    "kind": "eod",
                },
                {
                    "op": "upsert",
                    "code": "002245",
                    "strategy_id": "macd",
                    "kind": "eod",
                },
            ]
        },
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["upserted"] == 2

    listed = client.get(
        "/api/signals/subscriptions", headers=auth_headers
    ).json()["data"]
    assert listed["total"] == 2


def test_import_defaults(client: TestClient, auth_headers: dict) -> None:
    resp = client.post(
        "/api/signals/subscriptions/import-defaults",
        headers=auth_headers,
        json={
            "codes": ["600506", "002245"],
            "strategy_ids": ["sma_cross", "macd"],
            "kind": "eod",
            "skip_existing": True,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["added"] == 4

    # 再调一次 → 全部 skip
    again = client.post(
        "/api/signals/subscriptions/import-defaults",
        headers=auth_headers,
        json={
            "codes": ["600506", "002245"],
            "strategy_ids": ["sma_cross", "macd"],
            "kind": "eod",
            "skip_existing": True,
        },
    )
    assert again.json()["data"]["added"] == 0
