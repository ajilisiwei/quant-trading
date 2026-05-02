"""tests/api/test_eod.py — /api/eod 集成测试."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration


@pytest.fixture
def stub_pipeline(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """打桩 :func:`scripts.eod_pipeline.main` —— 不真实跑流水."""
    state: dict[str, Any] = {"calls": [], "raise": False}

    from scripts import eod_pipeline as ep
    from api.routers import eod as eod_router

    def _fake_main(
        target_date: date | None = None,
        account_ids: list[int] | None = None,
        push: bool = True,
        config_path: Path | None = None,
        logs_dir: Path | None = None,
    ) -> ep.EODResult:
        state["calls"].append(
            {
                "target_date": target_date,
                "account_ids": account_ids,
                "push": push,
            }
        )
        if state["raise"]:
            raise RuntimeError("故意失败")
        td = target_date or date(2026, 5, 4)
        return ep.EODResult(
            target_date=td,
            accounts_processed=[1, 2],
            signals_total=4,
            signals_passed=3,
            signals_blocked=1,
            signals_halted=0,
            pending_enqueued=3,
            push_success=push,
            elapsed_seconds=0.123,
            accounts_breakdown={
                1: {"strategy_id": "sma_cross", "signals_passed": 2},
                2: {"strategy_id": "macd", "signals_passed": 1},
            },
            log_path=Path("/tmp/2026-05-04.json"),
        )

    monkeypatch.setattr(eod_router.eod_pipeline, "main", _fake_main)
    return state


@pytest.fixture
def isolated_logs_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    logs_dir = tmp_path / "eod_logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    from scripts import eod_pipeline as ep

    monkeypatch.setattr(ep, "DEFAULT_LOGS_DIR", logs_dir)
    return logs_dir


def test_post_run_eod(
    client: TestClient,
    auth_headers: dict[str, str],
    stub_pipeline: dict[str, Any],
    isolated_logs_dir: Path,
) -> None:
    resp = client.post(
        "/api/eod/run",
        json={"target_date": "2026-05-04", "push": False},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    data = body["data"]
    assert data["target_date"] == "2026-05-04"
    assert data["pending_enqueued"] == 3
    assert data["push_success"] is False
    # stub 收到的参数
    assert len(stub_pipeline["calls"]) == 1
    call = stub_pipeline["calls"][0]
    assert call["target_date"] == date(2026, 5, 4)
    assert call["push"] is False


def test_post_run_eod_invalid_date(
    client: TestClient,
    auth_headers: dict[str, str],
    stub_pipeline: dict[str, Any],
    isolated_logs_dir: Path,
) -> None:
    resp = client.post(
        "/api/eod/run",
        json={"target_date": "not-a-date"},
        headers=auth_headers,
    )
    assert resp.status_code == 400


def test_post_run_eod_pipeline_failure(
    client: TestClient,
    auth_headers: dict[str, str],
    stub_pipeline: dict[str, Any],
    isolated_logs_dir: Path,
) -> None:
    stub_pipeline["raise"] = True
    resp = client.post(
        "/api/eod/run",
        json={},
        headers=auth_headers,
    )
    assert resp.status_code == 500


def test_get_last_eod(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_logs_dir: Path,
) -> None:
    # 写两份日志，验证返回最新一条
    (isolated_logs_dir / "2026-05-03.json").write_text(
        json.dumps({"target_date": "2026-05-03", "pending_enqueued": 1}),
        encoding="utf-8",
    )
    (isolated_logs_dir / "2026-05-04.json").write_text(
        json.dumps({"target_date": "2026-05-04", "pending_enqueued": 2}),
        encoding="utf-8",
    )
    resp = client.get("/api/eod/last", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["target_date"] == "2026-05-04"
    assert data["pending_enqueued"] == 2


def test_get_last_eod_no_logs(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_logs_dir: Path,
) -> None:
    resp = client.get("/api/eod/last", headers=auth_headers)
    assert resp.status_code == 404


def test_get_eod_logs_list(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_logs_dir: Path,
) -> None:
    for d in ("2026-05-01", "2026-05-02", "2026-05-04"):
        (isolated_logs_dir / f"{d}.json").write_text(
            json.dumps({"target_date": d}), encoding="utf-8"
        )
    resp = client.get("/api/eod/logs?limit=10", headers=auth_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert [it["target_date"] for it in items] == [
        "2026-05-04",
        "2026-05-02",
        "2026-05-01",
    ]


def test_get_eod_logs_since(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_logs_dir: Path,
) -> None:
    for d in ("2026-05-01", "2026-05-02", "2026-05-04"):
        (isolated_logs_dir / f"{d}.json").write_text(
            json.dumps({"target_date": d}), encoding="utf-8"
        )
    resp = client.get(
        "/api/eod/logs?since=2026-05-02", headers=auth_headers
    )
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert [it["target_date"] for it in items] == ["2026-05-04", "2026-05-02"]


# ---------------------------------------------------------------------- #
# /api/eod/match — 开盘撮合
# ---------------------------------------------------------------------- #
@pytest.fixture
def stub_match(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """打桩 :func:`scripts.eod_match.main` —— 不真实跑撮合."""
    state: dict[str, Any] = {"calls": [], "raise": False}

    from scripts import eod_match as em
    from api.routers import eod as eod_router

    def _fake_main(
        target_date: date | None = None,
        push: bool = True,
        fee_model: Any = None,
        liquidity_pct: float = 0.01,
        logs_dir: Path | None = None,
    ) -> em.MatchResult:
        state["calls"].append(
            {
                "target_date": target_date,
                "push": push,
                "liquidity_pct": liquidity_pct,
            }
        )
        if state["raise"]:
            raise RuntimeError("故意失败")
        td = target_date or date(2026, 5, 5)
        return em.MatchResult(
            target_date=td,
            pending_processed=4,
            filled=2,
            partial=1,
            cancelled_breakdown={"cancelled_halted": 1},
            accounts_snapshotted=[1, 2],
            push_success=push,
            elapsed_seconds=0.456,
            log_path=Path(f"/tmp/{td.isoformat()}.json"),
            outcomes=[],
        )

    monkeypatch.setattr(eod_router.eod_match, "main", _fake_main)
    return state


@pytest.fixture
def isolated_match_logs_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    logs_dir = tmp_path / "match_logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    from scripts import eod_match as em

    monkeypatch.setattr(em, "DEFAULT_LOGS_DIR", logs_dir)
    return logs_dir


def test_post_run_match(
    client: TestClient,
    auth_headers: dict[str, str],
    stub_match: dict[str, Any],
    isolated_match_logs_dir: Path,
) -> None:
    resp = client.post(
        "/api/eod/match",
        json={
            "target_date": "2026-05-05",
            "push": False,
            "liquidity_pct": 0.02,
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    data = body["data"]
    assert data["target_date"] == "2026-05-05"
    assert data["filled"] == 2
    assert data["partial"] == 1
    assert data["push_success"] is False
    # stub 收到的参数
    assert len(stub_match["calls"]) == 1
    call = stub_match["calls"][0]
    assert call["target_date"] == date(2026, 5, 5)
    assert call["push"] is False
    assert call["liquidity_pct"] == 0.02


def test_post_run_match_invalid_date(
    client: TestClient,
    auth_headers: dict[str, str],
    stub_match: dict[str, Any],
    isolated_match_logs_dir: Path,
) -> None:
    resp = client.post(
        "/api/eod/match",
        json={"target_date": "not-a-date"},
        headers=auth_headers,
    )
    assert resp.status_code == 400


def test_post_run_match_failure(
    client: TestClient,
    auth_headers: dict[str, str],
    stub_match: dict[str, Any],
    isolated_match_logs_dir: Path,
) -> None:
    stub_match["raise"] = True
    resp = client.post(
        "/api/eod/match",
        json={},
        headers=auth_headers,
    )
    assert resp.status_code == 500


def test_get_last_match(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_match_logs_dir: Path,
) -> None:
    (isolated_match_logs_dir / "2026-05-04.json").write_text(
        json.dumps({"target_date": "2026-05-04", "filled": 1}),
        encoding="utf-8",
    )
    (isolated_match_logs_dir / "2026-05-05.json").write_text(
        json.dumps({"target_date": "2026-05-05", "filled": 3}),
        encoding="utf-8",
    )
    resp = client.get("/api/eod/match/last", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["target_date"] == "2026-05-05"
    assert data["filled"] == 3


def test_get_last_match_no_logs(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_match_logs_dir: Path,
) -> None:
    resp = client.get("/api/eod/match/last", headers=auth_headers)
    assert resp.status_code == 404
