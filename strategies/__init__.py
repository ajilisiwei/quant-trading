"""内置示例策略集合."""

from strategies.mean_reversion import MeanReversion
from strategies.rsi import RsiReversal
from strategies.sma_cross import SmaCross

__all__ = ["SmaCross", "MeanReversion", "RsiReversal"]
