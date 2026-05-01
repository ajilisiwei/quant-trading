"""ATR 与 ATR 止损/止盈测算的单元测试."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from signals.atr import (
    DEFAULT_ATR_PERIOD,
    DEFAULT_SL_MULT,
    DEFAULT_TP_MULT,
    AtrStops,
    compute_atr,
    compute_atr_stops,
)


def _build_df(rows: list[tuple[float, float, float]]) -> pd.DataFrame:
    """生成 high/low/close DataFrame."""
    return pd.DataFrame(rows, columns=["high", "low", "close"])


class TestComputeAtr:
    def test_constant_range_atr_equals_range(self) -> None:
        # 收盘价不变，每根 bar 的 high-low = 1，ATR 必然为 1
        rows = [(11.0, 10.0, 10.5)] * 30
        df = _build_df(rows)
        atr = compute_atr(df, period=14)
        assert atr is not None
        assert math.isclose(atr, 1.0, abs_tol=1e-9)

    def test_returns_none_when_data_too_short(self) -> None:
        rows = [(11.0, 10.0, 10.5)] * 5
        df = _build_df(rows)
        assert compute_atr(df, period=14) is None

    def test_returns_none_when_columns_missing(self) -> None:
        df = pd.DataFrame({"close": [10.0] * 30})
        assert compute_atr(df) is None

    def test_returns_none_for_invalid_period(self) -> None:
        df = _build_df([(11.0, 10.0, 10.5)] * 30)
        assert compute_atr(df, period=0) is None
        assert compute_atr(df, period=-1) is None

    def test_uses_gap_in_true_range(self) -> None:
        # 第二根 bar 出现向上跳空，TR 应包含 |high - prev_close|
        # 而不仅是当根 high-low
        rows = [(10.0, 9.0, 9.5)] * 20  # 稳定段
        rows.append((15.0, 14.0, 14.5))  # 大跳空
        df = _build_df(rows)
        atr = compute_atr(df, period=14)
        assert atr is not None
        # 跳空那根的 TR ≈ high(15) - prev_close(9.5) = 5.5
        # 平滑后 ATR 应明显高于 1.0（稳定段的 high-low）
        assert atr > 1.0

    def test_handles_dataframe_index_independent(self) -> None:
        # 输入用 DatetimeIndex，应不影响计算
        idx = pd.date_range("2026-01-01", periods=30, freq="D")
        df = pd.DataFrame(
            {"high": [11.0] * 30, "low": [10.0] * 30, "close": [10.5] * 30},
            index=idx,
        )
        atr = compute_atr(df, period=14)
        assert atr is not None
        assert math.isclose(atr, 1.0, abs_tol=1e-9)

    def test_uses_default_period(self) -> None:
        assert DEFAULT_ATR_PERIOD == 14
        rows = [(11.0, 10.0, 10.5)] * 30
        df = _build_df(rows)
        atr_default = compute_atr(df)
        atr_explicit = compute_atr(df, period=14)
        assert atr_default == atr_explicit

    def test_realistic_random_walk_atr_positive(self) -> None:
        rng = np.random.default_rng(42)
        closes = 100 + np.cumsum(rng.normal(0, 1, 60))
        highs = closes + rng.uniform(0.5, 1.5, 60)
        lows = closes - rng.uniform(0.5, 1.5, 60)
        df = pd.DataFrame({"high": highs, "low": lows, "close": closes})
        atr = compute_atr(df)
        assert atr is not None
        assert atr > 0


class TestComputeAtrStops:
    def test_default_multipliers_apply(self) -> None:
        stops = compute_atr_stops(entry_price=100.0, atr=2.0)
        assert stops is not None
        # SL = 100 - 2*2 = 96, TP = 100 + 3*2 = 106
        assert stops.stop_loss == 96.0
        assert stops.take_profit == 106.0
        assert stops.atr == 2.0

    def test_custom_multipliers(self) -> None:
        stops = compute_atr_stops(
            entry_price=50.0, atr=1.0, sl_mult=1.5, tp_mult=4.0
        )
        assert stops is not None
        assert stops.stop_loss == 48.5
        assert stops.take_profit == 54.0

    def test_returns_none_for_non_positive_inputs(self) -> None:
        assert compute_atr_stops(0.0, 1.0) is None
        assert compute_atr_stops(10.0, 0.0) is None
        assert compute_atr_stops(-1.0, 1.0) is None
        assert compute_atr_stops(10.0, -1.0) is None

    def test_returns_none_when_stop_loss_non_positive(self) -> None:
        # 入场价 1.0 + ATR 2.0 + sl_mult=2.0 → SL = -3 → 拒绝
        stops = compute_atr_stops(entry_price=1.0, atr=2.0, sl_mult=2.0)
        assert stops is None

    def test_rounds_prices_to_two_decimals(self) -> None:
        stops = compute_atr_stops(entry_price=22.6437, atr=0.7853)
        assert stops is not None
        assert stops.stop_loss == round(22.6437 - 2.0 * 0.7853, 2)
        assert stops.take_profit == round(22.6437 + 3.0 * 0.7853, 2)

    def test_default_constants_match_expectations(self) -> None:
        # 防止默认常量被无意修改影响 RR 比例
        assert DEFAULT_SL_MULT == 2.0
        assert DEFAULT_TP_MULT == 3.0

    def test_risk_reward_ratio_is_one_point_five(self) -> None:
        stops = compute_atr_stops(entry_price=100.0, atr=1.0)
        assert stops is not None
        risk = 100.0 - stops.stop_loss
        reward = stops.take_profit - 100.0
        assert pytest.approx(reward / risk, rel=1e-6) == 1.5

    def test_returned_dataclass_is_frozen(self) -> None:
        stops = compute_atr_stops(entry_price=100.0, atr=2.0)
        assert isinstance(stops, AtrStops)
        with pytest.raises(Exception):
            stops.stop_loss = 0.0  # type: ignore[misc]
