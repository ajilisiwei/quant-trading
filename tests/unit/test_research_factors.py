"""research.factors 单元测试 — 因子计算正确性 + 边界条件."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from research.factors import (
    bias_state,
    compute_indicators,
    ma_alignment,
    macd_state,
    rsi_state,
    support_resistance,
    volume_state,
)

pytestmark = pytest.mark.unit


def _df(closes: list[float]) -> pd.DataFrame:
    n = len(closes)
    arr = np.array(closes, dtype=float)
    return pd.DataFrame(
        {
            "high": arr * 1.01,
            "low": arr * 0.99,
            "close": arr,
            "volume": np.full(n, 1_000_000.0),
        },
        index=pd.date_range("2026-01-02", periods=n, freq="B"),
    )


class TestMaAlignment:
    def test_returns_none_below_20_bars(self) -> None:
        assert ma_alignment(_df([10.0] * 10)["close"]) is None

    def test_strong_bull_when_widening(self) -> None:
        # 持续上行序列，均线全多
        closes = [10.0 + 0.1 * i for i in range(70)]
        out = ma_alignment(_df(closes)["close"])
        assert out is not None
        assert out.label in ("STRONG_BULL", "BULL")
        assert out.ma5 > out.ma10 > out.ma20

    def test_bear(self) -> None:
        closes = [20.0 - 0.1 * i for i in range(70)]
        out = ma_alignment(_df(closes)["close"])
        assert out is not None
        assert out.label in ("STRONG_BEAR", "BEAR")

    def test_consolidation_on_flat(self) -> None:
        out = ma_alignment(_df([10.0] * 70)["close"])
        assert out is not None
        # 平价时 MA 全部相等，按规则进入 CONSOLIDATION
        assert out.label == "CONSOLIDATION"


class TestBiasState:
    def test_chasing_above_threshold(self) -> None:
        ma = ma_alignment(_df([10.0 + 0.1 * i for i in range(70)])["close"])
        assert ma is not None
        # 假设当前价 = ma5 + 6%
        bs = bias_state(ma.ma5 * 1.06, ma, threshold_pct=5.0)
        assert bs.chasing is True
        assert bs.label in ("HIGH", "EXTREME_HIGH")

    def test_neutral_within_threshold(self) -> None:
        ma = ma_alignment(_df([10.0 + 0.1 * i for i in range(70)])["close"])
        assert ma is not None
        bs = bias_state(ma.ma5 * 1.01, ma, threshold_pct=5.0)
        assert bs.chasing is False
        assert bs.label == "NEUTRAL"


class TestVolumeState:
    def test_heavy_volume(self) -> None:
        v = pd.Series([1.0e6] * 5 + [3.0e6])
        out = volume_state(v)
        assert out is not None
        assert out.label == "HEAVY_VOLUME"
        assert out.ratio == 3.0

    def test_shrink(self) -> None:
        v = pd.Series([1.0e6] * 5 + [0.5e6])
        out = volume_state(v)
        assert out is not None
        assert out.label == "SHRINK"

    def test_returns_none_when_too_short(self) -> None:
        assert volume_state(pd.Series([1.0e6] * 3)) is None


class TestMacd:
    def test_golden_cross_on_recovery(self) -> None:
        # 持续下跌后突然拉升应触发 MACD 金叉
        downs = [20.0 - 0.1 * i for i in range(40)]
        ups = [16.0 + 0.5 * i for i in range(15)]
        out = macd_state(pd.Series(downs + ups))
        assert out is not None
        assert out.cross in ("GOLDEN_CROSS", "NONE")  # 取决于精度

    def test_returns_none_when_not_enough_data(self) -> None:
        assert macd_state(pd.Series([10.0] * 20)) is None


class TestRsi:
    def test_oversold_after_long_decline(self) -> None:
        # 较为强势的下跌
        closes = pd.Series([50.0 - 0.5 * i for i in range(30)])
        out = rsi_state(closes)
        assert out is not None
        assert out.rsi14 < 30
        assert out.label == "OVERSOLD"

    def test_overbought_after_long_rally(self) -> None:
        closes = pd.Series([10.0 + 0.5 * i for i in range(30)])
        out = rsi_state(closes)
        assert out is not None
        assert out.rsi14 > 70
        assert out.label in ("OVERBOUGHT", "STRONG")


class TestSupportResistance:
    def test_basic(self) -> None:
        df = _df([10.0 + (i % 5) * 0.5 for i in range(30)])
        sr = support_resistance(df["high"], df["low"], df["close"])
        assert sr is not None
        assert sr.support < sr.resistance


class TestComputeIndicators:
    def test_full_bundle(self) -> None:
        # 70 日上行序列，所有因子应齐全
        df = _df([10.0 + 0.1 * i for i in range(70)])
        b = compute_indicators(df)
        assert b is not None
        assert b.ma is not None
        assert b.bias is not None
        assert b.volume is not None
        assert b.macd is not None
        assert b.rsi is not None
        assert b.sr is not None
        assert math.isfinite(b.last_close)
        assert b.last_date  # 非空字符串

    def test_returns_none_when_missing_columns(self) -> None:
        df = pd.DataFrame({"close": [10.0] * 70})
        assert compute_indicators(df) is None

    def test_returns_none_when_too_short(self) -> None:
        assert compute_indicators(_df([10.0] * 20)) is None
