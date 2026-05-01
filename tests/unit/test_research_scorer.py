"""research.scorer 单元测试 — 综合分 + 信号 + 理由 / 风险."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research.scorer import DEFAULT_WEIGHTS, score_dataframe

pytestmark = pytest.mark.unit


def _df_uptrend(n: int = 80) -> pd.DataFrame:
    closes = np.array([10.0 + 0.15 * i for i in range(n)])
    return pd.DataFrame(
        {
            "high": closes * 1.01,
            "low": closes * 0.99,
            "close": closes,
            "volume": np.full(n, 1_000_000.0),
        },
        index=pd.date_range("2026-01-02", periods=n, freq="B"),
    )


def _df_downtrend(n: int = 80) -> pd.DataFrame:
    closes = np.array([20.0 - 0.15 * i for i in range(n)])
    return pd.DataFrame(
        {
            "high": closes * 1.01,
            "low": closes * 0.99,
            "close": closes,
            "volume": np.full(n, 1_000_000.0),
        },
        index=pd.date_range("2026-01-02", periods=n, freq="B"),
    )


def _df_flat(n: int = 80) -> pd.DataFrame:
    arr = np.full(n, 10.0)
    return pd.DataFrame(
        {
            "high": arr * 1.01,
            "low": arr * 0.99,
            "close": arr,
            "volume": np.full(n, 1_000_000.0),
        },
        index=pd.date_range("2026-01-02", periods=n, freq="B"),
    )


class TestWeights:
    def test_default_weights_sum_to_100(self) -> None:
        assert abs(sum(DEFAULT_WEIGHTS.values()) - 100.0) < 1e-6

    def test_invalid_weights_raise(self) -> None:
        with pytest.raises(ValueError, match="必须求和为 100"):
            score_dataframe(
                _df_uptrend(), code="X", weights={"trend": 50.0, "momentum": 30.0}
            )


class TestScore:
    def test_uptrend_high_score(self) -> None:
        out = score_dataframe(_df_uptrend(), code="A")
        assert out is not None
        assert out.score >= 60
        assert out.signal in ("STRONG_BUY", "BUY", "HOLD")
        assert any("均线" in r or "多头" in r for r in out.reasons)

    def test_downtrend_low_score(self) -> None:
        out = score_dataframe(_df_downtrend(), code="B")
        assert out is not None
        assert out.score < 50
        assert out.signal in ("WAIT", "SELL", "STRONG_SELL", "HOLD")

    def test_flat_neutral(self) -> None:
        out = score_dataframe(_df_flat(), code="C")
        assert out is not None
        # 平稳序列 MA 胶着 → 不该是极端信号
        assert out.signal in ("HOLD", "WAIT")

    def test_returns_none_for_short_data(self) -> None:
        df = _df_uptrend(20)
        assert score_dataframe(df, code="X") is None

    def test_subscores_in_range(self) -> None:
        out = score_dataframe(_df_uptrend(), code="A")
        assert out is not None
        for k, v in out.sub_scores.items():
            assert 0 <= v <= 100, f"{k}={v}"

    def test_strong_buy_requires_strong_trend(self) -> None:
        # 即使 score 很高，trend < 80 也不应该 STRONG_BUY
        out = score_dataframe(_df_uptrend(), code="A")
        assert out is not None
        if out.signal == "STRONG_BUY":
            assert out.sub_scores["trend"] >= 80


class TestReasonsAndRisks:
    def test_uptrend_emits_reasons(self) -> None:
        out = score_dataframe(_df_uptrend(), code="A")
        assert out is not None
        assert len(out.reasons) >= 1

    def test_downtrend_emits_risks(self) -> None:
        out = score_dataframe(_df_downtrend(), code="B")
        assert out is not None
        assert len(out.risks) >= 1
