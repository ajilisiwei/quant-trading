"""tests/unit/test_analyze_backtest.py · 历史同场景命中率（M3）."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from llm.qa.analyze_backtest import (
    HistoricalEvidence,
    build_fingerprint,
    compute_evidence_from_df,
)

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# Helpers
# ---------------------------------------------------------------------- #
def _make_df(closes: list[float], volumes: list[float] | None = None) -> pd.DataFrame:
    """构造测试用 daily DataFrame."""
    n = len(closes)
    if volumes is None:
        volumes = [1_000_000.0] * n
    dates = pd.date_range("2024-01-01", periods=n, freq="D")
    return pd.DataFrame(
        {
            "date": dates,
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": volumes,
        }
    )


# ---------------------------------------------------------------------- #
# build_fingerprint
# ---------------------------------------------------------------------- #
class TestBuildFingerprint:
    def test_returns_keys_on_sufficient_data(self):
        # 30 根稳定上行 bar → 多头排列
        closes = [10 + i * 0.1 for i in range(40)]
        fp = build_fingerprint(_make_df(closes))
        assert fp is not None
        assert "rsi14" in fp
        assert "ma_align" in fp
        assert "vol_ratio" in fp
        assert "bias5" in fp
        # 单调上升 → MA5 > MA10 > MA20
        assert fp["ma_align"] == 1
        assert 0 <= fp["rsi14"] <= 100

    def test_bearish_alignment(self):
        closes = [40 - i * 0.1 for i in range(40)]
        fp = build_fingerprint(_make_df(closes))
        assert fp is not None
        assert fp["ma_align"] == -1

    def test_returns_none_when_data_too_short(self):
        assert build_fingerprint(_make_df([10.0] * 10)) is None
        assert build_fingerprint(pd.DataFrame()) is None


# ---------------------------------------------------------------------- #
# compute_evidence_from_df
# ---------------------------------------------------------------------- #
class TestComputeEvidenceFromDf:
    def test_returns_none_for_hold_observe(self):
        df = _make_df([10 + i * 0.1 for i in range(60)])
        fp = build_fingerprint(df)
        assert fp is not None
        assert compute_evidence_from_df(df, "持有", fp) is None
        assert compute_evidence_from_df(df, "观望", fp) is None

    def test_returns_none_when_samples_below_min(self):
        # 只有 30 个 bar，匹配窗口太小，样本不足
        df = _make_df([10 + i * 0.1 for i in range(30)])
        fp = build_fingerprint(df)
        assert fp is not None
        # min_samples = 100 强行触发样本不足
        ev = compute_evidence_from_df(
            df, "买入", fp, n_days=5, min_samples=100,
        )
        assert ev is None

    def test_bullish_trend_buy_hits_at_high_rate(self):
        # 100 根强单调上行 bar：买入操作几乎 100% 命中
        closes = [10 + i * 0.05 for i in range(150)]
        df = _make_df(closes)
        fp = build_fingerprint(df)
        assert fp is not None
        ev = compute_evidence_from_df(df, "买入", fp, n_days=5, min_samples=5)
        assert ev is not None
        assert isinstance(ev, HistoricalEvidence)
        assert ev.operation == "买入"
        assert ev.sample_count >= 5
        # 单调上行 → T+5 收盘 > 当日收盘，命中率 100%
        assert ev.hit_rate == pytest.approx(1.0, abs=1e-6)
        assert ev.avg_return_pct > 0
        assert ev.median_return_pct > 0
        assert ev.n_days == 5
        assert ev.horizon_label == "T+5"

    def test_bearish_trend_sell_hits_at_high_rate(self):
        # 单调下行：卖出操作高命中
        closes = [40 - i * 0.05 for i in range(150)]
        df = _make_df(closes)
        fp = build_fingerprint(df)
        assert fp is not None
        ev = compute_evidence_from_df(df, "卖出", fp, n_days=5, min_samples=5)
        assert ev is not None
        assert ev.hit_rate == pytest.approx(1.0, abs=1e-6)
        assert ev.avg_return_pct < 0  # T+5 收盘更低 → 负收益

    def test_bullish_trend_sell_misses(self):
        """单调上行：卖出操作命中率应为 0%（方向相反）."""
        closes = [10 + i * 0.05 for i in range(150)]
        df = _make_df(closes)
        fp = build_fingerprint(df)
        assert fp is not None
        ev = compute_evidence_from_df(df, "卖出", fp, n_days=5, min_samples=5)
        assert ev is not None
        # 卖出但价格在涨 → 命中率 0
        assert ev.hit_rate == pytest.approx(0.0, abs=1e-6)

    def test_n_days_horizon_label(self):
        closes = [10 + i * 0.05 for i in range(150)]
        df = _make_df(closes)
        fp = build_fingerprint(df)
        assert fp is not None
        ev = compute_evidence_from_df(
            df, "买入", fp, n_days=10, min_samples=5,
        )
        assert ev is not None
        assert ev.n_days == 10
        assert ev.horizon_label == "T+10"

    def test_returns_none_when_fingerprint_missing(self):
        df = _make_df([10 + i * 0.05 for i in range(60)])
        assert compute_evidence_from_df(df, "买入", {}) is None
        assert compute_evidence_from_df(df, "买入", None) is None  # type: ignore[arg-type]

    def test_returns_none_when_df_too_short(self):
        # n_days + 25 = 30, 给 25 行 → 不够
        df = _make_df([10 + i * 0.05 for i in range(25)])
        fp = {
            "rsi14": 50.0, "ma_align": 1, "vol_ratio": 1.0, "bias5": 0.0,
        }
        assert compute_evidence_from_df(df, "买入", fp, n_days=5) is None

    def test_fuzzy_matching_includes_nearby_rsi(self):
        """RSI ±10 区间 / 量比 ±0.3 / MA 排列一致 都能命中."""
        # 振荡上行：RSI 会在区间内波动
        np.random.seed(42)
        base = [20 + i * 0.02 for i in range(200)]
        noise = np.random.normal(0, 0.3, 200)
        closes = [b + n for b, n in zip(base, noise)]
        df = _make_df(closes)
        fp = build_fingerprint(df)
        assert fp is not None
        ev = compute_evidence_from_df(df, "买入", fp, n_days=5, min_samples=5)
        # 应有匹配（振荡上行历史样本充足）
        assert ev is not None
        assert ev.sample_count >= 5

    def test_hit_rate_definition_close_to_close(self):
        """命中率定义：买入 → 后 5 日收盘 > 当日收盘 视为命中。"""
        # 构造混合：前一半涨、后一半跌（让 fingerprint 都能匹配两边）
        closes = [10 + i * 0.05 for i in range(150)]
        df = _make_df(closes)
        fp = build_fingerprint(df)
        assert fp is not None
        ev = compute_evidence_from_df(df, "买入", fp, n_days=5, min_samples=5)
        assert ev is not None
        # 单调上行场景：每个匹配日的 T+5 收盘必 > 当日收盘
        assert ev.hit_rate == pytest.approx(1.0)

    def test_avg_and_median_are_realistic(self):
        # 每日 +0.5%，5 日累计约 +2.5%
        closes = [10.0]
        for _ in range(150):
            closes.append(closes[-1] * 1.005)
        df = _make_df(closes)
        fp = build_fingerprint(df)
        assert fp is not None
        ev = compute_evidence_from_df(df, "买入", fp, n_days=5, min_samples=5)
        assert ev is not None
        # 5 日复利 +2.525%
        assert 2.0 < ev.avg_return_pct < 3.0
        assert 2.0 < ev.median_return_pct < 3.0
