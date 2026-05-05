"""Sprint 17 — PUT /api/llm/strategy/{id}/applicable-codes 集成测试."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def _save_minimal_strategy() -> int:
    from llm.strategy.store import get_strategy_store

    s = get_strategy_store().save_new(
        name="t",
        description="test",
        dsl={
            "name": "t",
            "description": "test",
            "version": 1,
            "params": {"stake": 100},
            "entry": {"indicator": "rsi", "period": 14, "op": "<", "value": 30},
            "exit": {"event": "max_holding_reached", "days": 10},
            "position_sizing": {"type": "fixed_stake", "size": 100},
        },
    )
    return s.id


def test_put_applicable_codes_persists(
    client: TestClient, auth_headers: dict
) -> None:
    sid = _save_minimal_strategy()
    resp = client.put(
        f"/api/llm/strategy/{sid}/applicable-codes",
        json={"codes": ["600506", "002245"]},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["dsl"]["applicable_codes"] == ["600506", "002245"]


def test_put_applicable_codes_empty_clears(
    client: TestClient, auth_headers: dict
) -> None:
    sid = _save_minimal_strategy()
    # 先设
    client.put(
        f"/api/llm/strategy/{sid}/applicable-codes",
        json={"codes": ["600506"]},
        headers=auth_headers,
    )
    # 清空
    resp = client.put(
        f"/api/llm/strategy/{sid}/applicable-codes",
        json={"codes": []},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["dsl"].get("applicable_codes") is None


def test_put_applicable_codes_validates(
    client: TestClient, auth_headers: dict
) -> None:
    sid = _save_minimal_strategy()
    resp = client.put(
        f"/api/llm/strategy/{sid}/applicable-codes",
        json={"codes": ["abc"]},
        headers=auth_headers,
    )
    assert resp.status_code == 400


def test_put_applicable_codes_404(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.put(
        "/api/llm/strategy/99999/applicable-codes",
        json={"codes": []},
        headers=auth_headers,
    )
    assert resp.status_code == 404


def test_strategies_list_exposes_applicable_codes(
    client: TestClient, auth_headers: dict
) -> None:
    """GET /api/strategies 应该把 promoted DSL 的 applicable_codes 透传出去."""
    from llm.strategy.store import get_strategy_store

    sid = _save_minimal_strategy()
    store = get_strategy_store()
    # 设 applicable_codes
    s = store.get(sid)
    assert s is not None
    new_dsl = dict(s.dsl)
    new_dsl["applicable_codes"] = ["600506"]
    store.update_dsl(sid, new_dsl)
    store.mark_promoted(sid, True)

    # 注册 DSL class（promote 流程）
    from strategies.dsl import compile_dsl, promote_dsl
    from strategies.dsl.spec import validate_dsl_payload

    parsed = validate_dsl_payload(new_dsl)
    promote_dsl(s.runtime_id(), compile_dsl(parsed))

    resp = client.get("/api/strategies", headers=auth_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    target = next((i for i in items if i["id"] == s.runtime_id()), None)
    assert target is not None, f"未在 /api/strategies 找到 {s.runtime_id()}"
    assert target.get("applicable_codes") == ["600506"]
