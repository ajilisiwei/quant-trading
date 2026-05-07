"""tests/api/test_market.py"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration


@pytest.fixture
def seeded_watchlist():
    """通过 API 种子一条数据，验证 GET 链路；DB 由 client fixture 隔离到 tmp_path."""
    # 在测试本身里 add，省得 fixture 间依赖太复杂
    return [{"code": "000001", "name": "平安银行", "market": "ASHARE"}]


def test_get_watchlist(
    client: TestClient, auth_headers: dict
) -> None:
    # 先添加一条
    resp = client.post(
        "/api/market/watchlist",
        json={"code": "000001", "name": "平安银行", "market": "ASHARE"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    # 再 GET
    resp = client.get("/api/market/watchlist", headers=auth_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert any(it["code"] == "000001" for it in items)


def test_add_and_remove_watchlist(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.post(
        "/api/market/watchlist",
        json={"code": "600519", "name": "贵州茅台", "market": "ASHARE"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    codes = [it["code"] for it in resp.json()["data"]["items"]]
    assert "600519" in codes

    # 重复 → 409
    resp = client.post(
        "/api/market/watchlist",
        json={"code": "600519", "name": "X"},
        headers=auth_headers,
    )
    assert resp.status_code == 409

    # 删除
    resp = client.delete(
        "/api/market/watchlist/600519", headers=auth_headers
    )
    assert resp.status_code == 200
    codes = [it["code"] for it in resp.json()["data"]["items"]]
    assert "600519" not in codes

    # 删不存在 → 404
    resp = client.delete(
        "/api/market/watchlist/999999", headers=auth_headers
    )
    assert resp.status_code == 404


def test_cached_stocks_list(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.get(
        "/api/market/stocks/cached", headers=auth_headers
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "items" in data


def test_stock_daily_not_found(
    client: TestClient, auth_headers: dict
) -> None:
    resp = client.get(
        "/api/market/stocks/999999/daily", headers=auth_headers
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


# ---------------------------------------------------------------------- #
# Sprint 18 · ticker 盘中 intraday 回退
# ---------------------------------------------------------------------- #
class TestTickerIntradayFallback:
    """ticker 当日 intraday 优先：解决盘中 daily EOD 未出，前端顶栏 ticker
    只显示上交易日旧价 + 旧涨跌幅的体验问题."""

    def _seed(
        self, tmp_path, monkeypatch, *, daily_dates: list[str],
        intraday_today: list[float] | None = None,
        today_iso: str = "2026-05-06",
    ) -> None:
        import pandas as pd
        from datetime import date as _date
        from api.routers import market as market_mod
        from utils import clock as clock_mod

        # 重定向 DAILY_DIR / INTRADAY_5MIN_DIR 到 tmp_path
        daily_dir = tmp_path / "daily"
        intra_dir = tmp_path / "intraday" / "5min"
        daily_dir.mkdir(parents=True, exist_ok=True)
        intra_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(market_mod, "DAILY_DIR", daily_dir)
        monkeypatch.setattr(market_mod, "INTRADAY_5MIN_DIR", intra_dir)

        # 冻结 today
        ti = _date.fromisoformat(today_iso)
        monkeypatch.setattr(clock_mod, "today", lambda: ti)

        # daily：从 close=10.0 起步每日 +0.5
        df = pd.DataFrame({
            "date": pd.to_datetime(daily_dates),
            "close": [10.0 + i * 0.5 for i in range(len(daily_dates))],
        })
        df.to_parquet(daily_dir / "TST001.parquet", index=False)

        # intraday：今天的 5min 末值
        if intraday_today is not None:
            times = pd.date_range(
                start=f"{today_iso}T09:30:00",
                periods=len(intraday_today),
                freq="5min",
            )
            idf = pd.DataFrame({"date": times, "close": intraday_today})
            idf.to_parquet(intra_dir / "TST001.parquet", index=False)

    def _watchlist_patch(self, monkeypatch):
        from api.routers import market as market_mod
        monkeypatch.setattr(
            market_mod,
            "_read_watchlist",
            lambda: [{"code": "TST001", "name": "测试股", "market": "ASHARE"}],
        )

    def test_uses_intraday_when_daily_stale(
        self, client: TestClient, auth_headers: dict, tmp_path, monkeypatch
    ) -> None:
        # daily 停在 4/30，今天 5/6 有 intraday 末值 12.5
        self._seed(
            tmp_path, monkeypatch,
            daily_dates=["2026-04-29", "2026-04-30"],  # close = 10.0, 10.5
            intraday_today=[11.0, 11.8, 12.5],
            today_iso="2026-05-06",
        )
        self._watchlist_patch(monkeypatch)

        resp = client.get("/api/market/ticker", headers=auth_headers)
        assert resp.status_code == 200
        item = resp.json()["data"]["items"][0]
        assert item["intraday"] is True
        assert item["last_close"] == pytest.approx(12.5, abs=1e-3)
        assert item["last_date"] == "2026-05-06"
        # 涨跌幅 vs daily 最后一根（10.5）→ (12.5-10.5)/10.5 ≈ 19.05%
        assert item["change_pct"] == pytest.approx(19.05, abs=0.1)

    def test_falls_back_to_daily_when_no_intraday_today(
        self, client: TestClient, auth_headers: dict, tmp_path, monkeypatch
    ) -> None:
        self._seed(
            tmp_path, monkeypatch,
            daily_dates=["2026-04-29", "2026-04-30"],  # 10.0, 10.5
            intraday_today=None,                        # 没有今日 intraday
            today_iso="2026-05-06",
        )
        self._watchlist_patch(monkeypatch)

        resp = client.get("/api/market/ticker", headers=auth_headers)
        item = resp.json()["data"]["items"][0]
        assert item["intraday"] is False
        assert item["last_close"] == pytest.approx(10.5, abs=1e-3)
        assert item["last_date"] == "2026-04-30"
        # 标准 daily 涨跌幅：(10.5-10.0)/10.0 = 5.0%
        assert item["change_pct"] == pytest.approx(5.0, abs=0.01)

    def test_no_fallback_when_daily_already_today(
        self, client: TestClient, auth_headers: dict, tmp_path, monkeypatch
    ) -> None:
        # daily 已经有今天的 EOD（盘后），不应被 intraday 覆盖
        self._seed(
            tmp_path, monkeypatch,
            daily_dates=["2026-04-30", "2026-05-06"],  # 10.0, 10.5
            intraday_today=[99.99],                     # 极端值，不应生效
            today_iso="2026-05-06",
        )
        self._watchlist_patch(monkeypatch)

        resp = client.get("/api/market/ticker", headers=auth_headers)
        item = resp.json()["data"]["items"][0]
        assert item["intraday"] is False
        assert item["last_close"] == pytest.approx(10.5, abs=1e-3)
