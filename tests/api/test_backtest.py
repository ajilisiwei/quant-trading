"""tests/api/test_backtest.py — Backtest 同步端点

依赖本地缓存 data/daily/000001.parquet 等真实数据；
缺数据时跳过对应测试。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DAILY_DIR = PROJECT_ROOT / "data" / "daily"


def _has_parquet(code: str) -> bool:
    return (DAILY_DIR / f"{code}.parquet").exists()


def test_unknown_strategy_returns_400(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/backtest/single",
        json={
            "code": "000001",
            "start_date": "2025-01-01",
            "end_date": "2025-12-31",
            "strategy_id": "bogus_strat",
            "params": {},
        },
        headers=auth_headers,
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "BAD_REQUEST"


@pytest.mark.skipif(
    not _has_parquet("000001"), reason="本地无 000001.parquet 数据"
)
def test_single_smacross_runs(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/backtest/single",
        json={
            "code": "000001",
            "start_date": "2025-01-01",
            "end_date": "2025-12-31",
            "strategy_id": "sma_cross",
            "params": {"fast": 5, "slow": 20, "stake": 100},
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "report" in data
    assert "trades" in data
    assert isinstance(data["trades"], list)


def test_invalid_date_format(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/backtest/single",
        json={
            "code": "000001",
            "start_date": "2025/01/01",
            "end_date": "2025-12-31",
            "strategy_id": "sma_cross",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 400
