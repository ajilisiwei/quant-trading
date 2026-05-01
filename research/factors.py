"""多因子计算 — 全部为纯函数，输入 DataFrame，输出 dataclass.

输入约定: ``pd.DataFrame`` 至少含 ``high / low / close / volume`` 列，按时间升序。
返回值在数据不足时返回 ``None``，调用方决定是否兜底。

所有指标 / 阈值参数都通过形参显式暴露，禁止隐式硬编码 —— 便于做参数敏感性
分析（参考开源项目里"BIAS_THRESHOLD = 0.05"被批评的那一项）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import pandas as pd


# ---------------------------------------------------------------------- #
# 数据类
# ---------------------------------------------------------------------- #
MaAlignmentLabel = Literal[
    "STRONG_BULL",  # MA5 > MA10 > MA20 > MA60，且各间距扩张
    "BULL",         # MA5 > MA10 > MA20
    "WEAK_BULL",    # MA5 > MA10，MA10 ≤ MA20
    "CONSOLIDATION",
    "WEAK_BEAR",
    "BEAR",
    "STRONG_BEAR",
]


@dataclass(frozen=True)
class MaAlignment:
    label: MaAlignmentLabel
    ma5: float
    ma10: float
    ma20: float
    ma60: float | None
    """趋势强度 0..100, label 派生."""
    strength: float


BiasLabel = Literal["EXTREME_HIGH", "HIGH", "NEUTRAL", "LOW", "EXTREME_LOW"]


@dataclass(frozen=True)
class BiasState:
    bias_ma5_pct: float
    bias_ma10_pct: float
    bias_ma20_pct: float
    label: BiasLabel
    """是否进入"追高"区域（默认 5% 阈值）."""
    chasing: bool


VolumeLabel = Literal[
    "HEAVY_VOLUME",     # 当前量 ≥ 5 日均量 1.5x
    "NORMAL",
    "SHRINK",           # 当前量 ≤ 5 日均量 0.7x
    "EXTREME_SHRINK",   # 当前量 ≤ 5 日均量 0.4x
]


@dataclass(frozen=True)
class VolumeState:
    last_volume: float
    avg_5d: float
    ratio: float
    label: VolumeLabel


@dataclass(frozen=True)
class MacdState:
    dif: float
    dea: float
    bar: float
    """金叉 / 死叉 / 零轴上下："""
    cross: Literal["GOLDEN_CROSS", "DEATH_CROSS", "NONE"]
    above_zero: bool


@dataclass(frozen=True)
class RsiState:
    rsi6: float
    rsi14: float
    label: Literal["OVERSOLD", "WEAK", "NEUTRAL", "STRONG", "OVERBOUGHT"]


@dataclass(frozen=True)
class SupportResistance:
    support: float
    resistance: float
    distance_to_support_pct: float
    distance_to_resistance_pct: float


@dataclass(frozen=True)
class IndicatorBundle:
    """一次性计算所有因子，便于 scorer 合成."""

    last_close: float
    last_date: str
    ma: MaAlignment
    bias: BiasState
    volume: VolumeState
    macd: MacdState
    rsi: RsiState
    sr: SupportResistance


# ---------------------------------------------------------------------- #
# 单因子
# ---------------------------------------------------------------------- #
def _safe_ma(series: pd.Series, period: int) -> float | None:
    if len(series) < period:
        return None
    return float(series.rolling(period).mean().iloc[-1])


def ma_alignment(close: pd.Series) -> MaAlignment | None:
    """计算 MA5/10/20/60 + 多空排列分类。

    输入数据少于 20 根 bar 直接返回 None；少于 60 时 ma60 为 None 但仍可分类。
    """
    if len(close) < 20:
        return None
    ma5 = _safe_ma(close, 5)
    ma10 = _safe_ma(close, 10)
    ma20 = _safe_ma(close, 20)
    ma60 = _safe_ma(close, 60)
    if ma5 is None or ma10 is None or ma20 is None:
        return None

    bull_strict = ma5 > ma10 > ma20
    bear_strict = ma5 < ma10 < ma20

    if bull_strict and ma60 is not None and ma20 > ma60:
        # 检查间距扩张（最近 5 日 ma5-ma20 与 5 日前对比）
        ma5_prev = _safe_ma(close.iloc[:-5], 5)
        ma20_prev = _safe_ma(close.iloc[:-5], 20)
        widening = (
            ma5_prev is not None
            and ma20_prev is not None
            and (ma5 - ma20) > (ma5_prev - ma20_prev)
        )
        label: MaAlignmentLabel = "STRONG_BULL" if widening else "BULL"
    elif bull_strict:
        label = "BULL"
    elif ma5 > ma10 and ma10 <= ma20:
        label = "WEAK_BULL"
    elif bear_strict and ma60 is not None and ma20 < ma60:
        label = "STRONG_BEAR"
    elif bear_strict:
        label = "BEAR"
    elif ma5 < ma10 and ma10 >= ma20:
        label = "WEAK_BEAR"
    else:
        label = "CONSOLIDATION"

    strength_map = {
        "STRONG_BULL": 95.0,
        "BULL": 80.0,
        "WEAK_BULL": 60.0,
        "CONSOLIDATION": 50.0,
        "WEAK_BEAR": 40.0,
        "BEAR": 20.0,
        "STRONG_BEAR": 5.0,
    }
    return MaAlignment(
        label=label,
        ma5=ma5,
        ma10=ma10,
        ma20=ma20,
        ma60=ma60,
        strength=strength_map[label],
    )


def bias_state(close: float, ma: MaAlignment, threshold_pct: float = 5.0) -> BiasState:
    """乖离率：偏离 MA5/10/20 的百分比，及"追高"标识。"""
    bias5 = (close - ma.ma5) / ma.ma5 * 100.0
    bias10 = (close - ma.ma10) / ma.ma10 * 100.0
    bias20 = (close - ma.ma20) / ma.ma20 * 100.0
    abs5 = abs(bias5)
    if bias5 >= 2 * threshold_pct:
        label: BiasLabel = "EXTREME_HIGH"
    elif bias5 >= threshold_pct:
        label = "HIGH"
    elif bias5 <= -2 * threshold_pct:
        label = "EXTREME_LOW"
    elif bias5 <= -threshold_pct:
        label = "LOW"
    else:
        label = "NEUTRAL"
    return BiasState(
        bias_ma5_pct=round(bias5, 4),
        bias_ma10_pct=round(bias10, 4),
        bias_ma20_pct=round(bias20, 4),
        label=label,
        chasing=abs5 >= threshold_pct and bias5 > 0,
    )


def volume_state(volume: pd.Series) -> VolumeState | None:
    if len(volume) < 6:
        return None
    last = float(volume.iloc[-1])
    avg5 = float(volume.iloc[-6:-1].mean())
    if avg5 <= 0:
        return None
    ratio = last / avg5
    if ratio >= 1.5:
        label: VolumeLabel = "HEAVY_VOLUME"
    elif ratio <= 0.4:
        label = "EXTREME_SHRINK"
    elif ratio <= 0.7:
        label = "SHRINK"
    else:
        label = "NORMAL"
    return VolumeState(
        last_volume=last, avg_5d=avg5, ratio=round(ratio, 4), label=label
    )


def _ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def macd_state(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> MacdState | None:
    if len(close) < slow + signal + 2:
        return None
    ema_fast = _ema(close, fast)
    ema_slow = _ema(close, slow)
    dif = ema_fast - ema_slow
    dea = _ema(dif, signal)
    bar = (dif - dea) * 2
    last_dif = float(dif.iloc[-1])
    last_dea = float(dea.iloc[-1])
    last_bar = float(bar.iloc[-1])
    prev_bar = float(bar.iloc[-2])
    cross: Literal["GOLDEN_CROSS", "DEATH_CROSS", "NONE"]
    if prev_bar <= 0 < last_bar:
        cross = "GOLDEN_CROSS"
    elif prev_bar >= 0 > last_bar:
        cross = "DEATH_CROSS"
    else:
        cross = "NONE"
    return MacdState(
        dif=round(last_dif, 4),
        dea=round(last_dea, 4),
        bar=round(last_bar, 4),
        cross=cross,
        above_zero=last_dif > 0,
    )


def _rsi(close: pd.Series, period: int) -> float | None:
    if len(close) < period + 1:
        return None
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    if loss.iloc[-1] == 0:
        return 100.0
    rs = gain.iloc[-1] / loss.iloc[-1]
    return float(100 - 100 / (1 + rs))


def rsi_state(close: pd.Series) -> RsiState | None:
    rsi6 = _rsi(close, 6)
    rsi14 = _rsi(close, 14)
    if rsi6 is None or rsi14 is None:
        return None
    if rsi14 >= 80:
        label: Literal["OVERSOLD", "WEAK", "NEUTRAL", "STRONG", "OVERBOUGHT"] = (
            "OVERBOUGHT"
        )
    elif rsi14 >= 60:
        label = "STRONG"
    elif rsi14 >= 40:
        label = "NEUTRAL"
    elif rsi14 >= 20:
        label = "WEAK"
    else:
        label = "OVERSOLD"
    return RsiState(rsi6=round(rsi6, 2), rsi14=round(rsi14, 2), label=label)


def support_resistance(
    high: pd.Series, low: pd.Series, close: pd.Series, lookback: int = 20
) -> SupportResistance | None:
    """简化版：取近 ``lookback`` 根 bar 的最低 / 最高作为支撑 / 阻力."""
    if len(close) < lookback:
        return None
    support = float(low.tail(lookback).min())
    resistance = float(high.tail(lookback).max())
    last_close = float(close.iloc[-1])
    if support <= 0 or resistance <= 0 or last_close <= 0:
        return None
    dist_sup = (last_close - support) / last_close * 100.0
    dist_res = (resistance - last_close) / last_close * 100.0
    return SupportResistance(
        support=round(support, 2),
        resistance=round(resistance, 2),
        distance_to_support_pct=round(dist_sup, 2),
        distance_to_resistance_pct=round(dist_res, 2),
    )


# ---------------------------------------------------------------------- #
# 一站式入口
# ---------------------------------------------------------------------- #
def compute_indicators(df: pd.DataFrame) -> IndicatorBundle | None:
    """一次性把所有因子拉齐；任一关键因子缺失则返回 ``None``."""
    required = {"high", "low", "close", "volume"}
    if not required.issubset(df.columns):
        return None
    if len(df) < 26:
        return None
    close = df["close"].astype(float).reset_index(drop=True)
    high = df["high"].astype(float).reset_index(drop=True)
    low = df["low"].astype(float).reset_index(drop=True)
    volume = df["volume"].astype(float).reset_index(drop=True)

    ma = ma_alignment(close)
    if ma is None:
        return None
    bias = bias_state(float(close.iloc[-1]), ma)
    vol = volume_state(volume)
    macd = macd_state(close)
    rsi = rsi_state(close)
    sr = support_resistance(high, low, close)
    if vol is None or macd is None or rsi is None or sr is None:
        return None

    last_date_raw = df.index[-1] if len(df.index) > 0 else None
    if isinstance(last_date_raw, pd.Timestamp):
        last_date = last_date_raw.strftime("%Y-%m-%d")
    elif "date" in df.columns:
        last_date = pd.to_datetime(df["date"].iloc[-1]).strftime("%Y-%m-%d")
    else:
        last_date = ""

    return IndicatorBundle(
        last_close=float(close.iloc[-1]),
        last_date=last_date,
        ma=ma,
        bias=bias,
        volume=vol,
        macd=macd,
        rsi=rsi,
        sr=sr,
    )
