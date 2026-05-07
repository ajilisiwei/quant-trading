"""Sprint 18 · ``get_quote`` / ``get_kline`` 盘中 intraday 回退.

防回归：daily 缓存最后一根 < 今天时，handler 必须自动用 ``data/intraday/5min``
今日聚合作为「现价」/「最新一根 K」，否则 AI 会拿到上个交易日的旧价（用户报）.
"""

from __future__ import annotations

from pathlib import Path
from datetime import date

import pandas as pd
import pytest


pytestmark = pytest.mark.unit


def _seed_daily(data_dir: Path, code: str, last_date: str) -> None:
    """造一个截止 ``last_date`` 的 daily parquet."""
    daily = data_dir / "daily"
    daily.mkdir(parents=True, exist_ok=True)
    dates = pd.date_range(end=last_date, periods=20, freq="B")
    df = pd.DataFrame(
        {
            "date": dates,
            "open": [10.0] * 20,
            "high": [10.5] * 20,
            "low": [9.8] * 20,
            "close": [10.0 + i * 0.05 for i in range(20)],
            "volume": [1_000_000] * 20,
            "amount": [1.0e7] * 20,
            "change_pct": [0.0] * 20,
        }
    )
    df.to_parquet(daily / f"{code}.parquet", index=False)


def _seed_intraday(data_dir: Path, code: str, today: date, closes: list[float]) -> None:
    """造一个含 ``today`` 全部 5min bars 的 intraday parquet."""
    intra = data_dir / "intraday" / "5min"
    intra.mkdir(parents=True, exist_ok=True)
    times = pd.date_range(
        start=pd.Timestamp(today.isoformat() + "T09:30:00"),
        periods=len(closes),
        freq="5min",
    )
    df = pd.DataFrame(
        {
            "date": times,
            "open": [c - 0.05 for c in closes],
            "high": [c + 0.10 for c in closes],
            "low": [c - 0.10 for c in closes],
            "close": closes,
            "volume": [10_000] * len(closes),
            "amount": [1.0e5] * len(closes),
        }
    )
    df.to_parquet(intra / f"{code}.parquet", index=False)


@pytest.fixture
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """让 storage / handler 都吃 tmp_path."""
    from config import settings as settings_mod

    s = settings_mod.get_settings()
    monkeypatch.setattr(s, "data_dir", tmp_path, raising=False)
    return tmp_path


def _freeze_today(monkeypatch: pytest.MonkeyPatch, target: date) -> None:
    """把 utils.clock.today() 锁死到 target，避免依赖系统时钟."""
    from utils import clock as clock_mod

    monkeypatch.setattr(clock_mod, "today", lambda: target)
    # handlers 模块从 utils.clock 直接 import，需同时 patch 调用方


class TestGetQuoteIntradayFallback:
    def test_uses_intraday_when_daily_stale(
        self,
        isolated_data_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """daily 停在 2026-04-30，今天 2026-05-06 有 intraday → 必须用 22.26."""
        _seed_daily(isolated_data_dir, "002245", "2026-04-30")
        _seed_intraday(
            isolated_data_dir,
            "002245",
            date(2026, 5, 6),
            closes=[20.98, 21.50, 22.00, 22.20, 22.26],
        )
        _freeze_today(monkeypatch, date(2026, 5, 6))

        from llm.tools import handlers as h

        r = h.get_quote({"code": "002245"})
        assert r.get("date") == "2026-05-06"
        assert r["close"] == pytest.approx(22.26, abs=1e-3)
        assert r["stale_daily"] is True
        assert "intraday" in r
        assert r["intraday"]["bars_count"] == 5
        # change_pct vs prev_close（daily 最后一根的 close = 10.0 + 19*0.05 = 10.95）
        # 仅断言为正涨幅大于 0
        assert r["change_pct"] > 0

    def test_falls_back_to_daily_when_no_intraday_today(
        self,
        isolated_data_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """没有今天 intraday → 老路径，仍返回 daily 最后一根."""
        _seed_daily(isolated_data_dir, "002245", "2026-04-30")
        # intraday 只到 4/29
        _seed_intraday(
            isolated_data_dir, "002245", date(2026, 4, 29), closes=[10.0, 10.05]
        )
        _freeze_today(monkeypatch, date(2026, 5, 6))

        from llm.tools import handlers as h

        r = h.get_quote({"code": "002245"})
        assert r["date"] == "2026-04-30"
        assert r["stale_daily"] is False
        assert "intraday" not in r

    def test_no_fallback_when_daily_already_today(
        self,
        isolated_data_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """daily 已经有今天 → 不走 intraday."""
        _seed_daily(isolated_data_dir, "002245", "2026-05-06")
        _seed_intraday(
            isolated_data_dir, "002245", date(2026, 5, 6), closes=[99.99]
        )
        _freeze_today(monkeypatch, date(2026, 5, 6))

        from llm.tools import handlers as h

        r = h.get_quote({"code": "002245"})
        assert r["date"] == "2026-05-06"
        assert r["stale_daily"] is False
        # 用 daily 最后一根 close = 10.0 + 19*0.05 = 10.95（不是 intraday 的 99.99）
        assert r["close"] == pytest.approx(10.95, abs=1e-3)


class TestGetKlineIntradayAppend:
    def test_appends_today_when_daily_stale(
        self,
        isolated_data_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _seed_daily(isolated_data_dir, "002245", "2026-04-30")
        _seed_intraday(
            isolated_data_dir,
            "002245",
            date(2026, 5, 6),
            closes=[20.98, 22.26],
        )
        _freeze_today(monkeypatch, date(2026, 5, 6))

        from llm.tools import handlers as h

        r = h.get_kline({"code": "002245", "days": 60})
        assert r["intraday_appended"] is True
        last = r["items"][-1]
        assert last["date"] == "2026-05-06"
        assert last.get("synthesized_from_intraday") is True
        assert last["close"] == pytest.approx(22.26, abs=1e-3)

    def test_no_append_when_daily_has_today(
        self,
        isolated_data_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _seed_daily(isolated_data_dir, "002245", "2026-05-06")
        _seed_intraday(
            isolated_data_dir, "002245", date(2026, 5, 6), closes=[99.99]
        )
        _freeze_today(monkeypatch, date(2026, 5, 6))

        from llm.tools import handlers as h

        r = h.get_kline({"code": "002245", "days": 60})
        assert r["intraday_appended"] is False
        assert not r["items"][-1].get("synthesized_from_intraday")
