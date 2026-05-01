"""Backtrader 适配层：数据馈送 + 绩效分析."""

from backtest.feed import AStockData, load_backtrader_data
from backtest.metrics import (
    PerformanceReport,
    analyze_performance,
    attach_analyzers,
    format_report,
)

__all__ = [
    "AStockData",
    "load_backtrader_data",
    "PerformanceReport",
    "analyze_performance",
    "attach_analyzers",
    "format_report",
]
