"""``/api/replay`` 端到端测试.

策略：mock 掉真实 ReplaySession.run，让 API 异步任务立刻返回一个伪报告。
"""

from __future__ import annotations

import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from broker.accounts import AccountSpec
from replay.runner import (
    AccountSnapshot,
    PerformanceMetrics,
    ReplayConfig,
    ReplayDayResult,
    ReplayReport,
)


def _fake_report(cfg: ReplayConfig) -> ReplayReport:
    spec = AccountSpec(
        id=1,
        name="t",
        initial_cash=1_000_000.0,
        commission=2.5e-4,
        strategy_id="sma_cross",
        description="",
        archived=False,
        created_at="2024-01-01T00:00:00",
        updated_at="2024-01-01T00:00:00",
    )
    return ReplayReport(
        config=cfg,
        days=(
            ReplayDayResult(
                date=date(2024, 1, 8),
                pipeline_signals=1,
                matched=1,
                cancelled=0,
                partial=0,
                account_snapshots={
                    1: AccountSnapshot(
                        account_id=1,
                        name="t",
                        portfolio_value=1_010_000.0,
                        cash=1_010_000.0,
                        positions_value=0.0,
                    )
                },
            ),
        ),
        accounts_final={1: spec},
        metrics={
            1: PerformanceMetrics(
                total_return_pct=1.0,
                annual_return_pct=10.0,
                max_drawdown_pct=0.0,
                sharpe_ratio=0.5,
            )
        },
        elapsed_seconds=0.01,
        artifacts_path=None,
    )


@pytest.fixture
def patched_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """让 ReplaySession.run 直接返回伪报告，不真跑."""
    from api.routers import replay as replay_router

    class FakeSession:
        def __init__(self, config, progress_callback=None, task_id=None):
            self._config = config
            self._cb = progress_callback

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def run(self):
            if self._cb is not None:
                from replay.runner import ReplayProgress

                self._cb(
                    ReplayProgress(
                        current_date=date(2024, 1, 8),
                        total_days=1,
                        days_processed=1,
                        elapsed_seconds=0.01,
                        last_event="day completed",
                    )
                )
            return _fake_report(self._config)

    monkeypatch.setattr(replay_router, "ReplaySession", FakeSession)


# ---------------------------------------------------------------------- #
# tests
# ---------------------------------------------------------------------- #
def _start_body() -> dict:
    return {
        "start_date": "2024-01-08",
        "end_date": "2024-01-08",
        "accounts": [
            {
                "name": "SMA test",
                "initial_cash": 1_000_000,
                "strategy_id": "sma_cross",
            }
        ],
        "push_to_feishu": False,
        "use_temporary_dir": True,
    }


def _wait_done(client: TestClient, headers, task_id: str, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/replay/{task_id}", headers=headers)
        body = resp.json()
        status = body.get("data", {}).get("status")
        if status in ("succeeded", "failed", "cancelled"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"task {task_id} 未在 {timeout}s 内结束")


def test_post_replay_start_returns_task_id(
    client: TestClient, auth_headers, patched_session
) -> None:
    resp = client.post(
        "/api/replay/start", json=_start_body(), headers=auth_headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    data = body["data"]
    assert "task_id" in data
    assert data["kind"] == "replay.run"
    assert data["total_days"] == 1


def test_replay_status_then_report(
    client: TestClient, auth_headers, patched_session
) -> None:
    resp = client.post(
        "/api/replay/start", json=_start_body(), headers=auth_headers
    )
    task_id = resp.json()["data"]["task_id"]

    final = _wait_done(client, auth_headers, task_id)
    assert final["data"]["status"] == "succeeded"

    rpt = client.get(
        f"/api/replay/{task_id}/report", headers=auth_headers
    )
    assert rpt.status_code == 200
    rpt_body = rpt.json()
    assert rpt_body["data"]["ready"] is True
    report = rpt_body["data"]["report"]
    assert report["days_count"] == 1
    assert "1" in report["metrics"]
    assert report["metrics"]["1"]["total_return_pct"] == pytest.approx(1.0)


def test_replay_report_pending_when_not_done(
    client: TestClient, auth_headers, monkeypatch: pytest.MonkeyPatch
) -> None:
    """任务进行中 → ready=False."""
    from api.routers import replay as replay_router

    class SlowSession:
        def __init__(self, config, progress_callback=None, task_id=None):
            self._config = config

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def run(self):
            time.sleep(0.5)
            return _fake_report(self._config)

    monkeypatch.setattr(replay_router, "ReplaySession", SlowSession)

    resp = client.post(
        "/api/replay/start", json=_start_body(), headers=auth_headers
    )
    task_id = resp.json()["data"]["task_id"]
    rpt = client.get(
        f"/api/replay/{task_id}/report", headers=auth_headers
    ).json()
    # 任务可能已 running / pending
    assert rpt["data"]["ready"] is False
    assert rpt["data"]["status"] in ("pending", "running", "succeeded")


def test_replay_validation_rejects_end_before_start(
    client: TestClient, auth_headers
) -> None:
    body = _start_body()
    body["end_date"] = "2024-01-01"
    resp = client.post("/api/replay/start", json=body, headers=auth_headers)
    assert resp.status_code in (400, 422)


def test_replay_validation_rejects_empty_accounts(
    client: TestClient, auth_headers
) -> None:
    body = _start_body()
    body["accounts"] = []
    resp = client.post("/api/replay/start", json=body, headers=auth_headers)
    assert resp.status_code in (400, 422)


def test_replay_history_empty_dir(
    client: TestClient,
    auth_headers,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from api.routers import replay as replay_router

    monkeypatch.setattr(
        replay_router, "DEFAULT_HISTORY_DIR", tmp_path / "no_such"
    )
    resp = client.get("/api/replay/history/list", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["data"] == {"items": [], "total": 0}


def test_replay_report_includes_days(
    client: TestClient, auth_headers, patched_session
) -> None:
    """报告应序列化 days[]，含每账户快照与字段完整."""
    resp = client.post(
        "/api/replay/start", json=_start_body(), headers=auth_headers
    )
    task_id = resp.json()["data"]["task_id"]
    _wait_done(client, auth_headers, task_id)

    rpt = client.get(
        f"/api/replay/{task_id}/report", headers=auth_headers
    ).json()
    report = rpt["data"]["report"]
    assert "days" in report
    days = report["days"]
    assert isinstance(days, list)
    assert len(days) == 1
    d0 = days[0]
    assert d0["date"] == "2024-01-08"
    assert d0["pipeline_signals"] == 1
    assert d0["matched"] == 1
    assert d0["cancelled"] == 0
    assert d0["partial"] == 0
    snapshots = d0["account_snapshots"]
    assert "1" in snapshots
    s = snapshots["1"]
    assert s["account_id"] == 1
    assert s["name"] == "t"
    assert s["portfolio_value"] == pytest.approx(1_010_000.0)
    assert s["cash"] == pytest.approx(1_010_000.0)
    assert s["positions_value"] == pytest.approx(0.0)


def test_replay_history_lists_files(
    client: TestClient,
    auth_headers,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from api.routers import replay as replay_router
    import json as _json

    hdir = tmp_path / "replay_history"
    hdir.mkdir()
    (hdir / "abc.json").write_text(
        _json.dumps({"task_id": "abc", "elapsed_seconds": 1.0}),
        encoding="utf-8",
    )
    monkeypatch.setattr(replay_router, "DEFAULT_HISTORY_DIR", hdir)
    resp = client.get("/api/replay/history/list", headers=auth_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["task_id"] == "abc"
