"""组合回测：多只股票同时跑同一策略，按权重分配资金.

设计选择：
    backtrader 原生支持单 cerebro 多 datafeeds，但策略代码必须显式遍历 ``self.datas``
    才能区分不同标的，与现有的 ``SmaCross`` / ``MeanReversion`` 不兼容。

    所以这里采用"独立子回测 + 资金分桶"的简化方案：
        - 每只股票分配独立资金桶（默认等权）；
        - 各自跑独立 cerebro，互不干扰；
        - 末尾把所有桶的最终净值加总，得到组合级绩效。

    优点：
        - 与现有策略无侵入；
        - 易测、易调试；
        - 子回测可并行（暂未启用，留给未来）。

    局限：
        - 不支持跨标的的资金调度（如卖出 A 后用回款买入 B）；
        - 不计算组合级夏普（需要日度净值序列），目前用桶的加权平均近似。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import backtrader as bt

from backtest.feed import load_backtrader_data
from backtest.metrics import (
    PerformanceReport,
    analyze_performance,
    attach_analyzers,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StockSpec:
    """组合中单只标的的规格."""

    code: str
    name: str
    start_date: str
    end_date: str
    weight: float = 1.0  # 相对权重，最终会被归一化


@dataclass(frozen=True)
class StockResult:
    """单只标的的子回测结果."""

    spec: StockSpec
    allocated_cash: float
    final_value: float
    report: PerformanceReport

    @property
    def pnl(self) -> float:
        return self.final_value - self.allocated_cash

    @property
    def return_pct(self) -> float:
        if self.allocated_cash <= 0:
            return 0.0
        return (self.final_value - self.allocated_cash) / self.allocated_cash * 100.0


@dataclass(frozen=True)
class PortfolioReport:
    """组合级绩效汇总."""

    initial_cash: float
    final_value: float
    total_return_pct: float
    weighted_max_drawdown_pct: float
    weighted_sharpe: float
    total_trades: int
    stocks: tuple[StockResult, ...] = field(default_factory=tuple)

    @property
    def pnl(self) -> float:
        return self.final_value - self.initial_cash


# ---------------------------------------------------------------------- #
# 内部工具
# ---------------------------------------------------------------------- #
def _normalize_weights(specs: list[StockSpec]) -> list[float]:
    """把 specs 中的相对权重归一化为合计为 1 的列表."""
    weights = [max(0.0, s.weight) for s in specs]
    total = sum(weights)
    if total <= 0:
        # 全部权重 0 / 负，退化为等权
        return [1.0 / len(specs)] * len(specs)
    return [w / total for w in weights]


def _run_single_stock(
    strategy_cls: type[bt.Strategy],
    spec: StockSpec,
    cash: float,
    commission: float,
    risk_free_rate: float,
    strategy_params: dict | None,
) -> StockResult:
    """独立跑一只股票的回测."""
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(cash)
    cerebro.broker.setcommission(commission=commission)
    feed = load_backtrader_data(
        stock_code=spec.code,
        start_date=spec.start_date,
        end_date=spec.end_date,
        name=spec.code,
    )
    cerebro.adddata(feed, name=spec.code)
    params = dict(strategy_params or {})
    params.setdefault("log_enabled", False)
    cerebro.addstrategy(strategy_cls, **params)
    attach_analyzers(cerebro, risk_free_rate=risk_free_rate)
    results = cerebro.run()
    final_value = cerebro.broker.getvalue()
    report = analyze_performance(
        strategy=results[0],
        initial_cash=cash,
        final_value=final_value,
        risk_free_rate=risk_free_rate,
    )
    return StockResult(
        spec=spec,
        allocated_cash=cash,
        final_value=final_value,
        report=report,
    )


# ---------------------------------------------------------------------- #
# 对外入口
# ---------------------------------------------------------------------- #
def run_portfolio_backtest(
    strategy_cls: type[bt.Strategy],
    stocks: list[StockSpec],
    initial_cash: float = 300_000.0,
    commission: float = 2.5e-4,
    risk_free_rate: float = 0.02,
    strategy_params: dict | None = None,
) -> PortfolioReport:
    """组合回测：把 ``initial_cash`` 按权重分配给多只股票，独立跑回测后汇总.

    :param strategy_cls: 应用到每只股票的同一个策略类。
    :param stocks: 多只标的，``weight`` 字段决定资金分配比例（自动归一化）。
    :param initial_cash: 组合总初始资金。
    :param commission: 单边手续费率。
    :param risk_free_rate: 用于夏普比率。
    :param strategy_params: 注入到策略的其他参数（如 ``{"fast": 5, "slow": 20}``）。
    :returns: :class:`PortfolioReport`。
    """
    if not stocks:
        raise ValueError("stocks 不能为空")
    if initial_cash <= 0:
        raise ValueError(f"initial_cash 必须为正: {initial_cash}")

    weights = _normalize_weights(stocks)
    cash_alloc = [initial_cash * w for w in weights]

    logger.info(
        "组合回测 | 标的数=%d 总资金=%.2f 策略=%s",
        len(stocks),
        initial_cash,
        strategy_cls.__name__,
    )

    results: list[StockResult] = []
    for spec, cash in zip(stocks, cash_alloc):
        try:
            r = _run_single_stock(
                strategy_cls=strategy_cls,
                spec=spec,
                cash=cash,
                commission=commission,
                risk_free_rate=risk_free_rate,
                strategy_params=strategy_params,
            )
        except Exception as exc:  # noqa: BLE001 — 单只失败不应阻塞整体
            logger.warning(
                "标的 %s(%s) 回测失败，分配资金计入闲置: %s",
                spec.name,
                spec.code,
                exc,
            )
            # 失败的桶视为现金不动，零收益
            r = StockResult(
                spec=spec,
                allocated_cash=cash,
                final_value=cash,
                report=PerformanceReport(
                    total_return_pct=0.0,
                    annual_return_pct=0.0,
                    max_drawdown_pct=0.0,
                    sharpe_ratio=0.0,
                    win_rate=0.0,
                    total_trades=0,
                    avg_holding_days=0.0,
                    initial_cash=cash,
                    final_value=cash,
                ),
            )
        results.append(r)
        logger.info(
            "  %s(%s) 分配=%.2f 期末=%.2f 收益=%.2f%%",
            spec.name,
            spec.code,
            r.allocated_cash,
            r.final_value,
            r.return_pct,
        )

    final_value = sum(r.final_value for r in results)
    total_return = (final_value - initial_cash) / initial_cash * 100.0

    # 加权聚合（用资金权重）
    weighted_dd = sum(
        r.report.max_drawdown_pct * (r.allocated_cash / initial_cash)
        for r in results
    )
    weighted_sharpe = sum(
        r.report.sharpe_ratio * (r.allocated_cash / initial_cash) for r in results
    )
    total_trades = sum(r.report.total_trades for r in results)

    return PortfolioReport(
        initial_cash=initial_cash,
        final_value=final_value,
        total_return_pct=total_return,
        weighted_max_drawdown_pct=weighted_dd,
        weighted_sharpe=weighted_sharpe,
        total_trades=total_trades,
        stocks=tuple(results),
    )


def format_portfolio_report(report: PortfolioReport) -> str:
    """渲染组合报告为定宽表格字符串."""
    lines = [
        "==================== 组合回测汇总 ====================",
        f"  初始资金        : {report.initial_cash:>14,.2f}",
        f"  期末净值        : {report.final_value:>14,.2f}",
        f"  组合收益率(%)   : {report.total_return_pct:>14.2f}",
        f"  加权回撤(%)     : {report.weighted_max_drawdown_pct:>14.2f}",
        f"  加权夏普        : {report.weighted_sharpe:>14.2f}",
        f"  总交易次数      : {report.total_trades:>14d}",
        "",
        f"  {'标的':<20}{'分配':>14}{'期末':>14}{'收益(%)':>10}{'交易':>6}",
        "  " + "-" * 64,
    ]
    for r in report.stocks:
        lines.append(
            f"  {r.spec.name + '(' + r.spec.code + ')':<20}"
            f"{r.allocated_cash:>14,.2f}"
            f"{r.final_value:>14,.2f}"
            f"{r.return_pct:>10.2f}"
            f"{r.report.total_trades:>6d}"
        )
    lines.append("=" * 56)
    return "\n".join(lines)


__all__ = [
    "StockSpec",
    "StockResult",
    "PortfolioReport",
    "run_portfolio_backtest",
    "format_portfolio_report",
]
