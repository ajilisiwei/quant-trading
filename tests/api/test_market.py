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


def test_watchlist_lazy_backfills_sector(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """空 sector 的条目首次 GET /watchlist 会从 AKShare 拉行业并写回 DB；
    二次 GET DB 已有值，不再触发 AKShare 调用."""
    from data import fetcher
    from api.routers import market as market_router

    fetcher.reset_industry_cache()

    # 1) 添加一条 — sector 默认空串
    resp = client.post(
        "/api/market/watchlist",
        json={"code": "600519", "name": "贵州茅台", "market": "ASHARE"},
        headers=auth_headers,
    )
    assert resp.status_code == 200

    # 2) 替换 _resolve_and_persist_sector：模拟『拉到行业 → 写回 DB』
    calls: list[str] = []

    def _fake_resolve(store, code: str) -> str:
        calls.append(code)
        store.update(code, sector="酿酒行业")
        return "酿酒行业"

    monkeypatch.setattr(
        market_router, "_resolve_and_persist_sector", _fake_resolve
    )

    # 3) 首次 GET — 触发回填
    resp = client.get("/api/market/watchlist", headers=auth_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    target = next(it for it in items if it["code"] == "600519")
    assert target["sector"] == "酿酒行业"
    assert calls == ["600519"]

    # 4) 二次 GET — DB 已回填，不应再调用 _resolve
    calls.clear()
    resp = client.get("/api/market/watchlist", headers=auth_headers)
    items = resp.json()["data"]["items"]
    target = next(it for it in items if it["code"] == "600519")
    assert target["sector"] == "酿酒行业"
    assert calls == [], "DB 已回填后不应再次调用 _resolve_and_persist_sector"


def test_cached_endpoint_returns_sector(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """``/api/market/stocks/cached`` 返回项必须含 sector 字段."""
    import pandas as pd
    from api.routers import market as market_router
    from data import fetcher

    fetcher.reset_industry_cache()

    # 写一个 fake parquet 到隔离 tmp_path/daily
    daily_dir = tmp_path / "fake_daily"
    daily_dir.mkdir()
    pd.DataFrame(
        {"date": ["2026-05-08"], "close": [1800.0]}
    ).to_parquet(daily_dir / "600519.parquet")
    monkeypatch.setattr(market_router, "DAILY_DIR", daily_dir)

    # mock industry → "酿酒行业"（cached 端点内部会 fallback 到 fetch_stock_industry）
    monkeypatch.setattr(
        fetcher, "fetch_stock_industry", lambda code: "酿酒行业"
    )
    # 同时 patch 已 import 到 market_router 模块作用域以内的引用 — 端点内是
    # `from data.fetcher import fetch_stock_industry`，新 import 会读取
    # patch 后的属性
    resp = client.get(
        "/api/market/stocks/cached", headers=auth_headers
    )
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["code"] == "600519"
    assert items[0]["sector"] == "酿酒行业"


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

    def _redirect_paths(self, monkeypatch, tmp_path, *, hour: int = 17):
        import api.routers.market as market_mod
        from utils import clock as clock_mod
        from config.settings import get_settings
        from datetime import date, datetime

        daily_dir = tmp_path / "daily"
        daily_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(market_mod, "DAILY_DIR", daily_dir)
        # storage.get_stock_path 走 settings.data_dir
        settings = get_settings()
        monkeypatch.setattr(settings, "data_dir", tmp_path)
        monkeypatch.setattr(clock_mod, "today", lambda: date(2026, 5, 8))
        # Bug 1 修复后：``_is_after_market_close`` 依赖 ``clock.now()``。
        # 默认设为 17:00（盘后），让现有断言（cached when last == today）继续通过。
        monkeypatch.setattr(
            clock_mod, "now",
            lambda h=hour: datetime(2026, 5, 8, h, 0, 0),
        )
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

    # ------------------------------------------------------------------ #
    # Bug 1 回归：盘中拿到的当日不完整 bar 必须能在盘后被增量覆盖
    # ------------------------------------------------------------------ #
    def test_refreshes_within_today_during_trading_hours(
        self, monkeypatch, tmp_path
    ):
        """盘中（hour < 16）即使 ``last_date == today`` 也要刷新当日 bar."""
        import pandas as pd
        from api.routers import market as market_mod
        from data.storage import save_dataframe, get_stock_path

        # 11:00 触发：当前缓存里已经存在一条当日不完整 bar（close=10.0）
        self._redirect_paths(monkeypatch, tmp_path, hour=11)
        save_dataframe(
            pd.DataFrame([
                {"date": pd.Timestamp("2026-05-07"), "open": 9.8, "high": 10.0,
                 "low": 9.7, "close": 9.9, "volume": 900, "amount": 9e5, "change_pct": 0.5},
                {"date": pd.Timestamp("2026-05-08"), "open": 10.0, "high": 10.1,
                 "low": 9.95, "close": 10.0, "volume": 500, "amount": 5e5, "change_pct": 1.0},
            ]),
            get_stock_path("600519", data_type="daily"),
        )

        def fake_fetch(code, start_date, end_date, adjust="qfq"):
            # 关键断言：start_date 必须 ≤ 当日，使新 bar 能覆盖已有 bar
            assert start_date == "20260508", f"应从今日重新拉取，实际 {start_date}"
            return pd.DataFrame([
                # 模拟下午盘后完整数据：close 已变 10.2
                {"date": pd.Timestamp("2026-05-08"), "open": 10.0, "high": 10.3,
                 "low": 9.9, "close": 10.2, "volume": 1500, "amount": 1.5e6, "change_pct": 2.0},
            ])

        monkeypatch.setattr("data.fetcher.fetch_daily", fake_fetch)
        result = market_mod._ensure_daily_cache("600519")
        assert result["action"] == "refreshed", result
        assert result["last_date"] == "2026-05-08"

        merged = pd.read_parquet(get_stock_path("600519", data_type="daily"))
        merged = merged.sort_values("date").reset_index(drop=True)
        assert len(merged) == 2  # 当日 bar 被覆盖而非追加
        today_row = merged.iloc[-1]
        assert float(today_row["close"]) == pytest.approx(10.2)
        assert float(today_row["volume"]) == pytest.approx(1500)

    def test_cached_today_after_market_close(self, monkeypatch, tmp_path):
        """盘后（hour >= 16）``last_date == today`` 直接 cached，不再 fetch."""
        import pandas as pd
        from api.routers import market as market_mod
        from data.storage import save_dataframe, get_stock_path

        self._redirect_paths(monkeypatch, tmp_path, hour=17)
        save_dataframe(
            pd.DataFrame([
                {"date": pd.Timestamp("2026-05-08"), "open": 10.0, "high": 10.3,
                 "low": 9.9, "close": 10.2, "volume": 1500, "amount": 1.5e6, "change_pct": 2.0},
            ]),
            get_stock_path("600519", data_type="daily"),
        )

        def fail_fetch(*a, **kw):
            raise AssertionError("盘后已 cached，不应再调 fetch_daily")

        monkeypatch.setattr("data.fetcher.fetch_daily", fail_fetch)
        result = market_mod._ensure_daily_cache("600519")
        assert result["action"] == "cached"
        assert result["last_date"] == "2026-05-08"

    # ------------------------------------------------------------------ #
    # Bug 3 回归：指数代码（000300 等）必须 skip，不抛 KeyError
    # ------------------------------------------------------------------ #
    def test_skipped_for_index_code(self, monkeypatch, tmp_path):
        """``000300`` 沪深 300 指数代码：前缀白名单兜底直接 skipped。"""
        from api.routers import market as market_mod
        self._redirect_paths(monkeypatch, tmp_path)

        def fail_fetch(*a, **kw):
            raise AssertionError("指数代码不应调用 fetch_daily（个股接口）")

        monkeypatch.setattr("data.fetcher.fetch_daily", fail_fetch)
        result = market_mod._ensure_daily_cache("000300")
        assert result["action"] == "skipped"
        # 抽几个常见指数都覆盖一下
        assert market_mod._ensure_daily_cache("399001")["action"] == "skipped"
        assert market_mod._ensure_daily_cache("000905")["action"] == "skipped"

    def test_000001_treated_as_individual_stock_not_index(self, monkeypatch, tmp_path):
        """**回归测试**：000001 是平安银行（深圳主板个股），不是指数；
        早期版本曾误把它加入 _KNOWN_INDEX_CODES，导致用户拿不到平安银行 K 线。"""
        import pandas as pd
        from api.routers import market as market_mod
        self._redirect_paths(monkeypatch, tmp_path)

        called_with: dict = {}

        def fake_fetch(code, start_date, end_date, adjust="qfq"):
            called_with["code"] = code
            return pd.DataFrame([
                {"date": pd.Timestamp("2026-05-08"), "open": 11.0, "high": 11.2,
                 "low": 10.9, "close": 11.1, "volume": 1000, "amount": 1e6,
                 "change_pct": 0.5},
            ])

        monkeypatch.setattr("data.fetcher.fetch_daily", fake_fetch)
        result = market_mod._ensure_daily_cache("000001")
        # 应走正常 fetch 路径，而非 skipped
        assert result["action"] == "fetched", (
            f"000001 应被识别为平安银行个股，但 action={result['action']}"
        )
        assert called_with.get("code") == "000001"
        # 同样验证 000002（万科 A）
        assert market_mod._ensure_daily_cache("000002")["action"] == "fetched"

    def test_index_code_fallback_returns_fetch_error_not_raise(
        self, monkeypatch, tmp_path
    ):
        """假设白名单未来漏掉某指数代码：fetch 抛 KeyError 时归类 fetch_error，
        不向调用方抛异常。"""
        from api.routers import market as market_mod
        self._redirect_paths(monkeypatch, tmp_path)

        # 注入"未在白名单内"的代码：临时把 _KNOWN_INDEX_CODES 清空，让 600519
        # 落入正常分支，再强制 fetch 抛 KeyError 模拟列结构异常
        monkeypatch.setattr(market_mod, "_KNOWN_INDEX_CODES", frozenset())

        def keyerror_fetch(*a, **kw):
            raise KeyError("date")

        monkeypatch.setattr("data.fetcher.fetch_daily", keyerror_fetch)
        result = market_mod._ensure_daily_cache("600519")
        assert result["action"] == "fetch_error"
        assert "KeyError" in result.get("error", "")
