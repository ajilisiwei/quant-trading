"""组合回测：多只股票同时跑同一策略，按权重分配资金.

设计选择：
    backtrader 原生支持单 cerebro 多 datafeeds，但策略代码必须显式遍历 ``self.datas``
    才能区分不同标的，与现有的 ``SmaCross`` / ``MeanReversion`` 不兼容。

    所以这里采用"独立子回测 + 资金分桶"的简化方案：
        - 每只股票分配独立资金桶（默认等权）；
        - 各自跑独立 cerebro，互不干扰；
        - **末尾把每只股票的逐日 equity 序列按日期对齐合并 → 得到组合 daily 净值
          序列**，再基于这条序列重新计算组合层级的 sharpe / sortino / max_drawdown
          / volatility（diversification benefit 在数学上得到体现，不再是 naive
          加权平均）。

    优点：
        - 与现有策略无侵入；
        - 易测、易调试；
        - 子回测可并行（暂未启用，留给未来）；
        - 组合指标在数学定义上是"专业"的，与 buy-and-hold 基准对比有意义。

    局限：
        - 不支持跨标的的资金调度（如卖出 A 后用回款买入 B）；
        - 子回测各自独立 cash buckets，"未交易资金"也按现金计入组合净值。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import backtrader as bt

from backtest.feed import load_backtrader_data
from backtest.metrics import (
    PerformanceReport,
    analyze_performance,
    attach_analyzers,
    build_equity_series,
    metrics_from_equity,
)

logger = logging.getLogger(__name__)

# A 股最小交易单位：100 股 / 手
MIN_LOT = 100


@dataclass(frozen=True)
class StockSpec:
    """组合中单只标的的规格.

    可选 ``strategy_cls`` / ``strategy_params``：当组合中不同标的需要使用不同策略
    时（多策略组合），逐桶覆盖默认 ``strategy_cls``；缺省则沿用顶层策略。
    """

    code: str
    name: str
    start_date: str
    end_date: str
    weight: float = 1.0  # 相对权重，最终会被归一化
    strategy_cls: type[bt.Strategy] | None = None
    strategy_params: dict[str, Any] | None = None


@dataclass(frozen=True)
class StockResult:
    """单只标的的子回测结果."""

    spec: StockSpec
    allocated_cash: float
    final_value: float
    report: PerformanceReport
    equity: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def pnl(self) -> float:
        return self.final_value - self.allocated_cash

    @property
    def return_pct(self) -> float:
        if self.allocated_cash <= 0:
            return 0.0
        return (self.final_value - self.allocated_cash) / self.allocated_cash * 100.0


@dataclass(frozen=True)
class SkippedStock:
    """因资金不足 1 手而被跳过的标的."""

    code: str
    name: str
    allocated_cash: float
    min_required: float
    reason: str


@dataclass(frozen=True)
class PortfolioReport:
    """组合级绩效汇总（基于组合 daily 净值序列计算的"真"指标）."""

    initial_cash: float
    final_value: float
    total_return_pct: float
    # 真组合层级指标（基于组合 daily portfolio_value 序列重算）
    portfolio_max_drawdown_pct: float
    portfolio_sharpe: float
    portfolio_sortino: float
    portfolio_volatility_pct: float
    total_trades: int
    stocks: tuple[StockResult, ...] = field(default_factory=tuple)
    skipped: tuple[SkippedStock, ...] = field(default_factory=tuple)
    # 组合 daily equity 序列 [{date, value}]
    equity: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def pnl(self) -> float:
        return self.final_value - self.initial_cash

    # --- 向后兼容别名（旧字段名保留为只读属性） --- #
    @property
    def weighted_max_drawdown_pct(self) -> float:
        return self.portfolio_max_drawdown_pct

    @property
    def weighted_sharpe(self) -> float:
        return self.portfolio_sharpe


# ---------------------------------------------------------------------- #
# 内部工具
# ---------------------------------------------------------------------- #
def _normalize_weights(specs: list[StockSpec]) -> list[float]:
    """把 specs 中的相对权重归一化为合计为 1 的列表."""
    weights = [max(0.0, s.weight) for s in specs]
    total = sum(weights)
    if total <= 0:
        return [1.0 / len(specs)] * len(specs)
    return [w / total for w in weights]


def _peek_first_close(spec: StockSpec) -> float | None:
    """探查标的起始日附近的收盘价，用于"分配资金 < 1 手"预检查.

    出错时返回 None（让上层回退到尝试性下单）。
    """
    try:
        feed = load_backtrader_data(
            stock_code=spec.code,
            start_date=spec.start_date,
            end_date=spec.end_date,
            name=spec.code,
        )
        # AStockData 内部 dataname 是已加载的 DataFrame
        df = getattr(feed, "p", None) and feed.p.dataname
        if df is None or len(df) == 0:
            return None
        return float(df["close"].iloc[0])
    except Exception:  # noqa: BLE001
        return None


def _run_single_stock(
    strategy_cls: type[bt.Strategy],
    spec: StockSpec,
    cash: float,
    commission: float,
    risk_free_rate: float,
    strategy_params: dict[str, Any] | None,
    slippage_pct: float = 0.0,
) -> StockResult:
    """独立跑一只股票的回测；返回带 equity 序列的 StockResult."""
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(cash)
    cerebro.broker.setcommission(commission=commission)
    if slippage_pct > 0:
        # 滑点 = 成交价相对参考价的偏差比例（A 股流动性较好的大盘股约 5–10bps）
        cerebro.broker.set_slippage_perc(perc=slippage_pct)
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
    equity = build_equity_series(results[0], initial_value=cash)
    return StockResult(
        spec=spec,
        allocated_cash=cash,
        final_value=final_value,
        report=report,
        equity=tuple(equity),
    )


def _zero_result(spec: StockSpec, cash: float) -> StockResult:
    """构造"零交易"的 StockResult（用于失败 / 跳过的桶）."""
    return StockResult(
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
        equity=tuple(),
    )


def _merge_equity_curves(
    results: list[StockResult],
    initial_cash: float,
) -> list[dict[str, Any]]:
    """把多只 StockResult.equity 按日期对齐合并为组合 daily 净值序列.

    缺失某只股票当日数据时按上一次值 forward-fill；首日尚无 fill 时用该桶的
    ``allocated_cash``（等同于"还没开始交易，全在现金"）。
    """
    if not results:
        return []
    # union of all dates
    date_set: set[str] = set()
    for r in results:
        for pt in r.equity:
            date_set.add(pt["date"])
    if not date_set:
        # 全空（可能没数据 / 失败回退）—— 用单点 [initial]
        return [{"date": "init", "value": float(initial_cash)}]
    sorted_dates = sorted(date_set)
    # 按桶 forward-fill
    out: list[dict[str, Any]] = []
    last_value: dict[str, float] = {r.spec.code: r.allocated_cash for r in results}
    indexes: dict[str, int] = {r.spec.code: 0 for r in results}
    for d in sorted_dates:
        for r in results:
            i = indexes[r.spec.code]
            while i < len(r.equity) and r.equity[i]["date"] <= d:
                last_value[r.spec.code] = float(r.equity[i]["value"])
                i += 1
            indexes[r.spec.code] = i
        total = sum(last_value.values())
        out.append({"date": d, "value": round(total, 4)})
    return out


# ---------------------------------------------------------------------- #
# 对外入口
# ---------------------------------------------------------------------- #
def run_portfolio_backtest(
    strategy_cls: type[bt.Strategy],
    stocks: list[StockSpec],
    initial_cash: float = 300_000.0,
    commission: float = 2.5e-4,
    risk_free_rate: float = 0.02,
    strategy_params: dict[str, Any] | None = None,
    skip_below_min_lot: bool = True,
    slippage_pct: float = 0.0,
) -> PortfolioReport:
    """组合回测：把 ``initial_cash`` 按权重分配给多只股票，独立跑回测后汇总.

    :param strategy_cls: 应用到每只股票的同一个策略类。
    :param stocks: 多只标的，``weight`` 字段决定资金分配比例（自动归一化）。
    :param initial_cash: 组合总初始资金。
    :param commission: 单边手续费率。
    :param risk_free_rate: 用于夏普比率。
    :param strategy_params: 注入到策略的其他参数（如 ``{"fast": 5, "slow": 20}``）。
    :param skip_below_min_lot: 当某只股票的分配资金 < 1 手价格时，跳过该桶
        （计入 ``skipped`` 列表）。默认 True；设为 False 可关闭检查（调试 / 测试用）。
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
    skipped: list[SkippedStock] = []
    multi_strat = any(s.strategy_cls is not None for s in stocks)
    if multi_strat:
        logger.info(
            "  ↳ 多策略组合模式 — 各桶可独立指定策略 / 参数"
        )
    for spec, cash in zip(stocks, cash_alloc):
        # A 股 100 股粒度预检查：分配资金 < 1 手价格 → 跳过该桶
        if skip_below_min_lot:
            first_close = _peek_first_close(spec)
            if first_close is not None and first_close > 0:
                min_required = first_close * MIN_LOT
                if cash < min_required:
                    msg = (
                        f"分配资金 ¥{cash:,.0f} 不足 1 手 "
                        f"(¥{first_close:.2f} × {MIN_LOT} = ¥{min_required:,.0f})"
                    )
                    logger.warning("跳过 %s(%s): %s", spec.name, spec.code, msg)
                    skipped.append(
                        SkippedStock(
                            code=spec.code,
                            name=spec.name,
                            allocated_cash=cash,
                            min_required=min_required,
                            reason=msg,
                        )
                    )
                    results.append(_zero_result(spec, cash))
                    continue
        try:
            # 多策略组合：每桶可独立覆盖策略类 / 参数
            effective_cls = spec.strategy_cls or strategy_cls
            if spec.strategy_params is not None:
                # 桶级 params 完全替换全局 params
                effective_params = dict(spec.strategy_params)
            else:
                effective_params = strategy_params
            r = _run_single_stock(
                strategy_cls=effective_cls,
                spec=spec,
                cash=cash,
                commission=commission,
                risk_free_rate=risk_free_rate,
                strategy_params=effective_params,
                slippage_pct=slippage_pct,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "标的 %s(%s) 回测失败，分配资金计入闲置: %s",
                spec.name,
                spec.code,
                exc,
            )
            r = _zero_result(spec, cash)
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
    total_trades = sum(r.report.total_trades for r in results)

    # 组合 daily 净值序列（按日期对齐合并）
    equity = _merge_equity_curves(results, initial_cash)
    # 真组合层级指标（基于这条 equity 序列重算）
    pm = metrics_from_equity(equity, risk_free_rate=risk_free_rate)

    return PortfolioReport(
        initial_cash=initial_cash,
        final_value=final_value,
        total_return_pct=total_return,
        portfolio_max_drawdown_pct=pm["max_drawdown_pct"],
        portfolio_sharpe=pm["sharpe_ratio"],
        portfolio_sortino=pm["sortino_ratio"],
        portfolio_volatility_pct=pm["volatility_pct"],
        total_trades=total_trades,
        stocks=tuple(results),
        skipped=tuple(skipped),
        equity=tuple(equity),
    )


