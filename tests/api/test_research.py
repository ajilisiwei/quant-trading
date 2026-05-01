"""``/api/research`` 端点集成测试。

通过 mock ``research.scanner._load_df`` + watchlist 完全离线运行 — 不依赖
本地 parquet 缓存或网络。
"""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from research import scanner as scanner_mod


pytestmark = pytest.mark.integration


def _make_df(n: int = 80, trend: float = 0.15) -> pd.DataFrame:
    # 起始价高一些，确保即便下行 80 天也不破零
    closes = np.array([30.0 + trend * i for i in range(n)])
    return pd.DataFrame(
        {
            "high": closes * 1.01,
            "low": closes * 0.99,
            "close": closes,
            "volume": np.full(n, 1_000_000.0),
        },
        index=pd.date_range("2026-01-02", periods=n, freq="B"),
    )


def test_get_playbooks(client: TestClient, auth_headers: dict) -> None:
    resp = client.get("/api/research/playbooks", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 11
    ids = {it["id"] for it in data["items"]}
    assert "bull_trend" in ids
    assert "shrink_pullback" in ids
    # 每条剧本必备字段
    sample = next(it for it in data["items"] if it["id"] == "bull_trend")
    for k in (
        "name",
        "regime",
        "summary",
        "entry_signals",
        "exit_signals",
        "position_sizing",
        "risks",
    ):
        assert k in sample, f"playbook missing {k}"


def test_get_weights(client: TestClient, auth_headers: dict) -> None:
    resp = client.get("/api/research/weights", headers=auth_headers)
    assert resp.status_code == 200
    weights = resp.json()["data"]["weights"]
    assert abs(sum(weights.values()) - 100.0) < 1e-6


def test_score_single_stock(client: TestClient, auth_headers: dict) -> None:
    with patch.object(scanner_mod, "_load_df", return_value=_make_df()):
        resp = client.get(
            "/api/research/score/600519?name=test", headers=auth_headers
        )
    assert resp.status_code == 200
    d = resp.json()["data"]
    assert d["code"] == "600519"
    assert "score" in d
    assert "signal" in d
    assert "indicators" in d
    assert "ma" in d["indicators"]


def test_score_propagates_loader_error(
    client: TestClient, auth_headers: dict
) -> None:
    with patch.object(
        scanner_mod, "_load_df", side_effect=RuntimeError("no data")
    ):
        resp = client.get("/api/research/score/000000", headers=auth_headers)
    # 自定义错误处理把 BAD_REQUEST 转成 400
    assert resp.status_code == 400


def test_scan_uses_watchlist_when_codes_empty(
    client: TestClient, auth_headers: dict
) -> None:
    fake_watchlist = [
        {"code": "A", "name": "Up"},
        {"code": "B", "name": "Down"},
    ]
    from api.routers import research as research_router

    def loader(code: str, _days: int) -> pd.DataFrame:
        return _make_df(trend=0.15 if code == "A" else -0.15)

    with (
        patch.object(
            research_router,
            "_read_watchlist",
            return_value=fake_watchlist,
        ),
        patch.object(scanner_mod, "_load_df", side_effect=loader),
    ):
        resp = client.post(
            "/api/research/scan", headers=auth_headers, json={}
        )
    assert resp.status_code == 200
    d = resp.json()["data"]
    assert d["total"] == 2
    assert d["ok"] == 2
    # 排序按分数降序，A 上行应排前
    assert d["items"][0]["code"] == "A"
    # 每行带因子摘要
    assert "score" in d["items"][0]
    assert "signal" in d["items"][0]


def test_scan_explicit_codes(client: TestClient, auth_headers: dict) -> None:
    from api.routers import research as research_router

    with (
        patch.object(scanner_mod, "_load_df", return_value=_make_df()),
        patch.object(research_router, "_read_watchlist") as mock_wl,
    ):
        resp = client.post(
            "/api/research/scan",
            headers=auth_headers,
            json={"codes": ["600100", "600200"], "lookback_days": 90},
        )
    assert resp.status_code == 200
    d = resp.json()["data"]
    assert d["total"] == 2
    assert d["lookback_days"] == 90
    # 显式 codes 时不应读 watchlist
    mock_wl.assert_not_called()


def test_scan_min_score_filter(
    client: TestClient, auth_headers: dict
) -> None:
    from api.routers import research as research_router

    fake_watchlist = [{"code": "A", "name": ""}, {"code": "B", "name": ""}]

    def loader(code: str, _days: int) -> pd.DataFrame:
        return _make_df(trend=0.15 if code == "A" else -0.15)

    with (
        patch.object(
            research_router,
            "_read_watchlist",
            return_value=fake_watchlist,
        ),
        patch.object(scanner_mod, "_load_df", side_effect=loader),
    ):
        resp = client.post(
            "/api/research/scan",
            headers=auth_headers,
            json={"min_score": 60.0},
        )
    d = resp.json()["data"]
    # 仅 A 通过过滤
    assert d["ok"] >= 1
    for it in d["items"]:
        if it.get("ok"):
            assert it["score"] >= 60.0


def test_scan_loader_error_does_not_500(
    client: TestClient, auth_headers: dict
) -> None:
    from api.routers import research as research_router

    fake_watchlist = [{"code": "A", "name": ""}, {"code": "B", "name": ""}]

    def loader(code: str, _days: int):
        if code == "A":
            return _make_df()
        raise RuntimeError("network down")

    with (
        patch.object(
            research_router,
            "_read_watchlist",
            return_value=fake_watchlist,
        ),
        patch.object(scanner_mod, "_load_df", side_effect=loader),
    ):
        resp = client.post(
            "/api/research/scan", headers=auth_headers, json={}
        )
    assert resp.status_code == 200
    d = resp.json()["data"]
    assert d["ok"] == 1
    assert d["failed"] == 1
    bad = next(it for it in d["items"] if it["code"] == "B")
    assert "network" in (bad.get("error") or "")


def test_scan_empty_watchlist(client: TestClient, auth_headers: dict) -> None:
    from api.routers import research as research_router

    with patch.object(
        research_router, "_read_watchlist", return_value=[]
    ):
        resp = client.post(
            "/api/research/scan", headers=auth_headers, json={}
        )
    assert resp.status_code == 200
    d = resp.json()["data"]
    assert d["total"] == 0
    assert "watchlist 为空" in d.get("note", "")
