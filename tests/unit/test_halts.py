"""data.halts 单元测试 (无网络).

通过 mock ``ak.stock_tfp_em`` 验证：拉取 / 缓存 / 判定 / 清理 / 优雅降级。
"""

from __future__ import annotations

import sys
import types
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from data import halts


pytestmark = pytest.mark.unit


# ---------- fixtures ----------


@pytest.fixture
def isolated_halts_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把 ``HALTS_DIR`` 重定向到临时目录，避免污染真实缓存；同时清空 LRU。"""
    target = tmp_path / "halts"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(halts, "HALTS_DIR", target)
    halts._is_halted_cached.cache_clear()
    yield target
    halts._is_halted_cached.cache_clear()


@pytest.fixture
def fake_akshare(monkeypatch: pytest.MonkeyPatch):
    """注入一个假的 ``akshare`` 模块，使 ``import akshare as ak`` 命中 mock。

    返回 ``set_response`` 回调，用于按测试改变行为 (返回值或异常)。
    """
    fake_mod = types.ModuleType("akshare")
    state: dict[str, object] = {"response": None, "raise": None, "calls": []}

    def _tfp_em(date: str):  # noqa: A002
        state["calls"].append(date)
        if state["raise"] is not None:
            raise state["raise"]
        return state["response"]

    fake_mod.stock_tfp_em = _tfp_em
    monkeypatch.setitem(sys.modules, "akshare", fake_mod)

    def set_response(
        df: pd.DataFrame | None = None, exc: Exception | None = None
    ) -> None:
        state["response"] = df
        state["raise"] = exc

    set_response.calls = state["calls"]  # type: ignore[attr-defined]
    return set_response


def _sample_raw_df() -> pd.DataFrame:
    """模拟 AKShare ``stock_tfp_em`` 返回的中文列 DataFrame."""
    return pd.DataFrame(
        {
            "代码": ["600519", "000001", "300750"],
            "名称": ["贵州茅台", "平安银行", "宁德时代"],
            "停牌原因": ["重大事项", "资产重组", "停牌核查"],
            "停牌时间": ["2026-05-02", "2026-05-02", "2026-05-02"],
            "预计复牌时间": ["2026-05-05", None, "2026-05-06"],
        }
    )


# ---------- cache_path ----------


class TestCachePath:
    def test_path_format(self, isolated_halts_dir: Path) -> None:
        p = halts.cache_path(date(2026, 5, 2))
        assert p.name == "2026-05-02.parquet"
        assert p.parent == isolated_halts_dir


# ---------- fetch_halts ----------


class TestFetchHalts:
    def test_returns_normalized_columns(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        out = halts.fetch_halts(date(2026, 5, 2))
        assert list(out.columns) == [
            "code",
            "name",
            "halt_reason",
            "since_date",
            "expected_resume",
        ]
        assert len(out) == 3
        assert set(out["code"]) == {"600519", "000001", "300750"}

    def test_pads_short_codes(self, isolated_halts_dir: Path, fake_akshare) -> None:
        # 模拟某些版本返回 int 类型的代码（会丢前导 0）
        fake_akshare(
            df=pd.DataFrame(
                {
                    "代码": [1, 600519],  # 平安银行被解析成 int
                    "名称": ["平安银行", "贵州茅台"],
                }
            )
        )
        out = halts.fetch_halts(date(2026, 5, 2))
        assert "000001" in set(out["code"])
        assert "600519" in set(out["code"])

    def test_fills_missing_columns_with_none(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        # AKShare 可能少返回 expected_resume 列
        fake_akshare(
            df=pd.DataFrame(
                {
                    "代码": ["600000"],
                    "名称": ["浦发银行"],
                    "停牌原因": ["重大事项"],
                }
            )
        )
        out = halts.fetch_halts(date(2026, 5, 2))
        assert out.loc[0, "expected_resume"] is None
        assert out.loc[0, "since_date"] is None

    def test_returns_empty_on_akshare_exception(
        self, isolated_halts_dir: Path, fake_akshare, caplog: pytest.LogCaptureFixture
    ) -> None:
        fake_akshare(exc=RuntimeError("network down"))
        with caplog.at_level("WARNING"):
            out = halts.fetch_halts(date(2026, 5, 2))
        assert out.empty
        assert any("拉取失败" in r.message for r in caplog.records)

    def test_returns_empty_on_none_response(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=None)
        out = halts.fetch_halts(date(2026, 5, 2))
        assert out.empty
        assert list(out.columns) == [
            "code",
            "name",
            "halt_reason",
            "since_date",
            "expected_resume",
        ]

    def test_returns_empty_on_empty_response(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=pd.DataFrame())
        out = halts.fetch_halts(date(2026, 5, 2))
        assert out.empty


# ---------- _call_akshare_halts: H7 API 升级兼容 ----------


class TestCallAkshareHalts:
    """覆盖 akshare 多版本签名兼容逻辑（H7）."""

    def test_prefers_tfp_em_with_date_kwarg(
        self, isolated_halts_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """正常路径：tfp_em(date=...) 被调用，返回值原样转发。"""
        fake_mod = types.ModuleType("akshare")
        calls: list[str] = []

        def tfp_em(date: str) -> pd.DataFrame:  # noqa: A002
            calls.append(date)
            return _sample_raw_df()

        fake_mod.stock_tfp_em = tfp_em
        monkeypatch.setitem(sys.modules, "akshare", fake_mod)

        out = halts.fetch_halts(date(2026, 5, 7))
        assert calls == ["20260507"]
        assert len(out) == 3

    def test_falls_back_to_legacy_stop_em_with_date(
        self, isolated_halts_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """没有 tfp_em → 试老 stop_em(date=...)（极老 akshare 版本兼容）."""
        fake_mod = types.ModuleType("akshare")
        calls: list[str] = []

        def stop_em(date: str) -> pd.DataFrame:  # noqa: A002
            calls.append(date)
            return _sample_raw_df()

        fake_mod.stock_zh_a_stop_em = stop_em
        # 不挂 stock_tfp_em，让代码走 fallback 分支
        monkeypatch.setitem(sys.modules, "akshare", fake_mod)

        out = halts.fetch_halts(date(2026, 5, 7))
        assert calls == ["20260507"]
        assert len(out) == 3

    def test_returns_empty_when_legacy_stop_em_lost_date_param(
        self,
        isolated_halts_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """关键回归场景：新版 stock_zh_a_stop_em() 无 date 参数 → 不再误用，返回空。

        重现原 bug：``unexpected keyword argument 'date'``，导致上游 KeyError。
        """
        fake_mod = types.ModuleType("akshare")

        # 模拟新版签名 stock_zh_a_stop_em()，传 date= 会抛 TypeError
        def stop_em() -> pd.DataFrame:
            return _sample_raw_df()

        fake_mod.stock_zh_a_stop_em = stop_em
        # 同样不挂 stock_tfp_em
        monkeypatch.setitem(sys.modules, "akshare", fake_mod)

        with caplog.at_level("INFO"):
            out = halts.fetch_halts(date(2026, 5, 7))

        # 不抛异常 + 返回空 DataFrame + 有 schema
        assert out.empty
        assert list(out.columns) == [
            "code", "name", "halt_reason", "since_date", "expected_resume",
        ]

    def test_returns_empty_when_no_akshare_endpoint_available(
        self,
        isolated_halts_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """两个 endpoint 都缺：依然不崩，返回空 frame。"""
        fake_mod = types.ModuleType("akshare")
        monkeypatch.setitem(sys.modules, "akshare", fake_mod)

        out = halts.fetch_halts(date(2026, 5, 7))
        assert out.empty

    def test_network_error_in_tfp_em_returns_empty(
        self,
        isolated_halts_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """tfp_em 触发 RemoteDisconnected → 上游照常拿空 set, 不阻断业务."""
        from http.client import RemoteDisconnected

        fake_mod = types.ModuleType("akshare")

        def tfp_em(date: str):  # noqa: A002, ARG001
            raise RemoteDisconnected("server closed")

        fake_mod.stock_tfp_em = tfp_em
        monkeypatch.setitem(sys.modules, "akshare", fake_mod)

        out = halts.fetch_halts(date(2026, 5, 7))
        assert out.empty
        # 列表化代码也应该是空 set，不抛 KeyError
        halts._save_cache(date(2026, 5, 7), out)
        assert halts.list_halted_codes(date(2026, 5, 7)) == set()


# ---------- load_halts ----------


class TestLoadHalts:
    def test_auto_fetch_on_missing_cache(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        out = halts.load_halts(date(2026, 5, 2))
        assert len(out) == 3
        # 文件已落盘
        assert halts.cache_path(date(2026, 5, 2)).exists()

    def test_reads_from_cache_on_second_call(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        halts.load_halts(date(2026, 5, 2))
        # 第二次调用不应该再 hit AKShare
        with patch.object(halts, "fetch_halts") as mocked:
            out2 = halts.load_halts(date(2026, 5, 2))
            mocked.assert_not_called()
        assert len(out2) == 3

    def test_refresh_forces_refetch(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        halts.load_halts(date(2026, 5, 2))
        # refresh=True 应当再次调用 fetch_halts
        with patch.object(halts, "fetch_halts", return_value=halts._empty_frame()) as mocked:
            out2 = halts.load_halts(date(2026, 5, 2), refresh=True)
            mocked.assert_called_once_with(date(2026, 5, 2))
        assert out2.empty

    def test_writes_empty_frame_when_no_halts(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=pd.DataFrame())
        out = halts.load_halts(date(2026, 5, 2))
        assert out.empty
        # 即使为空也要落盘，用于区分「未拉取」与「拉过没停牌」
        assert halts.cache_path(date(2026, 5, 2)).exists()


# ---------- is_halted ----------


class TestIsHalted:
    def test_true_when_code_in_cache(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        halts.load_halts(date(2026, 5, 2))
        assert halts.is_halted("600519", date(2026, 5, 2)) is True

    def test_false_when_code_not_in_cache(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        halts.load_halts(date(2026, 5, 2))
        assert halts.is_halted("999999", date(2026, 5, 2)) is False

    def test_false_with_warning_when_cache_missing(
        self, isolated_halts_dir: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("WARNING"):
            assert halts.is_halted("600519", date(2026, 5, 2)) is False
        assert any("缓存缺失" in r.message for r in caplog.records)

    def test_short_code_padded(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        halts.load_halts(date(2026, 5, 2))
        # 调用方传入 "1" 应自动 zfill 成 "000001"
        assert halts.is_halted("1", date(2026, 5, 2)) is True

    def test_empty_cache_returns_false(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=pd.DataFrame())
        halts.load_halts(date(2026, 5, 2))  # 写入空缓存
        assert halts.is_halted("600519", date(2026, 5, 2)) is False


# ---------- list_halted_codes ----------


class TestListHaltedCodes:
    def test_returns_set_of_codes(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        halts.load_halts(date(2026, 5, 2))
        codes = halts.list_halted_codes(date(2026, 5, 2))
        assert codes == {"600519", "000001", "300750"}

    def test_empty_set_when_no_cache(self, isolated_halts_dir: Path) -> None:
        assert halts.list_halted_codes(date(2026, 5, 2)) == set()

    def test_empty_set_when_cache_empty(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=pd.DataFrame())
        halts.load_halts(date(2026, 5, 2))
        assert halts.list_halted_codes(date(2026, 5, 2)) == set()


# ---------- clear_cache ----------


class TestClearCache:
    def test_removes_all_when_before_none(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        halts.load_halts(date(2026, 5, 1))
        halts.load_halts(date(2026, 5, 2))
        removed = halts.clear_cache()
        assert removed == 2
        assert not halts.cache_path(date(2026, 5, 1)).exists()
        assert not halts.cache_path(date(2026, 5, 2)).exists()

    def test_removes_only_before_threshold(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        halts.load_halts(date(2026, 5, 1))
        halts.load_halts(date(2026, 5, 2))
        halts.load_halts(date(2026, 5, 3))
        removed = halts.clear_cache(before=date(2026, 5, 3))
        assert removed == 2
        assert halts.cache_path(date(2026, 5, 3)).exists()
        assert not halts.cache_path(date(2026, 5, 1)).exists()

    def test_returns_zero_when_dir_missing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(halts, "HALTS_DIR", tmp_path / "missing")
        assert halts.clear_cache() == 0

    def test_skips_non_date_files(
        self, isolated_halts_dir: Path, fake_akshare
    ) -> None:
        fake_akshare(df=_sample_raw_df())
        halts.load_halts(date(2026, 5, 2))
        # 创建非日期命名的 parquet（防御性）
        (isolated_halts_dir / "garbage.parquet").write_bytes(b"x")
        removed = halts.clear_cache()
        # 仅删除 1 个合法日期文件
        assert removed == 1
        assert (isolated_halts_dir / "garbage.parquet").exists()


# ---------- 防御性：损坏缓存 ----------


class TestCorruptCache:
    def test_corrupt_parquet_returns_false_and_warns(
        self, isolated_halts_dir: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        # 写入一个非 parquet 文件
        bad_path = halts.cache_path(date(2026, 5, 2))
        bad_path.write_bytes(b"not a parquet")
        with caplog.at_level("WARNING"):
            result = halts.is_halted("600519", date(2026, 5, 2))
        assert result is False
        assert any("读取停牌缓存失败" in r.message for r in caplog.records)
