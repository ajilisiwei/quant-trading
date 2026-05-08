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
    # refresh=false：不触发 ensure_daily_cache（避免测试依赖新浪外网）
    resp = client.get(
        "/api/market/stocks/999999/daily?refresh=false", headers=auth_headers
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


# ---------------------------------------------------------------------- #
# 日线缓存按需 fetch / 增量更新
# ---------------------------------------------------------------------- #
class TestEnsureDailyCache:
    """``_ensure_daily_cache`` 三个分支：首次拉取 / 增量 / 已是最新."""

    def _redirect_paths(self, monkeypatch, tmp_path):
        import api.routers.market as market_mod
        from utils import clock as clock_mod
        from config.settings import get_settings
        from datetime import date

        daily_dir = tmp_path / "daily"
        daily_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(market_mod, "DAILY_DIR", daily_dir)
        # storage.get_stock_path 走 settings.data_dir
        settings = get_settings()
        monkeypatch.setattr(settings, "data_dir", tmp_path)
        monkeypatch.setattr(clock_mod, "today", lambda: date(2026, 5, 8))
        return daily_dir

    def test_skipped_for_non_a_share(self, monkeypatch, tmp_path):
        from api.routers.market import _ensure_daily_cache
        self._redirect_paths(monkeypatch, tmp_path)
        assert _ensure_daily_cache("00700")["action"] == "skipped"
        assert _ensure_daily_cache("XYZ123")["action"] == "skipped"

    def test_fetched_when_no_cache(self, monkeypatch, tmp_path):
        import pandas as pd
        from api.routers import market as market_mod
        self._redirect_paths(monkeypatch, tmp_path)

        captured: dict[str, str] = {}

        def fake_fetch(code, start_date, end_date, adjust="qfq"):
            captured["start"] = start_date
            captured["end"] = end_date
            return pd.DataFrame([
                {"date": pd.Timestamp("2026-05-06"), "open": 10.0, "high": 10.2,
                 "low": 9.9, "close": 10.1, "volume": 1000, "amount": 1e6, "change_pct": 1.0},
                {"date": pd.Timestamp("2026-05-08"), "open": 10.1, "high": 10.3,
                 "low": 10.0, "close": 10.2, "volume": 1100, "amount": 1.1e6, "change_pct": 1.0},
            ])

        monkeypatch.setattr("data.fetcher.fetch_daily", fake_fetch)
        result = market_mod._ensure_daily_cache("600519")
        assert result["action"] == "fetched"
        assert result["rows_added"] == 2
        assert result["last_date"] == "2026-05-08"
        assert captured["end"] == "20260508"

    def test_refreshed_when_stale(self, monkeypatch, tmp_path):
        import pandas as pd
        from api.routers import market as market_mod
        from data.storage import save_dataframe, get_stock_path
        self._redirect_paths(monkeypatch, tmp_path)

        old = pd.DataFrame([
            {"date": pd.Timestamp("2026-05-06"), "open": 10.0, "high": 10.2,
             "low": 9.9, "close": 10.1, "volume": 1000, "amount": 1e6, "change_pct": 1.0},
        ])
        save_dataframe(old, get_stock_path("600519", data_type="daily"))

        def fake_fetch(code, start_date, end_date, adjust="qfq"):
            assert start_date == "20260507"  # last_date + 1
            return pd.DataFrame([
                {"date": pd.Timestamp("2026-05-07"), "open": 10.1, "high": 10.3,
                 "low": 10.0, "close": 10.25, "volume": 1100, "amount": 1.1e6, "change_pct": 1.5},
                {"date": pd.Timestamp("2026-05-08"), "open": 10.25, "high": 10.4,
                 "low": 10.2, "close": 10.35, "volume": 1200, "amount": 1.2e6, "change_pct": 1.0},
            ])

        monkeypatch.setattr("data.fetcher.fetch_daily", fake_fetch)
        result = market_mod._ensure_daily_cache("600519")
        assert result["action"] == "refreshed"
        assert result["rows_added"] == 2
        assert result["last_date"] == "2026-05-08"

        merged = pd.read_parquet(get_stock_path("600519", data_type="daily"))
        assert len(merged) == 3

    def test_cached_when_already_today(self, monkeypatch, tmp_path):
        import pandas as pd
        from api.routers import market as market_mod
        from data.storage import save_dataframe, get_stock_path
        self._redirect_paths(monkeypatch, tmp_path)

        save_dataframe(
            pd.DataFrame([
                {"date": pd.Timestamp("2026-05-08"), "open": 10.0, "high": 10.2,
                 "low": 9.9, "close": 10.1, "volume": 1000, "amount": 1e6, "change_pct": 1.0},
            ]),
            get_stock_path("600519", data_type="daily"),
        )

        def fail_fetch(*args, **kwargs):
            raise AssertionError("应该不调 fetch_daily")

        monkeypatch.setattr("data.fetcher.fetch_daily", fail_fetch)
        result = market_mod._ensure_daily_cache("600519")
        assert result["action"] == "cached"
        assert result["last_date"] == "2026-05-08"

    def test_fetch_error_returns_meta(self, monkeypatch, tmp_path):
        from api.routers import market as market_mod
        self._redirect_paths(monkeypatch, tmp_path)

        def boom(*args, **kwargs):
            raise RuntimeError("akshare timeout")

        monkeypatch.setattr("data.fetcher.fetch_daily", boom)
        result = market_mod._ensure_daily_cache("600519")
        assert result["action"] == "fetch_error"
        assert "akshare timeout" in result.get("error", "")
