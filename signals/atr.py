"""ATR (Average True Range) 与基于 ATR 的止损/止盈测算.

A 股交易场景下，BUY 信号给出的同时应自动附带建议的止损 / 止盈位，否则
信号不具备实盘可执行性。本模块提供两个纯函数：

- :func:`compute_atr`: 用 Wilder 平滑法在收盘后日线 DataFrame 上计算 ATR。
- :func:`compute_atr_stops`: 给定入场价 + ATR，按倍数生成止损/止盈位。

设计要点：

- 输入是 ``pandas.DataFrame``（必须含 ``high/low/close`` 列），
  返回 ``float`` 或 ``None``（数据不足）；不直接耦合 Backtrader 类型，
  方便在 daily_signal_scan 与单测中复用。
- 默认参数：``period=14``、``sl_mult=2.0``、``tp_mult=3.0``，对应
  典型的 1.5R 风险收益比；调用方可覆盖。
- 价格四舍五入到 2 位（A 股最小报价单位为 0.01）。
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

DEFAULT_ATR_PERIOD = 14
DEFAULT_SL_MULT = 2.0
DEFAULT_TP_MULT = 3.0


@dataclass(frozen=True)
class AtrStops:
    """ATR 止损 / 止盈结果."""

    atr: float
    stop_loss: float
    take_profit: float


def compute_atr(
    df: pd.DataFrame,
    period: int = DEFAULT_ATR_PERIOD,
) -> float | None:
    """对日线 DataFrame 计算 Wilder 平滑 ATR，返回最后一根 bar 的 ATR.

    True Range::

        TR = max(
            high - low,
            abs(high - prev_close),
            abs(low  - prev_close),
        )

    ATR 用 Wilder 的 EMA：``alpha = 1/period``。

    :param df: 包含 ``high/low/close`` 列的 DataFrame，按时间升序。
    :param period: ATR 周期，默认 14。
    :returns: 最新 bar 的 ATR（float），数据不足或异常时返回 ``None``。
    """
    if period <= 0:
        return None
    if df is None or len(df) < period + 1:
        return None
    for col in ("high", "low", "close"):
        if col not in df.columns:
            return None

    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    prev_close = close.shift(1)

    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    tr = tr.dropna()
    if len(tr) < period:
        return None

    # Wilder smoothing == EMA with alpha=1/period (adjust=False)
    atr_series = tr.ewm(alpha=1.0 / period, adjust=False).mean()
    atr = float(atr_series.iloc[-1])
    if atr <= 0 or pd.isna(atr):
        return None
    return atr


def compute_atr_stops(
    entry_price: float,
    atr: float,
    sl_mult: float = DEFAULT_SL_MULT,
    tp_mult: float = DEFAULT_TP_MULT,
) -> AtrStops | None:
    """根据入场价 + ATR 生成 BUY 方向的止损/止盈位.

    - ``stop_loss = entry - sl_mult * atr``
    - ``take_profit = entry + tp_mult * atr``

    入场价或 ATR 非正、或得到的止损 <= 0 时返回 ``None``。
    返回值四舍五入到 2 位小数。
    """
    if entry_price <= 0 or atr <= 0:
        return None
    if sl_mult <= 0 or tp_mult <= 0:
        return None

    stop_loss = round(entry_price - sl_mult * atr, 2)
    take_profit = round(entry_price + tp_mult * atr, 2)
    if stop_loss <= 0:
        return None
    return AtrStops(
        atr=round(atr, 4),
        stop_loss=stop_loss,
        take_profit=take_profit,
    )


__all__ = [
    "AtrStops",
    "DEFAULT_ATR_PERIOD",
    "DEFAULT_SL_MULT",
    "DEFAULT_TP_MULT",
    "compute_atr",
    "compute_atr_stops",
]
