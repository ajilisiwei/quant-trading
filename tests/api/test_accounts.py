"""tests/api/test_accounts.py —— 多账户 API 集成测试.

用现成的 ``client`` / ``auth_headers`` fixture（见 ``tests/api/conftest.py``）。
``client`` fixture 已经把 ``broker.accounts._DEFAULT`` monkeypatch 到 tmp_path，
并且 lifespan 启动时会跑 ``seed_default_accounts`` —— 所以测试启动时已有 4 个
默认账户。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration


SEED_NAMES = {"保守组合", "进攻组合", "HS300 基准", "手动账户"}


def test_list_seeded(client: TestClient, auth_headers: dict) -> None:
    """启动后默认 4 账户已写入."""
    resp = client.get("/api/accounts", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 4
    names = {it["name"] for it in data["items"]}
    assert names == SEED_NAMES


def test_list_include_archived(client: TestClient, auth_headers: dict) -> None:
    # 归档第一个账户，默认 list 应少 1 条
    resp = client.get("/api/accounts", headers=auth_headers)
    first_id = resp.json()["data"]["items"][0]["id"]

    arch = client.post(
        f"/api/accounts/{first_id}/archive", headers=auth_headers
    )
    assert arch.status_code == 200
    assert arch.json()["data"]["archived"] is True

    resp = client.get("/api/accounts", headers=auth_headers)
    assert resp.json()["data"]["total"] == 3

    resp = client.get(
        "/api/accounts?include_archived=true", headers=auth_headers
    )
    assert resp.json()["data"]["total"] == 4


def test_create_account(client: TestClient, auth_headers: dict) -> None:
    resp = client.post(
        "/api/accounts",
        json={
            "name": "新账户",
            "initial_cash": 200_000,
            "strategy_id": "rsi",
            "description": "测试创建",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200
    spec = resp.json()["data"]
    assert spec["name"] == "新账户"
    assert spec["initial_cash"] == 200_000
    assert spec["strategy_id"] == "rsi"
    assert spec["archived"] is False
    assert spec["id"] >= 1

    # list 应多 1 条
    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    assert listing["total"] == 5


def test_create_invalid_cash(client: TestClient, auth_headers: dict) -> None:
    resp = client.post(
        "/api/accounts",
        json={"name": "X", "initial_cash": -1},
        headers=auth_headers,
    )
    # Pydantic Field(ge=0) 会先拦截 → 400 BAD_REQUEST
    assert resp.status_code == 400


def test_get_detail(client: TestClient, auth_headers: dict) -> None:
    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    resp = client.get(
        f"/api/accounts/{target['id']}", headers=auth_headers
    )
    assert resp.status_code == 200
    payload = resp.json()["data"]
    assert payload["spec"]["id"] == target["id"]
    assert payload["spec"]["name"] == target["name"]
    snapshot = payload["snapshot"]
    assert snapshot["cash"] == pytest.approx(target["initial_cash"])
    assert snapshot["portfolio_value"] == pytest.approx(target["initial_cash"])
    assert snapshot["positions_count"] == 0
    assert payload["positions"] == []
    metrics = payload["metrics"]
    assert "total_return_pct" in metrics
    assert "max_drawdown_pct" in metrics


def test_get_detail_with_positions(
    client: TestClient, auth_headers: dict
) -> None:
    """下单后详情应反映 cash 减少 + positions 出现 1 条."""
    from broker.accounts import get_default_manager

    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    mgr = get_default_manager()
    broker = mgr.get_broker(target["id"])
    broker.submit_order(
        "000001",
        "平安银行",
        "BUY",
        10.0,
        100,
        enforce_ashare_rules=False,
    )

    resp = client.get(
        f"/api/accounts/{target['id']}", headers=auth_headers
    )
    assert resp.status_code == 200
    payload = resp.json()["data"]
    assert payload["snapshot"]["cash"] < target["initial_cash"]
    assert payload["snapshot"]["positions_count"] == 1
    assert len(payload["positions"]) == 1
    pos = payload["positions"][0]
    assert pos["code"] == "000001"
    assert pos["qty"] == 100


def test_patch_meta(client: TestClient, auth_headers: dict) -> None:
    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    resp = client.patch(
        f"/api/accounts/{target['id']}",
        json={"name": "改名", "description": "新描述"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    spec = resp.json()["data"]
    assert spec["name"] == "改名"
    assert spec["description"] == "新描述"
    # strategy_id 未传应保留
    assert spec["strategy_id"] == target["strategy_id"]


def test_reset_account(client: TestClient, auth_headers: dict) -> None:
    """reset 后现金回到初始值 + 持仓清空."""
    from broker.accounts import get_default_manager

    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    mgr = get_default_manager()
    broker = mgr.get_broker(target["id"])
    broker.submit_order(
        "000001", "平安", "BUY", 10.0, 100, enforce_ashare_rules=False
    )
    assert broker.get_cash() < target["initial_cash"]

    resp = client.post(
        f"/api/accounts/{target['id']}/reset", headers=auth_headers
    )
    assert resp.status_code == 200

    detail = client.get(
        f"/api/accounts/{target['id']}", headers=auth_headers
    ).json()["data"]
    assert detail["snapshot"]["cash"] == pytest.approx(target["initial_cash"])
    assert detail["snapshot"]["positions_count"] == 0


def test_archive_account(client: TestClient, auth_headers: dict) -> None:
    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][1]
    resp = client.post(
        f"/api/accounts/{target['id']}/archive", headers=auth_headers
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["archived"] is True


def test_delete_account(client: TestClient, auth_headers: dict) -> None:
    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][-1]
    resp = client.delete(
        f"/api/accounts/{target['id']}", headers=auth_headers
    )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    # 再 GET → 404
    resp2 = client.get(
        f"/api/accounts/{target['id']}", headers=auth_headers
    )
    assert resp2.status_code == 404
    assert resp2.json()["error"]["code"] == "NOT_FOUND"


def test_get_404(client: TestClient, auth_headers: dict) -> None:
    resp = client.get("/api/accounts/99999", headers=auth_headers)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_patch_404(client: TestClient, auth_headers: dict) -> None:
    resp = client.patch(
        "/api/accounts/99999",
        json={"name": "x"},
        headers=auth_headers,
    )
    assert resp.status_code == 404


def test_reset_404(client: TestClient, auth_headers: dict) -> None:
    resp = client.post(
        "/api/accounts/99999/reset", headers=auth_headers
    )
    assert resp.status_code == 404


def test_archive_404(client: TestClient, auth_headers: dict) -> None:
    resp = client.post(
        "/api/accounts/99999/archive", headers=auth_headers
    )
    assert resp.status_code == 404


def test_delete_404(client: TestClient, auth_headers: dict) -> None:
    resp = client.delete(
        "/api/accounts/99999", headers=auth_headers
    )
    assert resp.status_code == 404


def test_unauthorized_requires_token(client: TestClient) -> None:
    resp = client.get("/api/accounts")
    assert resp.status_code == 401


# ---------------------------------------------------------------------- #
# /api/accounts/{id}/snapshots
# ---------------------------------------------------------------------- #
def test_snapshots_empty(client: TestClient, auth_headers: dict) -> None:
    """新建账户尚无 snapshot → items 为空."""
    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    resp = client.get(
        f"/api/accounts/{target['id']}/snapshots",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data == {"items": [], "total": 0}


def test_snapshots_multiple_ascending(
    client: TestClient, auth_headers: dict
) -> None:
    """take_snapshot 多次后，items 按 date 升序返回."""
    from broker.accounts import get_default_manager

    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    mgr = get_default_manager()
    broker = mgr.get_broker(target["id"])
    for d in ("2024-01-03", "2024-01-04", "2024-01-05"):
        broker.take_snapshot({}, date=d)

    resp = client.get(
        f"/api/accounts/{target['id']}/snapshots",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    dates = [it["date"] for it in data["items"]]
    assert dates == ["2024-01-03", "2024-01-04", "2024-01-05"]
    assert data["total"] == 3
    first = data["items"][0]
    assert "portfolio_value" in first
    assert "cash" in first
    assert "positions_value" in first
    assert first["portfolio_value"] == pytest.approx(target["initial_cash"])


def test_snapshots_since_filter(
    client: TestClient, auth_headers: dict
) -> None:
    """since 参数过滤 date >= since."""
    from broker.accounts import get_default_manager

    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    broker = get_default_manager().get_broker(target["id"])
    for d in ("2024-01-03", "2024-01-04", "2024-01-05"):
        broker.take_snapshot({}, date=d)

    resp = client.get(
        f"/api/accounts/{target['id']}/snapshots?since=2024-01-04",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert [it["date"] for it in data["items"]] == [
        "2024-01-04",
        "2024-01-05",
    ]
    assert data["total"] == 2


def test_snapshots_404(client: TestClient, auth_headers: dict) -> None:
    resp = client.get(
        "/api/accounts/99999/snapshots", headers=auth_headers
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


# ---------------------------------------------------------------------- #
# /api/accounts/{id}/positions
# ---------------------------------------------------------------------- #
def test_positions_empty(client: TestClient, auth_headers: dict) -> None:
    """新建账户无持仓 → items 空 + total=0."""
    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    resp = client.get(
        f"/api/accounts/{target['id']}/positions",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["items"] == []
    assert data["total"] == 0
    assert data["limit"] == 100
    assert data["offset"] == 0


def test_positions_after_buy(client: TestClient, auth_headers: dict) -> None:
    """下单后 /positions 应返回 1 条持仓."""
    from broker.accounts import get_default_manager

    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    broker = get_default_manager().get_broker(target["id"])
    broker.submit_order(
        "000001", "平安银行", "BUY", 10.0, 100,
        enforce_ashare_rules=False,
    )

    resp = client.get(
        f"/api/accounts/{target['id']}/positions",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 1
    assert len(data["items"]) == 1
    pos = data["items"][0]
    assert pos["code"] == "000001"
    assert pos["qty"] == 100
    assert "available_qty" in pos
    assert "cost" in pos


def test_positions_404(client: TestClient, auth_headers: dict) -> None:
    resp = client.get(
        "/api/accounts/99999/positions", headers=auth_headers
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


# ---------------------------------------------------------------------- #
# /api/accounts/{id}/trades
# ---------------------------------------------------------------------- #
def test_trades_empty(client: TestClient, auth_headers: dict) -> None:
    """新账户无交易 → items 空."""
    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    resp = client.get(
        f"/api/accounts/{target['id']}/trades",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["items"] == []
    assert data["total"] == 0


def test_trades_after_buy(client: TestClient, auth_headers: dict) -> None:
    """下单后 /trades 应反映成交流水（id 倒序）."""
    from broker.accounts import get_default_manager

    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    broker = get_default_manager().get_broker(target["id"])
    broker.submit_order(
        "000001", "平安银行", "BUY", 10.0, 100,
        enforce_ashare_rules=False,
    )
    broker.submit_order(
        "000002", "万科A", "BUY", 8.0, 200,
        enforce_ashare_rules=False,
    )

    resp = client.get(
        f"/api/accounts/{target['id']}/trades?limit=200",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 2
    assert len(data["items"]) == 2
    # id 倒序（最新在前）
    codes = [it["code"] for it in data["items"]]
    assert codes == ["000002", "000001"]
    first = data["items"][0]
    assert first["side"] == "BUY"
    assert first["qty"] == 200
    assert "submitted_at" in first
    assert "commission" in first


def test_trades_since_filter(
    client: TestClient, auth_headers: dict
) -> None:
    """since 比所有交易日期都大 → items 应为空."""
    from broker.accounts import get_default_manager

    listing = client.get("/api/accounts", headers=auth_headers).json()["data"]
    target = listing["items"][0]
    broker = get_default_manager().get_broker(target["id"])
    broker.submit_order(
        "000001", "平安银行", "BUY", 10.0, 100,
        enforce_ashare_rules=False,
    )

    resp = client.get(
        f"/api/accounts/{target['id']}/trades?since=2099-01-01",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["items"] == []
    # total 仍为全表 count（不受 since 影响）
    assert data["total"] == 1


def test_trades_404(client: TestClient, auth_headers: dict) -> None:
    resp = client.get(
        "/api/accounts/99999/trades", headers=auth_headers
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


# ---------------------------------------------------------------------- #
# Bug H1 回归：_latest_prices 必须并发拉 realtime
# ---------------------------------------------------------------------- #
def test_latest_prices_runs_concurrent(monkeypatch) -> None:
    """串行 vs 并发：8 只持仓，每只 sleep 0.5s。

    串行 ≈ 4s；并发（max_workers=5）≤ ~1.5s。给宽松上限 2.5s 防 CI 抖动。
    """
    import time

    from api.routers import accounts as accounts_router

    codes = [f"00000{i}" for i in range(1, 9)]  # 8 只虚拟代码（≥workers=5）
    per_call_sleep = 0.5

    def slow_fetch(code: str) -> float:
        time.sleep(per_call_sleep)
        return 10.0 + int(code[-1])

    monkeypatch.setattr(
        "data.fetcher.fetch_realtime_close", slow_fetch
    )

    started = time.perf_counter()
    prices, sources = accounts_router._latest_prices(codes)
    elapsed = time.perf_counter() - started

    # 1) 返回签名保留：(prices, sources) 都是 dict
    assert isinstance(prices, dict)
    assert isinstance(sources, dict)
    # 2) 8 只全部命中 realtime
    assert len(prices) == len(codes)
    assert all(sources[c] == "realtime" for c in codes)
    # 3) 真正并发：5 worker 拉 8 只 ≈ 2 批 ≈ 1.0s。设宽松 2.5s 上限
    serial_min = per_call_sleep * len(codes)  # 4.0s
    assert elapsed < serial_min * 0.7, (
        f"_latest_prices 仍在串行：耗时 {elapsed:.2f}s，串行下限 {serial_min:.2f}s"
    )
