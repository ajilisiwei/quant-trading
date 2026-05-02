"""research.scanner 单元测试 — 批量扫描 + 排序 + 错误隔离."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research.scanner import scan_codes

pytestmark = pytest.mark.unit


def _make_df(n: int = 80, trend: float = 0.15) -> pd.DataFrame:
    closes = np.array([10.0 + trend * i for i in range(n)])
    return pd.DataFrame(
        {
            "high": closes * 1.01,
            "low": closes * 0.99,
            "close": closes,
            "volume": np.full(n, 1_000_000.0),
        },
        index=pd.date_range("2026-01-02", periods=n, freq="B"),
    )


class TestScanCodes:
    def test_returns_one_row_per_input(self) -> None:
        rows = scan_codes(
            [("A", "Stock A"), ("B", "Stock B")],
            df_loader=lambda code, days: _make_df(),
        )
        assert len(rows) == 2

    def test_sorts_by_score_desc(self) -> None:
        # A 上行（分数高），B 下行（分数低）
        rows = scan_codes(
            [("A", "Up"), ("B", "Down")],
            df_loader=lambda code, days: _make_df(trend=0.15 if code == "A" else -0.15),
        )
        assert rows[0].code == "A"
        assert rows[1].code == "B"

    def test_failed_loader_isolated(self) -> None:
        def loader(code: str, days: int):
            if code == "BAD":
                raise RuntimeError("network down")
            return _make_df()

        rows = scan_codes(
            [("A", "ok"), ("BAD", "fail"), ("C", "ok")], df_loader=loader
        )
        ok_codes = {r.code for r in rows if r.ok}
        assert ok_codes == {"A", "C"}
        bad = next(r for r in rows if r.code == "BAD")
        assert not bad.ok
        assert "network" in bad.error

    def test_min_score_filter(self) -> None:
        rows = scan_codes(
            [("UP", "Up"), ("DN", "Down")],
            df_loader=lambda code, days: _make_df(
                trend=0.15 if code == "UP" else -0.15
            ),
            min_score=60.0,
        )
        # 下行的应被过滤
        assert {r.code for r in rows if r.ok} == {"UP"}

    def test_only_signals_filter(self) -> None:
        rows = scan_codes(
            [("UP", "Up"), ("DN", "Down")],
            df_loader=lambda code, days: _make_df(
                trend=0.15 if code == "UP" else -0.15
            ),
            only_signals=("BUY", "STRONG_BUY"),
        )
        # 下行的不可能是 BUY
        assert all(r.score and r.score.signal in ("BUY", "STRONG_BUY") for r in rows if r.ok)

    def test_progress_callback_called(self) -> None:
        calls = []
        scan_codes(
            [("A", ""), ("B", ""), ("C", "")],
            df_loader=lambda code, days: _make_df(),
            progress_cb=lambda i, total, code: calls.append((i, total, code)),
        )
        assert len(calls) == 3
        assert calls[-1] == (3, 3, "C")

    def test_progress_callback_failure_swallowed(self) -> None:
        # progress_cb 抛错不应阻断扫描
        def cb(*args):
            raise RuntimeError("cb error")

        rows = scan_codes(
            [("A", "")],
            df_loader=lambda code, days: _make_df(),
            progress_cb=cb,
        )
        assert len(rows) == 1
        assert rows[0].ok


class TestPlaybooks:
    def test_list_returns_eleven(self) -> None:
        from research.playbooks import list_playbooks

        items = list_playbooks()
        assert len(items) == 11
        ids = {p.id for p in items}
        # 关键剧本必须存在
        for required in (
            "bull_trend",
            "ma_golden_cross",
            "shrink_pullback",
            "volume_breakout",
        ):
            assert required in ids

    def test_get_by_id(self) -> None:
        from research.playbooks import get_playbook

        p = get_playbook("bull_trend")
        assert p is not None
        assert p.name == "多头趋势跟随"
        assert p.backtest_id == "sma_cross"

    def test_unknown_id_returns_none(self) -> None:
        from research.playbooks import get_playbook

        assert get_playbook("xxx") is None

    def test_all_tuple_fields_are_real_tuples(self) -> None:
        """回归 BUG：曾把 ``risks=("xx")`` 写成单元素伪元组（实际是 str），
        前端 .map() 立即报 TypeError。__post_init__ 应在构造期就抛错。"""
        from research.playbooks import list_playbooks

        for p in list_playbooks():
            for field_name in ("entry_signals", "exit_signals", "risks"):
                v = getattr(p, field_name)
                assert isinstance(v, tuple), (
                    f"{p.id}.{field_name} expected tuple, got {type(v).__name__}"
                )
                # 元素都应是 str
                for el in v:
                    assert isinstance(el, str)

    def test_dataclass_rejects_str_for_risks(self) -> None:
        """直接构造一个伪元组 → 必须立刻 TypeError."""
        from research.playbooks import Playbook

        with pytest.raises(TypeError, match="必须是 tuple"):
            Playbook(
                id="bad",
                name="bad",
                regime="x",
                summary="x",
                entry_signals=("a",),
                exit_signals=("b",),
                position_sizing="x",
                risks="错的",  # type: ignore[arg-type]
            )

    def test_to_dict_emits_lists(self) -> None:
        """asdict 序列化后元组转 list，便于 JSON 直出 + 前端 .map()."""
        from research.playbooks import list_playbooks

        for p in list_playbooks():
            d = p.to_dict()
            for k in ("entry_signals", "exit_signals", "risks"):
                assert isinstance(d[k], list), f"{p.id}.{k} 应序列化为 list"