def format_portfolio_report(report: PortfolioReport) -> str:
    """渲染组合报告为定宽表格字符串."""
    lines = [
        "==================== 组合回测汇总 ====================",
        f"  初始资金        : {report.initial_cash:>14,.2f}",
        f"  期末净值        : {report.final_value:>14,.2f}",
        f"  组合收益率(%)   : {report.total_return_pct:>14.2f}",
        f"  最大回撤(%)     : {report.portfolio_max_drawdown_pct:>14.2f}",
        f"  夏普比率        : {report.portfolio_sharpe:>14.2f}",
        f"  Sortino         : {report.portfolio_sortino:>14.2f}",
        f"  波动率(%)       : {report.portfolio_volatility_pct:>14.2f}",
        f"  总交易次数      : {report.total_trades:>14d}",
    ]
    if report.skipped:
        lines.append(f"  已跳过(< 1 手) : {len(report.skipped):>14d}")
    lines += [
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
    if report.skipped:
        lines.append("")
        lines.append("  已跳过：")
        for s in report.skipped:
            lines.append(
                f"    {s.name}({s.code}): {s.reason}"
            )
    lines.append("=" * 56)
    return "\n".join(lines)


__all__ = [
    "MIN_LOT",
    "StockSpec",
    "StockResult",
    "SkippedStock",
    "PortfolioReport",
    "run_portfolio_backtest",
    "format_portfolio_report",
]
