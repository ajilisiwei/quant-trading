"""多因子综合打分 → 0-100 信号分 + buy/sell signal + 文字理由 + 风险提示.

设计选型：

- **加权线性 + 上下界裁剪**。简单、可解释；交易员可手动重排权重。
- 因子分数全部归一化到 [0, 100]，再按 :data:`DEFAULT_WEIGHTS` 加权。
- 同时输出 ``reasons`` / ``risks`` 文字数组，便于在 UI 卡片直接展示。
- 不依赖 LLM，完全确定性 → 可单测、可回放。

参考自 ``daily_stock_analysis.src.stock_analyzer``，但所有阈值显式参数化，
并修正了原版"BIAS_THRESHOLD 硬编码 5%"的问题（这里通过 :func:`bias_state` 形参可调）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import pandas as pd

from research.factors import IndicatorBundle, compute_indicators


Signal = Literal["STRONG_BUY", "BUY", "HOLD", "WAIT", "SELL", "STRONG_SELL"]


# 因子权重（必须求和为 100；调整时同步改测试常量）
DEFAULT_WEIGHTS: dict[str, float] = {
    "trend": 35.0,    # MA 排列
    "momentum": 25.0, # MACD
    "rsi": 10.0,      # RSI 区间
    "volume": 10.0,   # 量价配合
    "bias": 10.0,     # 是否追高
    "structure": 10.0,  # 距支撑/阻力位置
}
assert abs(sum(DEFAULT_WEIGHTS.values()) - 100.0) < 1e-6


@dataclass(frozen=True)
class ResearchScore:
    """单只标的的研究输出."""

    code: str
    name: str
    last_date: str
    last_close: float
    score: float                      # 综合 0..100
    signal: Signal
    sub_scores: dict[str, float]      # 各因子归一化分（0..100）
    reasons: tuple[str, ...]          # 利好理由
    risks: tuple[str, ...]            # 风险提示
    indicators: IndicatorBundle


def _trend_subscore(b: IndicatorBundle) -> float:
    return b.ma.strength


def _momentum_subscore(b: IndicatorBundle) -> float:
    score = 50.0
    if b.macd.cross == "GOLDEN_CROSS":
        score += 30
    elif b.macd.cross == "DEATH_CROSS":
        score -= 30
    if b.macd.above_zero:
        score += 15
    else:
        score -= 10
    if b.macd.bar > 0:
        score += 5
    return max(0.0, min(100.0, score))


def _rsi_subscore(b: IndicatorBundle) -> float:
    rsi = b.rsi.rsi14
    # 50–60 区间最佳；过低 / 过高都扣分
    if 50 <= rsi <= 65:
        return 90.0
    if 40 <= rsi < 50 or 65 < rsi <= 70:
        return 70.0
    if 30 <= rsi < 40 or 70 < rsi <= 75:
        return 55.0
    if 20 <= rsi < 30:
        return 40.0  # 超卖反弹机会
    if 75 < rsi <= 80:
        return 30.0  # 超买
    return 10.0


def _volume_subscore(b: IndicatorBundle) -> float:
    """趋势中"温和缩量回踩"或"放量突破"得高分；极度缩量 / 异常放量降分."""
    bullish = b.ma.label in ("BULL", "STRONG_BULL", "WEAK_BULL")
    label = b.volume.label
    if bullish:
        if label == "SHRINK":
            return 90.0
        if label == "HEAVY_VOLUME":
            return 80.0
        if label == "NORMAL":
            return 60.0
        return 30.0  # EXTREME_SHRINK
    # 非多头排列：放量下跌反而是坏信号
    if label == "HEAVY_VOLUME":
        return 30.0
    if label == "SHRINK":
        return 55.0
    return 50.0


def _bias_subscore(b: IndicatorBundle) -> float:
    label = b.bias.label
    return {
        "EXTREME_HIGH": 5.0,
        "HIGH": 30.0,
        "NEUTRAL": 90.0,
        "LOW": 75.0,
        "EXTREME_LOW": 60.0,
    }[label]


def _structure_subscore(b: IndicatorBundle) -> float:
    """临近支撑（<3%）+ 距阻力 >5% → 入场友好；触阻力位 → 扣分."""
    near_support = b.sr.distance_to_support_pct <= 3.0
    near_resistance = b.sr.distance_to_resistance_pct <= 1.5
    if near_support and not near_resistance:
        return 90.0
    if near_resistance:
        return 25.0
    if b.sr.distance_to_support_pct <= 8.0:
        return 70.0
    return 55.0


def _signal_for_score(score: float, sub: dict[str, float]) -> Signal:
    if score >= 80 and sub["trend"] >= 80:
        return "STRONG_BUY"
    if score >= 65:
        return "BUY"
    if score >= 50:
        return "HOLD"
    if score >= 35:
        return "WAIT"
    if score >= 20:
        return "SELL"
    return "STRONG_SELL"


def _build_reasons_and_risks(
    b: IndicatorBundle, sub: dict[str, float]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    reasons: list[str] = []
    risks: list[str] = []

    # 趋势
    if b.ma.label == "STRONG_BULL":
        reasons.append("均线多头排列（MA5/10/20/60 全多）且间距扩张")
    elif b.ma.label == "BULL":
        reasons.append("均线多头排列（MA5>MA10>MA20）")
    elif b.ma.label == "WEAK_BULL":
        reasons.append("均线初步走多（MA5>MA10）")
    elif b.ma.label == "CONSOLIDATION":
        reasons.append("均线胶着，趋势待选")
    elif b.ma.label == "WEAK_BEAR":
        risks.append("均线弱势（MA5<MA10）")
    elif b.ma.label == "BEAR":
        risks.append("均线空头排列（MA5<MA10<MA20）")
    elif b.ma.label == "STRONG_BEAR":
        risks.append("均线全面空头（含 MA60）")

    # MACD
    if b.macd.cross == "GOLDEN_CROSS":
        reasons.append(
            f"MACD 金叉（DIF {b.macd.dif:.3f} 上穿 DEA）"
            + ("，零轴上方" if b.macd.above_zero else "，仍在零轴下方")
        )
    elif b.macd.cross == "DEATH_CROSS":
        risks.append("MACD 死叉，动能转弱")
    elif b.macd.above_zero and b.macd.bar > 0:
        reasons.append("MACD 红柱在零轴上扩张")
    elif not b.macd.above_zero and b.macd.bar < 0:
        risks.append("MACD 绿柱仍在零轴下扩张")

    # RSI
    if b.rsi.label == "OVERBOUGHT":
        risks.append(f"RSI {b.rsi.rsi14:.1f} 已进入超买区")
    elif b.rsi.label == "OVERSOLD":
        reasons.append(f"RSI {b.rsi.rsi14:.1f} 超卖，存在反弹概率")
    elif b.rsi.label == "STRONG":
        reasons.append(f"RSI {b.rsi.rsi14:.1f} 强势区间")

    # Bias
    if b.bias.chasing:
        risks.append(
            f"乖离率 +{b.bias.bias_ma5_pct:.1f}% 已偏高，追涨风险大"
        )
    elif b.bias.label == "LOW" or b.bias.label == "EXTREME_LOW":
        reasons.append(
            f"乖离率 {b.bias.bias_ma5_pct:.1f}% 处于低位，回踩到位"
        )

    # Volume
    bullish = b.ma.label in ("BULL", "STRONG_BULL", "WEAK_BULL")
    if bullish and b.volume.label == "SHRINK":
        reasons.append(
            f"多头中缩量回踩（量比 {b.volume.ratio:.2f}），洗盘信号"
        )
    elif bullish and b.volume.label == "HEAVY_VOLUME":
        reasons.append(
            f"多头中放量（量比 {b.volume.ratio:.2f}），可能为突破或加速"
        )
    elif not bullish and b.volume.label == "HEAVY_VOLUME":
        risks.append(
            f"非多头排列下放量（量比 {b.volume.ratio:.2f}），警惕主力出货"
        )
    elif b.volume.label == "EXTREME_SHRINK":
        risks.append(
            f"成交极度萎缩（量比 {b.volume.ratio:.2f}），流动性差"
        )

    # 支撑 / 阻力
    if b.sr.distance_to_support_pct <= 3.0:
        reasons.append(
            f"距 {b.sr.support:.2f} 支撑位仅 {b.sr.distance_to_support_pct:.1f}%"
        )
    if b.sr.distance_to_resistance_pct <= 1.5:
        risks.append(
            f"逼近 {b.sr.resistance:.2f} 阻力位（{b.sr.distance_to_resistance_pct:.1f}%）"
        )

    return tuple(reasons), tuple(risks)


def score_dataframe(
    df: pd.DataFrame,
    code: str,
    name: str = "",
    weights: dict[str, float] | None = None,
) -> ResearchScore | None:
    """对单只标的的日线 DataFrame 计算研究分数.

    :param df: 至少含 ``high/low/close/volume`` 列；按时间升序。
    :param code: 标的代码（仅作标记）。
    :param name: 标的名称（可选）。
    :param weights: 自定义权重（必须和为 100），缺省用 :data:`DEFAULT_WEIGHTS`。
    :returns: :class:`ResearchScore`；数据不足时返回 ``None``。
    """
    bundle = compute_indicators(df)
    if bundle is None:
        return None
    w = weights if weights is not None else DEFAULT_WEIGHTS
    if abs(sum(w.values()) - 100.0) > 1e-6:
        raise ValueError(f"weights 必须求和为 100，当前 {sum(w.values())}")

    sub = {
        "trend": _trend_subscore(bundle),
        "momentum": _momentum_subscore(bundle),
        "rsi": _rsi_subscore(bundle),
        "volume": _volume_subscore(bundle),
        "bias": _bias_subscore(bundle),
        "structure": _structure_subscore(bundle),
    }
    score = sum(sub[k] * w[k] / 100.0 for k in sub)
    score = max(0.0, min(100.0, score))

    reasons, risks = _build_reasons_and_risks(bundle, sub)
    return ResearchScore(
        code=code,
        name=name,
        last_date=bundle.last_date,
        last_close=bundle.last_close,
        score=round(score, 2),
        signal=_signal_for_score(score, sub),
        sub_scores={k: round(v, 2) for k, v in sub.items()},
        reasons=reasons,
        risks=risks,
        indicators=bundle,
    )
