"""策略 + 回测引擎集成（用合成数据，不依赖网络/磁盘）.

通过构造确定性的价格序列驱动 Backtrader，验证策略和指标计算逻辑。
"""

from __future__ import annotations

import math

import backtrader as bt
import numpy as np
import pandas as pd
import pytest

from backtest.feed import AStockData
from backtest.metrics import (
    PerformanceReport,
    analyze_performance,
    attach_analyzers,
)
from strategies.donchian import DonchianBreakout
from strategies.macd import Macd
from strategies.mean_reversion import MeanReversion
from strategies.sma_cross import SmaCross


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# 数据合成
# ---------------------------------------------------------------------- #
def _df_from_closes(closes: list[float]) -> pd.DataFrame:
    """从一组 close 价格生成完整的 OHLCV DataFrame."""
    n = len(closes)
    dates = pd.date_range("2025-01-02", periods=n, freq="B")
    closes_arr = np.array(closes, dtype=float)
    df = pd.DataFrame(
        {
            "open": closes_arr,
            "high": closes_arr * 1.005,
            "low": closes_arr * 0.995,
            "close": closes_arr,
            "volume": np.full(n, 1_000_000.0),
        },
        index=dates,
    )
    df.index.name = "date"
    return df


def _run_strategy(
    strategy_cls: type[bt.Strategy],
    closes: list[float],
    *,
    initial_cash: float = 100_000.0,
    **strategy_kwargs,
) -> tuple[bt.Strategy, float]:
    """跑一次回测，返回 (策略实例, 最终净值)."""
    df = _df_from_closes(closes)
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_cash)
    cerebro.broker.setcommission(commission=0.00025)
    cerebro.adddata(AStockData(dataname=df, name="TEST"))
    cerebro.addstrategy(strategy_cls, **strategy_kwargs)
    attach_analyzers(cerebro)
    results = cerebro.run()
    return results[0], cerebro.broker.getvalue()


# ---------------------------------------------------------------------- #
# SmaCross
# ---------------------------------------------------------------------- #
class TestSmaCross:
    def test_buys_on_uptrend_then_sells_on_pullback(self) -> None:
        # 三段式：先小幅下跌让 fast 跌破 slow → 上涨触发金叉 → 下跌触发死叉
        closes = (
            [12.0 - 0.05 * i for i in range(40)]    # 12 → 10
            + [10.0 + 0.30 * j for j in range(30)]  # 10 → 19
            + [19.0 - 0.30 * j for j in range(25)]  # 19 → 11.5
        )
        strat, final = _run_strategy(
            SmaCross, closes, fast=5, slow=20, stake=100, log_enabled=False
        )
        trade_stats = strat.analyzers.trades.get_analysis()
        # 应至少有一次完整闭合的交易
        assert int(trade_stats.get("total", {}).get("closed", 0)) >= 1
        # 回测结束后不应仍在持仓
        assert strat.position.size == 0
        # 完整捕捉到上涨段，理应录得正收益
        assert final > 100_000.0

    def test_no_trades_on_flat_series(self) -> None:
        closes = [10.0] * 60
        strat, final = _run_strategy(
            SmaCross, closes, fast=5, slow=20, log_enabled=False
        )
        trade_stats = strat.analyzers.trades.get_analysis()
        assert int(trade_stats.get("total", {}).get("total", 0)) == 0
        assert final == pytest.approx(100_000.0, abs=1.0)

    def test_param_validation_via_init(self) -> None:
        # SmaCross 默认参数即应可实例化（通过 cerebro.addstrategy 验证更稳）
        cerebro = bt.Cerebro()
        cerebro.broker.setcash(100_000.0)
        df = _df_from_closes([10.0] * 30)
        cerebro.adddata(AStockData(dataname=df, name="X"))
        cerebro.addstrategy(SmaCross, fast=3, slow=8, log_enabled=False)
        # 不应抛异常
        cerebro.run()


# ---------------------------------------------------------------------- #
# MeanReversion
# ---------------------------------------------------------------------- #
class TestMeanReversion:
    def test_triggers_buy_on_dip_below_lower_band(self) -> None:
        # 平稳 + 单日深跌 + 立即反弹回均线
        flat = [10.0] * 22
        dip = [7.0]  # 远低于下轨（2σ 下方）
        recover = [10.0 + 0.05 * i for i in range(1, 11)]
        closes = flat + dip + recover
        strat, _ = _run_strategy(
            MeanReversion,
            closes,
            period=20,
            devfactor=2.0,
            stake=100,
            log_enabled=False,
        )
        trade_stats = strat.analyzers.trades.get_analysis()
        assert int(trade_stats.get("total", {}).get("total", 0)) >= 1


