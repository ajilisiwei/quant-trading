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
    """一次回测的绩效汇总.

    .. note::
       ``win_rate`` 字段单位是 **百分比 0~100**（不是 0~1 小数），保留旧名以兼容
       已有 caller；新代码请用 ``win_rate_pct`` alias，语义更清晰。
    """

    total_return_pct: float
    annual_return_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float
    win_rate: float  # 0~100 百分比，老字段名（保留兼容）
    total_trades: int
    avg_holding_days: float
    initial_cash: float
    final_value: float

    @property
    def win_rate_pct(self) -> float:
        """语义清晰的别名：胜率（0~100 百分比）。"""
        return self.win_rate

    def as_dict(self) -> dict[str, float | int]:
        return {
            "total_return_pct": round(self.total_return_pct, 4),
            "annual_return_pct": round(self.annual_return_pct, 4),
            "max_drawdown_pct": round(self.max_drawdown_pct, 4),
            "sharpe_ratio": round(self.sharpe_ratio, 4),
            "win_rate": round(self.win_rate, 4),
            "win_rate_pct": round(self.win_rate, 4),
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

    # 交易统计（先算，因为 sharpe 要用到）
    trade_analysis = analyzers.trades.get_analysis()
    total_trades, win_rate, avg_holding = _extract_trade_stats(trade_analysis)

    # 夏普比率 —— 当 total_trades=0 时 backtrader 会返回 None / NaN，
    # 之前 _safe_float 把它降级到 0.0 → 与"虽有交易但风险调整后正好 0"无法区分.
    # 这里显式区分：零交易时 sharpe = NaN 让上层（排序 / UI）自行决定怎么显示
    sharpe_dict = analyzers.sharpe.get_analysis()
    sharpe_raw = sharpe_dict.get("sharperatio")
    if total_trades == 0:
        sharpe = float("nan")
    else:
        sharpe = _safe_float(sharpe_raw, default=0.0)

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


# ---------------------------------------------------------------------- #
# 共享：从 backtrader 策略实例还原逐日资金曲线
# ---------------------------------------------------------------------- #
def build_equity_series(
    strategy: "bt.Strategy", initial_value: float
) -> list[dict[str, Any]]:
    """从 ``TimeReturn`` analyzer 还原 ``[{date, value}]`` 序列.

    ``attach_analyzers`` 已经挂上 ``time_return``；这里复用它，避免单股 / 组合
    路径重复实现 equity 重建。
    """
    try:
        analysis = strategy.analyzers.time_return.get_analysis()
    except (AttributeError, KeyError):
        return []
    out: list[dict[str, Any]] = []
    value = float(initial_value)
    for dt_key in sorted(analysis.keys()):
        ret = float(analysis[dt_key])
        value = value * (1.0 + ret)
        date_str = (
            dt_key.strftime("%Y-%m-%d") if hasattr(dt_key, "strftime") else str(dt_key)
        )
        out.append({"date": date_str, "value": round(value, 4)})
    return out


# ---------------------------------------------------------------------- #
# 真组合层级指标（基于组合 daily portfolio_value 序列重新计算）
# ---------------------------------------------------------------------- #
def metrics_from_equity(
    equity: list[dict[str, Any]] | list[tuple[str, float]],
    risk_free_rate: float = 0.02,
) -> dict[str, float]:
    """基于已对齐的 daily 净值序列计算 sharpe / sortino / volatility / max_drawdown.

    与 ``PerformanceReport`` 字段命名一致（百分号含义保持一致：max_drawdown_pct
    报"绝对值"，sharpe / sortino 是无单位比率，volatility_pct 报"年化百分比"）。

    数据点 < 2 时所有指标返回 0.0（调用方应自行视情况显示"样本不足"）。
    """
    # 兼容 [{date,value}] 与 [(date,value)] 两种输入
    values: list[float] = []
    for it in equity:
        if isinstance(it, dict):
            v = it.get("value", 0.0)
        else:
            v = it[1]
        try:
            values.append(float(v))
        except (TypeError, ValueError):
            pass
    if len(values) < 2:
        return {
            "max_drawdown_pct": 0.0,
            "sharpe_ratio": 0.0,
            "sortino_ratio": 0.0,
            "volatility_pct": 0.0,
        }
    # daily returns
    rets: list[float] = []
    for i in range(1, len(values)):
        prev = values[i - 1]
        if prev > 0:
            rets.append((values[i] - prev) / prev)
    if not rets:
        return {
            "max_drawdown_pct": 0.0,
            "sharpe_ratio": 0.0,
            "sortino_ratio": 0.0,
            "volatility_pct": 0.0,
        }
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    stdev = var**0.5
    daily_rf = risk_free_rate / 252.0
    sqrt252 = 252.0**0.5
    sharpe = ((mean - daily_rf) / stdev) * sqrt252 if stdev > 0 else 0.0
    # sortino：仅下行波动
    downside = [r - daily_rf for r in rets if r < daily_rf]
    if downside:
        d_var = sum(d**2 for d in downside) / len(rets)
        d_std = d_var**0.5
        sortino = ((mean - daily_rf) / d_std) * sqrt252 if d_std > 0 else 0.0
    else:
        sortino = 0.0
    vol_pct = stdev * sqrt252 * 100.0
    # max drawdown
    peak = values[0]
    max_dd = 0.0
    for v in values:
        if v > peak:
            peak = v
        dd_pct = (v - peak) / peak * 100.0 if peak > 0 else 0.0
        if dd_pct < max_dd:
            max_dd = dd_pct
    return {
        "max_drawdown_pct": abs(max_dd),
        "sharpe_ratio": _safe_float(sharpe),
        "sortino_ratio": _safe_float(sortino),
        "volatility_pct": vol_pct,
    }
