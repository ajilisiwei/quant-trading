"""``/api/research/ic/*`` 端点集成测试 — Sprint 11 §4.8."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.routers import research as research_router


pytestmark = pytest.mark.integration


def _seed_history(reports_dir: Path) -> None:
    """写入两期 IC 报告（_history.json）。"""
    reports_dir.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "period_label": "2026-03",
            "period_end": "2026-03-31",
            "reports": {
                "trend": {
                    "factor_name": "trend",
                    "ic_30d": {
                        "factor_name": "trend",
                        "period": "30d",
                        "ic_value": 0.06,
                        "sample_size": 100,
                        "is_significant": True,
                    },
                    "ic_60d": None,
                    "ic_90d": None,
                    "status": "healthy",
                    "consecutive_failing_months": 0,
                    "current_weight": 35.0,
                    "proposed_weight": None,
                },
            },
            "failing_factors": [],
            "proposed_weight_adjustments": None,
            "summary_md": "# 3 月 IC 报告",
        },
        {
            "period_label": "2026-04",
            "period_end": "2026-04-30",
            "reports": {
                "trend": {
                    "factor_name": "trend",
                    "ic_30d": {
                        "factor_name": "trend",
                        "period": "30d",
                        "ic_value": 0.001,
                        "sample_size": 100,
                        "is_significant": False,
                    },
                    "ic_60d": None,
                    "ic_90d": None,
                    "status": "warning",
                    "consecutive_failing_months": 1,
                    "current_weight": 35.0,
                    "proposed_weight": 30.0,
                },
            },
            "failing_factors": [],
            "proposed_weight_adjustments": {"trend": 30.0, "rsi": 70.0},
            "summary_md": "# 4 月 IC 报告",
        },
    ]
    (reports_dir / "_history.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def test_get_ic_current_returns_latest(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports_dir = tmp_path / "ic_reports"
    _seed_history(reports_dir)
    monkeypatch.setattr(research_router, "_ic_reports_dir", lambda: reports_dir)

    resp = client.get("/api/research/ic/current", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["period_label"] == "2026-04"
    assert "trend" in data["reports"]
    assert data["proposed_weight_adjustments"] == {"trend": 30.0, "rsi": 70.0}


def test_get_ic_current_empty_when_no_reports(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        research_router, "_ic_reports_dir", lambda: tmp_path / "empty"
    )
    resp = client.get("/api/research/ic/current", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["period_label"] is None
    assert data["reports"] == {}


def test_get_ic_history_filters_by_since(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reports_dir = tmp_path / "ic_reports"
    _seed_history(reports_dir)
    monkeypatch.setattr(research_router, "_ic_reports_dir", lambda: reports_dir)

    # 不带 since
    resp = client.get("/api/research/ic/history", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 2

    # 仅看 4 月起
    resp2 = client.get(
        "/api/research/ic/history?since=2026-04", headers=auth_headers
    )
    assert resp2.status_code == 200
    data2 = resp2.json()["data"]
    assert data2["total"] == 1
    assert data2["items"][0]["period_label"] == "2026-04"


def test_post_adjust_weights_dry_run_validates_total(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    body = {
        "proposed_weights": {
            "trend": 30.0,
            "momentum": 25.0,
            "rsi": 10.0,
            "volume": 10.0,
            "bias": 10.0,
            "structure": 15.0,
        },
        "dry_run": True,
    }
    resp = client.post(
        "/api/research/ic/adjust-weights", json=body, headers=auth_headers
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["applied"] is False
    assert data["dry_run"] is True
    assert data["new_weights"]["trend"] == 30.0
    assert "old_weights" in data


def test_post_adjust_weights_rejects_non_100_sum(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    body = {
        "proposed_weights": {"trend": 50.0, "rsi": 30.0},
        "dry_run": True,
    }
    resp = client.post(
        "/api/research/ic/adjust-weights", json=body, headers=auth_headers
    )
    assert resp.status_code == 400


def test_post_adjust_weights_rejects_empty_body(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    body = {"proposed_weights": {}, "dry_run": True}
    resp = client.post(
        "/api/research/ic/adjust-weights", json=body, headers=auth_headers
    )
    assert resp.status_code == 400


def test_post_adjust_weights_blocks_actual_apply(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    """显式 dry_run=False 当前应被拒绝（需走人工审核）。"""
    body = {
        "proposed_weights": {
            "trend": 30.0,
            "momentum": 25.0,
            "rsi": 10.0,
            "volume": 10.0,
            "bias": 10.0,
            "structure": 15.0,
        },
        "dry_run": False,
    }
    resp = client.post(
        "/api/research/ic/adjust-weights", json=body, headers=auth_headers
    )
    assert resp.status_code == 400