# ---------------------------------------------------------------------- #
# Macd
# ---------------------------------------------------------------------- #
class TestMacd:
    def test_runs_without_error_on_flat_data(self) -> None:
        strat, final_value = _run_strategy(
            Macd,
            [10.0] * 60,
            fast=12,
            slow=26,
            signal=9,
            stake=100,
            log_enabled=False,
        )
        # 平稳序列不应触发交易（MACD 长期 ≈ 0）
        trade_stats = strat.analyzers.trades.get_analysis()
        assert int(trade_stats.get("total", {}).get("total", 0)) == 0
        assert final_value == pytest.approx(100_000.0, rel=1e-9)

    def test_triggers_at_least_one_trade_on_recovery_pattern(self) -> None:
        # 先长期下跌（MACD 转负） → 反弹（MACD 上穿 signal）
        downtrend = [20.0 - 0.1 * i for i in range(50)]
        rebound = [15.0 + 0.3 * i for i in range(40)]
        closes = downtrend + rebound
        strat, _ = _run_strategy(
            Macd,
            closes,
            fast=12,
            slow=26,
            signal=9,
            stake=100,
            log_enabled=False,
        )
        trade_stats = strat.analyzers.trades.get_analysis()
        assert int(trade_stats.get("total", {}).get("total", 0)) >= 1


# ---------------------------------------------------------------------- #
# Donchian
# ---------------------------------------------------------------------- #
class TestDonchian:
    def test_no_trades_on_range_bound(self) -> None:
        # 严格震荡：始终在 [9.95, 10.05] 内 → 永远不会突破 20 日新高
        closes = [10.0 + (0.05 if i % 2 == 0 else -0.05) for i in range(60)]
        strat, _ = _run_strategy(
            DonchianBreakout,
            closes,
            entry_period=20,
            exit_period=10,
            stake=100,
            log_enabled=False,
        )
        trade_stats = strat.analyzers.trades.get_analysis()
        assert int(trade_stats.get("total", {}).get("total", 0)) == 0

    def test_triggers_on_breakout(self) -> None:
        # 横盘 → 显著突破上方
        flat = [10.0] * 30
        breakout = [10.0 + 0.3 * i for i in range(1, 21)]
        pullback = [16.0 - 0.4 * i for i in range(1, 25)]  # 跌破触发出场
        closes = flat + breakout + pullback
        strat, _ = _run_strategy(
            DonchianBreakout,
            closes,
            entry_period=20,
            exit_period=10,
            stake=100,
            log_enabled=False,
        )
        trade_stats = strat.analyzers.trades.get_analysis()
        # 至少一次完整开平
        assert int(trade_stats.get("total", {}).get("total", 0)) >= 1


# ---------------------------------------------------------------------- #
# Performance metrics
# ---------------------------------------------------------------------- #
class TestAnalyzePerformance:
    def test_returns_zero_trade_report(self) -> None:
        strat, final = _run_strategy(
            SmaCross, [10.0] * 60, fast=5, slow=20, log_enabled=False
        )
        report = analyze_performance(strat, initial_cash=100_000.0, final_value=final)
        assert isinstance(report, PerformanceReport)
        assert report.total_trades == 0
        assert report.win_rate == 0.0
        assert report.avg_holding_days == 0.0
        assert report.total_return_pct == pytest.approx(0.0, abs=0.01)

    def test_total_return_calculation(self) -> None:
        strat, _ = _run_strategy(
            SmaCross, [10.0] * 60, fast=5, slow=20, log_enabled=False
        )
        report = analyze_performance(strat, initial_cash=100_000.0, final_value=110_000.0)
        assert report.total_return_pct == pytest.approx(10.0, abs=0.001)

    def test_as_dict_keys(self) -> None:
        strat, final = _run_strategy(
            SmaCross, [10.0] * 60, fast=5, slow=20, log_enabled=False
        )
        report = analyze_performance(strat, initial_cash=100_000.0, final_value=final)
        d = report.as_dict()
        for key in (
            "total_return_pct",
            "annual_return_pct",
            "max_drawdown_pct",
            "sharpe_ratio",
            "win_rate",
            "total_trades",
            "avg_holding_days",
            "initial_cash",
            "final_value",
        ):
            assert key in d

    def test_safe_float_handles_nan(self) -> None:
        from backtest.metrics import _safe_float

        assert _safe_float(None) == 0.0
        assert _safe_float("not-a-number") == 0.0
        assert _safe_float(math.nan) == 0.0
        assert _safe_float(math.inf) == 0.0
        assert _safe_float("3.14") == pytest.approx(3.14)


class TestFormatReport:
    def test_renders_all_fields(self) -> None:
        from backtest.metrics import format_report

        report = PerformanceReport(
            total_return_pct=12.34,
            annual_return_pct=8.0,
            max_drawdown_pct=4.5,
            sharpe_ratio=1.4,
            win_rate=55.0,
            total_trades=10,
            avg_holding_days=7.5,
            initial_cash=100_000.0,
            final_value=112_340.0,
        )
        text = format_report("SmaCross/600519", report)
        assert "SmaCross/600519" in text
        assert "12.34" in text
        assert "112,340" in text  # 千分位格式
        assert "胜率" in text
