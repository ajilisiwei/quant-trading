"""``scripts._bulk_fetch_daily`` 单测：mock fetch_daily, 验证：

- 跳过逻辑（已存在且 fresh）
- 失败 code 写入 ``_fetch_failed.log``
- universe 收集器过滤无效代码
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from scripts import _bulk_fetch_daily as bf


pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _isolate_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """所有 storage IO 重定向到 tmp_path，避免污染真实 data/daily/."""
    # 重定向脚本内部的 DAILY_DIR / FAIL_LOG
    monkeypatch.setattr(bf, "DAILY_DIR", tmp_path / "daily")
    monkeypatch.setattr(bf, "FAIL_LOG", tmp_path / "daily" / "_fetch_failed.log")

    # 重定向 storage 的 base_dir (通过 settings)
    import config.settings as settings_mod
    settings_mod._cached = None
    monkeypatch.setenv("QT_DATA_DIR", str(tmp_path))
    return tmp_path


class TestIsValidAShare:
    @pytest.mark.parametrize(
        "code,expected",
        [
            ("600519", True),
            ("000001", True),
            ("300750", True),
            ("688256", True),
            ("400001", False),   # 北交所 4 字头 — 不在主流前缀
            ("12345", False),    # 5 位
            ("60051X", False),   # 含字母
            ("", False),
        ],
    )
    def test_valid_codes(self, code: str, expected: bool) -> None:
        assert bf._is_valid_a_share(code) is expected


class TestShouldSkip:
    def test_skip_when_fresh(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        today = datetime(2026, 5, 8)
        # mock 已存在且 last == today
        monkeypatch.setattr(bf, "stock_data_exists", lambda c: True)
        monkeypatch.setattr(
            bf, "get_data_last_date", lambda c: pd.Timestamp(today)
        )
        assert bf.should_skip("600519", today, freshness_days=5) is True

    def test_no_skip_when_stale(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        today = datetime(2026, 5, 8)
        old = today - timedelta(days=30)
        monkeypatch.setattr(bf, "stock_data_exists", lambda c: True)
        monkeypatch.setattr(
            bf, "get_data_last_date", lambda c: pd.Timestamp(old)
        )
        assert bf.should_skip("600519", today, freshness_days=5) is False

    def test_no_skip_when_absent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        today = datetime(2026, 5, 8)
        monkeypatch.setattr(bf, "stock_data_exists", lambda c: False)
        assert bf.should_skip("600519", today) is False


class TestFetchOne:
    def test_ok_path_writes_file(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-05-01", "2026-05-02"]),
                "open": [10.0, 10.5],
                "high": [10.5, 11.0],
                "low": [9.5, 10.0],
                "close": [10.5, 10.8],
                "volume": [1000, 1200],
                "amount": [10500.0, 12960.0],
                "change_pct": [0.0, 2.86],
            }
        )
        monkeypatch.setattr(bf, "fetch_daily", lambda *a, **kw: df)
        status = bf.fetch_one("600519", "20240501", "20260508")
        assert status == "ok"
        # 写入了文件
        from data.storage import get_stock_path
        assert get_stock_path("600519").exists()

    def test_empty_logs_to_failfile(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(
            bf, "fetch_daily", lambda *a, **kw: pd.DataFrame()
        )
        status = bf.fetch_one("999999", "20240501", "20260508")
        assert status == "empty"
        assert bf.FAIL_LOG.exists()
        content = bf.FAIL_LOG.read_text(encoding="utf-8")
        assert "999999" in content
        assert "empty" in content

    def test_exception_logs_to_failfile(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _boom(*a: Any, **kw: Any) -> pd.DataFrame:
            raise RuntimeError("simulated network err")

        monkeypatch.setattr(bf, "fetch_daily", _boom)
        status = bf.fetch_one("600519", "20240501", "20260508")
        assert status == "fail"
        assert bf.FAIL_LOG.exists()
        content = bf.FAIL_LOG.read_text(encoding="utf-8")
        assert "600519" in content
        assert "simulated network err" in content


class TestRun:
    def test_skips_existing_and_fetches_missing(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # 600519 已存在 + 最新 → skip
        # 000001 缺失 → 拉取
        # 300750 fetch_daily 抛错 → fail
        existing = {"600519"}

        def _exists(code: str) -> bool:
            return code in existing

        def _last(code: str) -> pd.Timestamp | None:
            if code in existing:
                return pd.Timestamp(datetime.now())
            return None

        def _fetch(code: str, **kw: Any) -> pd.DataFrame:
            if code == "300750":
                raise RuntimeError("err")
            return pd.DataFrame(
                {
                    "date": pd.to_datetime(["2026-05-01"]),
                    "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
                    "volume": [1], "amount": [1.0], "change_pct": [0.0],
                }
            )

        monkeypatch.setattr(bf, "stock_data_exists", _exists)
        monkeypatch.setattr(bf, "get_data_last_date", _last)
        monkeypatch.setattr(bf, "fetch_daily", _fetch)

        result = bf.run(["600519", "000001", "300750"], rate=0.0)
        assert result["skip"] == 1
        assert result["ok"] == 1
        assert result["fail"] == 1
        assert result["total"] == 3

        # fail log 应该有 300750
        assert bf.FAIL_LOG.exists()
        assert "300750" in bf.FAIL_LOG.read_text(encoding="utf-8")


class TestCollectUniverse:
    def test_dedups_and_filters_invalid(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # 模拟 ak 返回：HS300 给两只，CYB 给一只重复 + 一只新 + 一只非法
        import akshare as ak

        def _csindex(symbol: str) -> pd.DataFrame:
            if symbol == "000300":
                return pd.DataFrame({"成分券代码": ["600519", "000001"]})
            if symbol == "000905":
                return pd.DataFrame({"成分券代码": ["600036"]})
            return pd.DataFrame({"成分券代码": []})

        def _cons(symbol: str) -> pd.DataFrame:
            if symbol == "399006":
                return pd.DataFrame(
                    {"品种代码": ["600519", "300750", "ABC123"]}
                )
            if symbol == "000688":
                return pd.DataFrame({"品种代码": ["688256"]})
            return pd.DataFrame({"品种代码": []})

        monkeypatch.setattr(ak, "index_stock_cons_csindex", _csindex)
        monkeypatch.setattr(ak, "index_stock_cons", _cons)

        codes = bf.collect_universe(limit=100)
        # 期望：去重 (600519 只一次) + 过滤非法 (ABC123 丢掉)
        assert codes == ["600519", "000001", "300750", "688256", "600036"]

    def test_respects_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import akshare as ak

        monkeypatch.setattr(
            ak, "index_stock_cons_csindex",
            lambda symbol: pd.DataFrame(
                {"成分券代码": [f"60000{i}" if i < 10 else f"6000{i}" for i in range(20)]}
            ),
        )
        monkeypatch.setattr(
            ak, "index_stock_cons",
            lambda symbol: pd.DataFrame({"品种代码": []}),
        )
        codes = bf.collect_universe(limit=5)
        assert len(codes) == 5
