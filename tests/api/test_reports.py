"""tests/api/test_reports.py — /api/reports 集成测试.

打桩 :func:`scripts.period_report.main`，验证四个端点：generate / list / read /
markdown / delete 行为正确。
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from scripts import period_report

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------- #
# Fixtures
# ---------------------------------------------------------------------- #
@pytest.fixture
def isolated_reports_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """把 REPORTS_DIR 重定向到 tmp_path，避免污染生产路径."""
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(period_report, "REPORTS_DIR", reports_dir)
    return reports_dir


@pytest.fixture
def stub_main(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """打桩 :func:`scripts.period_report.main` —— 不真实跑报告."""
    state: dict[str, Any] = {"calls": [], "raise": False}

    def _fake_main(
        period: str,
        period_label: str | None = None,
        push: bool = True,
        include_archived: bool = False,
        manager: Any = None,
    ) -> period_report.PeriodResult:
        state["calls"].append(
            {
                "period": period,
                "period_label": period_label,
                "push": push,
                "include_archived": include_archived,
            }
        )
        if state["raise"]:
            raise RuntimeError("故意失败")
        label = period_label or "2026-W18"
        # 写一份真实的 md/json 到 isolated_reports_dir，让 list/read 端点能找到
        from scripts.period_report import REPORTS_DIR

        base = Path(REPORTS_DIR) / period
        base.mkdir(parents=True, exist_ok=True)
        md_path = base / f"{label}.md"
        json_path = base / f"{label}.json"
        result = period_report.PeriodResult(
            period=period,  # type: ignore[arg-type]
            period_label=label,
            start_date=date(2026, 4, 27),
            end_date=date(2026, 5, 3),
            accounts_summary={},
            benchmark_summary=None,
            risk_events={"blacklist": 1},
            top_winning_trades=[],
            top_losing_trades=[],
            md_path=md_path,
            json_path=json_path,
            push_success=push,
        )
        md_path.write_text(f"# {period} {label}\n", encoding="utf-8")
        json_path.write_text(
            json.dumps(result.to_serializable(), ensure_ascii=False),
            encoding="utf-8",
        )
        return result

    from api.routers import reports as reports_router

    monkeypatch.setattr(reports_router.period_report, "main", _fake_main)
    return state


# ---------------------------------------------------------------------- #
# POST /api/reports/generate
# ---------------------------------------------------------------------- #
def test_post_generate_week(
    client: TestClient,
    auth_headers: dict[str, str],
    stub_main: dict[str, Any],
    isolated_reports_dir: Path,
) -> None:
    resp = client.post(
        "/api/reports/generate",
        json={"period": "week", "period_label": "2026-W18", "push": False},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    data = body["data"]
    assert data["period"] == "week"
    assert data["period_label"] == "2026-W18"
    assert data["push_success"] is False
    # stub 收到的参数
    assert len(stub_main["calls"]) == 1
    call = stub_main["calls"][0]
    assert call["period"] == "week"
    assert call["push"] is False


def test_post_generate_invalid_period(
    client: TestClient,
    auth_headers: dict[str, str],
    stub_main: dict[str, Any],
    isolated_reports_dir: Path,
) -> None:
    resp = client.post(
        "/api/reports/generate",
        json={"period": "decade"},
        headers=auth_headers,
    )
    assert resp.status_code == 400


def test_post_generate_failure(
    client: TestClient,
    auth_headers: dict[str, str],
    stub_main: dict[str, Any],
    isolated_reports_dir: Path,
) -> None:
    stub_main["raise"] = True
    resp = client.post(
        "/api/reports/generate",
        json={"period": "week"},
        headers=auth_headers,
    )
    assert resp.status_code == 500


# ---------------------------------------------------------------------- #
# GET /api/reports/list
# ---------------------------------------------------------------------- #
def test_get_list_empty(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_reports_dir: Path,
) -> None:
    resp = client.get(
        "/api/reports/list?period=week", headers=auth_headers
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"]["items"] == []
    assert body["data"]["total"] == 0


def test_get_list_returns_metadata(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_reports_dir: Path,
) -> None:
    base = isolated_reports_dir / "week"
    base.mkdir(parents=True, exist_ok=True)
    for label, end in (("2026-W17", "2026-04-26"), ("2026-W18", "2026-05-03")):
        (base / f"{label}.json").write_text(
            json.dumps(
                {
                    "period": "week",
                    "period_label": label,
                    "start_date": "2026-04-27",
                    "end_date": end,
                    "accounts_summary": {"1": {}, "2": {}},
                    "benchmark_summary": {"account_id": 99},
                    "push_success": True,
                    "md_path": str(base / f"{label}.md"),
                    "json_path": str(base / f"{label}.json"),
                }
            ),
            encoding="utf-8",
        )
    resp = client.get("/api/reports/list?period=week", headers=auth_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert [it["period_label"] for it in items] == ["2026-W18", "2026-W17"]
    assert items[0]["accounts_count"] == 2
    assert items[0]["has_benchmark"] is True


def test_get_list_invalid_period(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_reports_dir: Path,
) -> None:
    resp = client.get(
        "/api/reports/list?period=decade", headers=auth_headers
    )
    assert resp.status_code == 400


# ---------------------------------------------------------------------- #
# GET /api/reports/{period}/{label}
# ---------------------------------------------------------------------- #
def test_get_report_json(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_reports_dir: Path,
) -> None:
    base = isolated_reports_dir / "month"
    base.mkdir(parents=True, exist_ok=True)
    payload = {"period": "month", "period_label": "2026-04", "foo": "bar"}
    (base / "2026-04.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )
    resp = client.get(
        "/api/reports/month/2026-04", headers=auth_headers
    )
    assert resp.status_code == 200
    assert resp.json()["data"] == payload


def test_get_report_not_found(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_reports_dir: Path,
) -> None:
    resp = client.get(
        "/api/reports/week/2026-W99", headers=auth_headers
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------- #
# GET /api/reports/{period}/{label}/markdown
# ---------------------------------------------------------------------- #
def test_get_report_markdown(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_reports_dir: Path,
) -> None:
    base = isolated_reports_dir / "year"
    base.mkdir(parents=True, exist_ok=True)
    md = "# 2026 年报\n\n收益不错"
    (base / "2026.md").write_text(md, encoding="utf-8")
    resp = client.get(
        "/api/reports/year/2026/markdown", headers=auth_headers
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["markdown"] == md
    assert data["period"] == "year"
    assert data["period_label"] == "2026"


def test_get_report_markdown_not_found(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_reports_dir: Path,
) -> None:
    resp = client.get(
        "/api/reports/week/2026-W99/markdown", headers=auth_headers
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------- #
# DELETE /api/reports/{period}/{label}
# ---------------------------------------------------------------------- #
def test_delete_report(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_reports_dir: Path,
) -> None:
    base = isolated_reports_dir / "week"
    base.mkdir(parents=True, exist_ok=True)
    (base / "2026-W18.md").write_text("# w18", encoding="utf-8")
    (base / "2026-W18.json").write_text("{}", encoding="utf-8")
    resp = client.delete(
        "/api/reports/week/2026-W18", headers=auth_headers
    )
    assert resp.status_code == 200
    deleted = resp.json()["data"]["deleted"]
    assert len(deleted) == 2
    assert not (base / "2026-W18.md").exists()
    assert not (base / "2026-W18.json").exists()


def test_delete_report_not_found(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_reports_dir: Path,
) -> None:
    resp = client.delete(
        "/api/reports/week/2026-W99", headers=auth_headers
    )
    assert resp.status_code == 404


def test_delete_report_invalid_period(
    client: TestClient,
    auth_headers: dict[str, str],
    isolated_reports_dir: Path,
) -> None:
    resp = client.delete(
        "/api/reports/decade/2026", headers=auth_headers
    )
    assert resp.status_code == 400
