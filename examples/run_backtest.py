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
from signals.feishu import get_webhook_url, send_backtest_report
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


@dataclass(frozen=True)
class BacktestRun:
    """单次回测的输出."""

    label: str
    report: PerformanceReport
    trades: list[dict]


class _TradeRecorder(bt.Analyzer):
    """收集每笔成交，便于推送到飞书报告中."""

    def __init__(self) -> None:
        self.trades: list[dict] = []

    def notify_order(self, order: bt.Order) -> None:
        if order.status != order.Completed:
            return
        side = "BUY" if order.isbuy() else "SELL"
        dt = bt.num2date(order.executed.dt).strftime("%Y-%m-%d")
        self.trades.append(
            {
                "date": dt,
                "side": side,
                "price": float(order.executed.price),
                "size": int(abs(order.executed.size)),
            }
        )

    def get_analysis(self) -> list[dict]:
        return list(self.trades)


def _run_one(
    strategy_cls: type[bt.Strategy],
    label: str,
    target: StockSpec,
) -> BacktestRun:
    """跑一次回测并返回 (绩效报表, 成交明细)."""
    log = logging.getLogger(__name__)
    log.info("=" * 60)
    log.info(">>> 启动回测: %s | 标的=%s(%s) 区间=%s~%s",
             label, target.name, target.code, target.start_date, target.end_date)
    log.info("=" * 60)

    cerebro = _build_cerebro(strategy_cls, target)
    cerebro.addanalyzer(_TradeRecorder, _name="trade_recorder")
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
    trades = strategy.analyzers.trade_recorder.get_analysis()
    log.info("\n" + format_report(label, report))
    return BacktestRun(label=label, report=report, trades=trades)


def _push_to_feishu(run: BacktestRun, target: StockSpec) -> None:
    """将单次回测结果推送到飞书；未配置 Webhook 时静默跳过."""
    log = logging.getLogger(__name__)
    if not get_webhook_url():
        log.info("未配置飞书 Webhook (QT_FEISHU_WEBHOOK)，跳过 %s 报告推送", run.label)
        return

    ok = send_backtest_report(
        report_data=run.report.as_dict(),
        trades=run.trades,
        strategy_name=run.label,
        stock_code=f"{target.code} {target.name}",
    )
    log.info("飞书推送 [%s]: %s", run.label, "成功" if ok else "失败")


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def main(push_feishu: bool = True) -> None:
    _setup_logging()
    log = logging.getLogger(__name__)

    target = DEFAULT_TARGET

    sma_run = _run_one(SmaCross, "SmaCross 双均线策略", target)
    mr_run = _run_one(MeanReversion, "MeanReversion 布林带均值回归策略", target)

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
    for run in (sma_run, mr_run):
        rep = run.report
        log.info(
            "%-28s%12.2f%12.2f%14.2f%10.2f%8d%10.2f",
            run.label,
            rep.total_return_pct,
            rep.annual_return_pct,
            rep.max_drawdown_pct,
            rep.sharpe_ratio,
            rep.total_trades,
            rep.win_rate,
        )
    log.info("=" * 70)

    # ---- 飞书推送 ---------------------------------------------------- #
    if push_feishu:
        for run in (sma_run, mr_run):
            _push_to_feishu(run, target)


if __name__ == "__main__":
    main()
