"""Backtrader 回测绩效指标汇总.

通过 Backtrader 自带的 Analyzer 收集运行期数据，再转换为
统一的 dict，便于在 CLI / 报告中展示。
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any

import backtrader as bt

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PerformanceReport:
    """一次回测的绩效汇总."""

    total_return_pct: float
    annual_return_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float
    win_rate: float
    total_trades: int
    avg_holding_days: float
    initial_cash: float
    final_value: float

    def as_dict(self) -> dict[str, float | int]:
        return {
            "total_return_pct": round(self.total_return_pct, 4),
            "annual_return_pct": round(self.annual_return_pct, 4),
            "max_drawdown_pct": round(self.max_drawdown_pct, 4),
            "sharpe_ratio": round(self.sharpe_ratio, 4),
            "win_rate": round(self.win_rate, 4),
            "total_trades": self.total_trades,
            "avg_holding_days": round(self.avg_holding_days, 2),
            "initial_cash": round(self.initial_cash, 2),
            "final_value": round(self.final_value, 2),
        }


# ---------------------------------------------------------------------- #
# Analyzer 注入
# ---------------------------------------------------------------------- #
def attach_analyzers(cerebro: bt.Cerebro, risk_free_rate: float = 0.02) -> None:
    """在 ``cerebro`` 上附加标准 Analyzer 集，必须在 ``run`` 之前调用.

    :param cerebro: Backtrader 引擎实例。
    :param risk_free_rate: 计算夏普比率使用的年化无风险利率。
    """
    cerebro.addanalyzer(
        bt.analyzers.SharpeRatio,
        _name="sharpe",
        timeframe=bt.TimeFrame.Days,
        compression=1,
        riskfreerate=risk_free_rate,
        annualize=True,
    )
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(
        bt.analyzers.Returns, _name="returns", timeframe=bt.TimeFrame.Days
    )
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    # 逐日 returns，前端用于绘制资金曲线
    cerebro.addanalyzer(
        bt.analyzers.TimeReturn,
        _name="time_return",
        timeframe=bt.TimeFrame.Days,
    )


# ---------------------------------------------------------------------- #
# 结果解析
# ---------------------------------------------------------------------- #
def _safe_float(value: Any, default: float = 0.0) -> float:
    """容错地把 Analyzer 结果转换为 float."""
    if value is None:
        return default
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(out) or math.isinf(out):
        return default
    return out


def _extract_trade_stats(trade_analysis: Any) -> tuple[int, float, float]:
    """从 TradeAnalyzer 结果提取 (总交易数, 胜率%, 平均持仓天数)."""
    total_closed = int(_safe_float(trade_analysis.get("total", {}).get("closed", 0)))
    if total_closed == 0:
        return 0, 0.0, 0.0

    won = int(_safe_float(trade_analysis.get("won", {}).get("total", 0)))
    win_rate = (won / total_closed) * 100.0

    avg_len = _safe_float(trade_analysis.get("len", {}).get("average", 0.0))
    return total_closed, win_rate, avg_len


def analyze_performance(
    strategy: bt.Strategy,
    initial_cash: float,
    final_value: float,
    risk_free_rate: float = 0.02,
) -> PerformanceReport:
    """计算回测绩效指标.

    :param strategy: ``cerebro.run()`` 返回列表里的策略实例（即 ``results[0]``）。
    :param initial_cash: 初始资金。
    :param final_value: 回测结束时的账户净值。
    :param risk_free_rate: 用于计算夏普比率的年化无风险利率，默认 2%。
    :returns: :class:`PerformanceReport`。
    """
    analyzers = strategy.analyzers

    # 总收益与年化收益
    total_return_pct = (final_value - initial_cash) / initial_cash * 100.0
    annual_return_pct = (
        _safe_float(analyzers.returns.get_analysis().get("rnorm100", 0.0))
    )

    # 最大回撤
    drawdown = analyzers.drawdown.get_analysis()
    max_dd = _safe_float(drawdown.get("max", {}).get("drawdown", 0.0))

    # 夏普比率
    sharpe_dict = analyzers.sharpe.get_analysis()
    sharpe = _safe_float(sharpe_dict.get("sharperatio", 0.0))

    # 交易统计
    trade_analysis = analyzers.trades.get_analysis()
    total_trades, win_rate, avg_holding = _extract_trade_stats(trade_analysis)

    return PerformanceReport(
        total_return_pct=total_return_pct,
        annual_return_pct=annual_return_pct,
        max_drawdown_pct=max_dd,
        sharpe_ratio=sharpe,
        win_rate=win_rate,
        total_trades=total_trades,
        avg_holding_days=avg_holding,
        initial_cash=initial_cash,
        final_value=final_value,
    )


def format_report(name: str, report: PerformanceReport) -> str:
    """把 :class:`PerformanceReport` 渲染成定宽中文表格字符串."""
    lines = [
        f"==================== {name} ====================",
        f"  初始资金        : {report.initial_cash:>14,.2f}",
        f"  期末净值        : {report.final_value:>14,.2f}",
        f"  总收益率(%)     : {report.total_return_pct:>14.2f}",
        f"  年化收益率(%)   : {report.annual_return_pct:>14.2f}",
        f"  最大回撤(%)     : {report.max_drawdown_pct:>14.2f}",
        f"  夏普比率        : {report.sharpe_ratio:>14.2f}",
        f"  交易次数        : {report.total_trades:>14d}",
        f"  胜率(%)         : {report.win_rate:>14.2f}",
        f"  平均持仓(天)    : {report.avg_holding_days:>14.2f}",
        "=" * (22 + len(name)),
    ]
    return "\n".join(lines)
