"""Backtrader 适配层：数据馈送 + 绩效分析 + 参数优化 + 组合回测."""

from backtest.feed import AStockData, load_backtrader_data
from backtest.metrics import (
    PerformanceReport,
    analyze_performance,
    attach_analyzers,
    format_report,
)
from backtest.optimizer import (
    OptimizationResult,
    SUPPORTED_METRICS,
    TrialResult,
    format_optimization_table,
    grid_search,
)
from backtest.portfolio import (
    PortfolioReport,
    StockResult,
    StockSpec,
    format_portfolio_report,
    run_portfolio_backtest,
)

__all__ = [
    # feed
    "AStockData",
    "load_backtrader_data",
    # metrics
    "PerformanceReport",
    "analyze_performance",
    "attach_analyzers",
    "format_report",
    # optimizer
    "OptimizationResult",
    "SUPPORTED_METRICS",
    "TrialResult",
    "format_optimization_table",
    "grid_search",
    # portfolio
    "PortfolioReport",
    "StockResult",
    "StockSpec",
    "format_portfolio_report",
    "run_portfolio_backtest",
]
