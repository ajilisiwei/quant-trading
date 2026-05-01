"""回测演示：在同一支股票上跑两种策略并对比绩效.

运行::

    cd /Users/daiweiwei/workbench/ai/quant-trading
    python -m examples.run_backtest

流程：

1. 加载本地行情（缺失时自动下载）；
2. 用 :class:`SmaCross` 跑一次回测；
3. 用 :class:`MeanReversion` 再跑一次；
4. 打印详细交易日志 + 绩效对比表格。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import backtrader as bt

from backtest.feed import load_backtrader_data
from backtest.metrics import (
    PerformanceReport,
    analyze_performance,
    attach_analyzers,
    format_report,
)
from strategies.mean_reversion import MeanReversion
from strategies.sma_cross import SmaCross

# ---------------------------------------------------------------------- #
# 回测配置
# ---------------------------------------------------------------------- #
INITIAL_CASH: float = 100_000.0   # 初始资金 10 万
COMMISSION: float = 2.5e-4        # 手续费万 2.5（双边都收）
STAKE: int = 100                  # 每笔 100 股
RISK_FREE_RATE: float = 0.02      # 年化 2% 无风险利率


@dataclass(frozen=True)
class StockSpec:
    """回测对象."""

    code: str
    name: str
    start_date: str
    end_date: str


DEFAULT_TARGET = StockSpec(
    # 选用单价较低的股票，确保 10 万本金 + 100 股的成本可以成交
    code="000001",
    name="平安银行",
    start_date="20250101",
    end_date="20251231",
)


# ---------------------------------------------------------------------- #
# 工具
# ---------------------------------------------------------------------- #
def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # backtrader 自身打印较多 indicator 日志，降级为 WARNING
    logging.getLogger("backtrader").setLevel(logging.WARNING)


def _build_cerebro(strategy_cls: type[bt.Strategy], target: StockSpec) -> bt.Cerebro:
    """构造一个 Cerebro 引擎，注入数据/策略/资金/手续费/Analyzer."""
    cerebro = bt.Cerebro()
    feed = load_backtrader_data(
        stock_code=target.code,
        start_date=target.start_date,
        end_date=target.end_date,
        name=target.code,
    )
    cerebro.adddata(feed, name=target.code)
    cerebro.addstrategy(strategy_cls, stake=STAKE)
    cerebro.broker.setcash(INITIAL_CASH)
    cerebro.broker.setcommission(commission=COMMISSION)
    attach_analyzers(cerebro, risk_free_rate=RISK_FREE_RATE)
    return cerebro


def _run_one(
    strategy_cls: type[bt.Strategy],
    label: str,
    target: StockSpec,
) -> PerformanceReport:
    """跑一次回测并返回绩效报表."""
    log = logging.getLogger(__name__)
    log.info("=" * 60)
    log.info(">>> 启动回测: %s | 标的=%s(%s) 区间=%s~%s",
             label, target.name, target.code, target.start_date, target.end_date)
    log.info("=" * 60)

    cerebro = _build_cerebro(strategy_cls, target)
    initial_value = cerebro.broker.getvalue()
    results = cerebro.run()
    final_value = cerebro.broker.getvalue()

    strategy = results[0]
    report = analyze_performance(
        strategy=strategy,
        initial_cash=initial_value,
        final_value=final_value,
        risk_free_rate=RISK_FREE_RATE,
    )
    log.info("\n" + format_report(label, report))
    return report


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def main() -> None:
    _setup_logging()
    log = logging.getLogger(__name__)

    target = DEFAULT_TARGET

    sma_report = _run_one(SmaCross, "SmaCross 双均线策略", target)
    mr_report = _run_one(MeanReversion, "MeanReversion 布林带均值回归策略", target)

    # ---- 汇总对比 ---------------------------------------------------- #
    log.info("")
    log.info("=" * 70)
    log.info("策略对比 — 标的: %s(%s) | 区间: %s ~ %s",
             target.name, target.code, target.start_date, target.end_date)
    log.info("=" * 70)
    header = (
        f"{'策略':<28}{'总收益(%)':>12}{'年化(%)':>12}"
        f"{'最大回撤(%)':>14}{'夏普':>10}{'交易':>8}{'胜率(%)':>10}"
    )
    log.info(header)
    log.info("-" * 70)
    for label, rep in [("SmaCross", sma_report), ("MeanReversion", mr_report)]:
        log.info(
            "%-28s%12.2f%12.2f%14.2f%10.2f%8d%10.2f",
            label,
            rep.total_return_pct,
            rep.annual_return_pct,
            rep.max_drawdown_pct,
            rep.sharpe_ratio,
            rep.total_trades,
            rep.win_rate,
        )
    log.info("=" * 70)


if __name__ == "__main__":
    main()
