"""``/api/data`` —— 行情数据健康度 + 刷新.

mock fetch_daily 防止真实网络调用；mock _read_watchlist 控制 watchlist。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.routers import data as data_router


pytestmark = pytest.mark.unit


def _redirect_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """让 storage.get_stock_path 落到 tmp_path/daily 下."""
    from data import storage as storage_mod
    from config import settings as settings_mod

    daily = tmp_path / "daily"
    daily.mkdir(parents=True, exist_ok=True)

    settings = settings_mod.get_settings()
    monkeypatch.setattr(settings, "data_dir", tmp_path, raising=False)
    # 清掉任何 lru_cache，避免后续测试拿到旧的 settings 单例
    if hasattr(settings_mod.get_settings, "cache_clear"):
        # 不调用 cache_clear，避免影响其他模块；而是直接 patch 单例字段
        pass
    # storage 端不缓存 path，每次 get_stock_path 都会拿 latest data_dir


def _fake_watchlist():
    return [
        {"code": "600519", "name": "贵州茅台"},
        {"code": "000001", "name": "平安银行"},
    ]


def _fake_df(start: str = "20260101", days: int = 30) -> pd.DataFrame:
    dates = pd.date_range(start, periods=days, freq="B")
    return pd.DataFrame(
        {
            "date": dates,
            "open": [100.0] * days,
            "high": [101.0] * days,
            "low": [99.0] * days,
            "close": [100.0] * days,
            "volume": [1_000_000.0] * days,
            "amount": [1.0e8] * days,
            "change_pct": [0.0] * days,
        }
    )


class TestDataHealth:
    def test_returns_status_per_watchlist_item(
        self,
        client: TestClient,
        auth_headers: dict[str, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # 把 storage path 重定向到 tmp_path，避免污染真实缓存
        _redirect_data_dir(monkeypatch, tmp_path)

        with patch.object(data_router, "_read_watchlist", side_effect=_fake_watchlist):
            res = client.get("/api/data/health", headers=auth_headers)
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        d = body["data"]
        assert d["total"] == 2
        assert d["adjust"] == "qfq"
        # 没有任何缓存 → missing 计数 = total
        assert d["missing"] == 2

    def test_marks_stale_when_data_old(
        self,
        client: TestClient,
        auth_headers: dict[str, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _redirect_data_dir(monkeypatch, tmp_path)
        # 只为 600519 写入旧数据
        old = _fake_df(start="20200101", days=20)
        old.to_parquet(tmp_path / "daily" / "600519.parquet", index=False)

        with patch.object(data_router, "_read_watchlist", side_effect=_fake_watchlist):
            res = client.get("/api/data/health", headers=auth_headers)
        d = res.json()["data"]
        # 600519 stale (last_date in 2020), 000001 missing
        assert d["stale"] >= 1
        assert d["missing"] >= 1

    def test_holiday_gap_is_not_marked_stale(
        self,
        client: TestClient,
        auth_headers: dict[str, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """节假日期间，本地数据停在最后一个交易日不应被判为 stale.

        模拟：今天是 2026-05-06（周三），最近一个交易日是 2026-04-30
        （5/1 劳动节 + 5/4、5/5 调休 + 5/2、5/3 周末）。本地数据停在
        4/30 应当 fresh，days_behind=0。
        """
        from datetime import datetime as _dt

        _redirect_data_dir(monkeypatch, tmp_path)
        # 写入截至 2026-04-30 的日线数据（最后一个交易日）
        df_to_apr30 = _fake_df(start="20260106", days=83)
        df_to_apr30.to_parquet(
            tmp_path / "daily" / "600519.parquet", index=False
        )

        # 锁定 "now" 到 2026-05-06 14:00（劳动节后第一个交易日盘中）
        class _FrozenDt(_dt):
            @classmethod
            def now(cls, tz=None):
                return _dt(2026, 5, 6, 14, 0)

        watchlist = [{"code": "600519", "name": "茅台"}]
        with (
            patch.object(data_router, "_read_watchlist", return_value=watchlist),
            patch.object(data_router, "datetime", _FrozenDt),
        ):
            res = client.get("/api/data/health", headers=auth_headers)
        d = res.json()["data"]
        item = d["items"][0]
        assert item["stale"] is False, item
        assert item["days_behind"] == 0
        assert d["stale"] == 0
        assert d["fresh"] == 1
        assert d["expected_last_trading_date"] == "2026-04-30"


class TestDataRefresh:
    def test_refreshes_missing_codes(
        self,
        client: TestClient,
        auth_headers: dict[str, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _redirect_data_dir(monkeypatch, tmp_path)

        # 用今天日期生成 fake data → 数据不会 stale
        today = pd.Timestamp.today().normalize()
        recent_df = _fake_df(
            start=(today - pd.Timedelta(days=10)).strftime("%Y%m%d"), days=8
        )

        with (
            patch.object(
                data_router, "_read_watchlist", side_effect=_fake_watchlist
            ),
            patch.object(
                data_router, "fetch_daily", return_value=recent_df
            ) as mock_fetch,
        ):
            res = client.post(
                "/api/data/refresh",
                headers=auth_headers,
                json={"only_if_stale": True, "lookback_days": 30},
            )
        assert res.status_code == 200
        d = res.json()["data"]
        assert len(d["refreshed"]) == 2
        assert mock_fetch.call_count == 2
        assert d["adjust"] == "qfq"

    def test_skips_fresh_when_only_if_stale(
        self,
        client: TestClient,
        auth_headers: dict[str, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _redirect_data_dir(monkeypatch, tmp_path)
        # 给 600519 写入"今天"的数据（不 stale）
        today = pd.Timestamp.today().normalize()
        fresh_df = _fake_df(start=today.strftime("%Y%m%d"), days=1)
        fresh_df.to_parquet(
            tmp_path / "daily" / "600519.parquet", index=False
        )

        watchlist = [{"code": "600519", "name": "茅台"}]
        with (
            patch.object(
                data_router, "_read_watchlist", return_value=watchlist
            ),
            patch.object(data_router, "fetch_daily") as mock_fetch,
        ):
            res = client.post(
                "/api/data/refresh",
                headers=auth_headers,
                json={"only_if_stale": True},
            )
        d = res.json()["data"]
        assert len(d["refreshed"]) == 0
        assert len(d["skipped"]) == 1
        mock_fetch.assert_not_called()

    def test_records_fetch_failure(
        self,
        client: TestClient,
        auth_headers: dict[str, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _redirect_data_dir(monkeypatch, tmp_path)

        with (
            patch.object(
                data_router, "_read_watchlist", side_effect=_fake_watchlist
            ),
            patch.object(
                data_router,
                "fetch_daily",
                side_effect=RuntimeError("network down"),
            ),
        ):
            res = client.post(
                "/api/data/refresh",
                headers=auth_headers,
                json={"only_if_stale": False},
            )
        d = res.json()["data"]
        assert len(d["failed"]) == 2
        assert "network down" in d["failed"][0]["error"]

    def test_explicit_codes_override_watchlist(
        self,
        client: TestClient,
        auth_headers: dict[str, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _redirect_data_dir(monkeypatch, tmp_path)

        today = pd.Timestamp.today().normalize()
        recent_df = _fake_df(
            start=(today - pd.Timedelta(days=10)).strftime("%Y%m%d"), days=8
        )
        with patch.object(
            data_router, "fetch_daily", return_value=recent_df
        ) as mock_fetch:
            res = client.post(
                "/api/data/refresh",
                headers=auth_headers,
                json={"codes": ["600519"], "only_if_stale": False},
            )
        d = res.json()["data"]
        assert len(d["refreshed"]) == 1
        assert mock_fetch.call_count == 1
        # 仅传入的代码被处理，watchlist 不参与
        assert d["refreshed"][0]["code"] == "600519"
