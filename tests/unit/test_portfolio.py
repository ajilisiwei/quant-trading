"""backtest.portfolio 单元测试."""

from __future__ import annotations

from unittest.mock import patch

import backtrader as bt
import numpy as np
import pandas as pd
import pytest

from backtest import portfolio as pf
from backtest.feed import AStockData
from backtest.metrics import PerformanceReport
from strategies.sma_cross import SmaCross

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# _normalize_weights
# ---------------------------------------------------------------------- #
def _spec(code: str, weight: float = 1.0) -> pf.StockSpec:
    return pf.StockSpec(
        code=code,
        name=f"name-{code}",
        start_date="20250101",
        end_date="20251231",
        weight=weight,
    )


class TestNormalizeWeights:
    def test_equal_weights(self) -> None:
        specs = [_spec("A"), _spec("B"), _spec("C")]
        ws = pf._normalize_weights(specs)
        assert ws == pytest.approx([1 / 3, 1 / 3, 1 / 3])

    def test_proportional_weights(self) -> None:
        specs = [_spec("A", 1.0), _spec("B", 3.0)]
        ws = pf._normalize_weights(specs)
        assert ws == pytest.approx([0.25, 0.75])

    def test_sum_to_one(self) -> None:
        specs = [_spec(c, w) for c, w in zip("ABCD", [0.2, 0.3, 0.4, 0.1])]
        assert sum(pf._normalize_weights(specs)) == pytest.approx(1.0)

    def test_zero_weights_falls_back_to_equal(self) -> None:
        specs = [_spec("A", 0.0), _spec("B", 0.0)]
        ws = pf._normalize_weights(specs)
        assert ws == [0.5, 0.5]

    def test_negative_weights_clamped_to_zero(self) -> None:
        specs = [_spec("A", -1.0), _spec("B", 1.0)]
        ws = pf._normalize_weights(specs)
        assert ws == [0.0, 1.0]


# ---------------------------------------------------------------------- #
# StockResult helpers
# ---------------------------------------------------------------------- #
class TestStockResult:
    def test_pnl_and_return_pct(self) -> None:
        spec = _spec("A")
        report = PerformanceReport(
            total_return_pct=10.0,
            annual_return_pct=10.0,
            max_drawdown_pct=2.0,
            sharpe_ratio=1.0,
            win_rate=50.0,
            total_trades=2,
            avg_holding_days=5.0,
            initial_cash=10_000.0,
            final_value=11_000.0,
        )
        r = pf.StockResult(
            spec=spec, allocated_cash=10_000.0, final_value=11_000.0, report=report
        )
        assert r.pnl == pytest.approx(1_000.0)
        assert r.return_pct == pytest.approx(10.0)

    def test_zero_alloc_returns_zero_pct(self) -> None:
        spec = _spec("A")
        report = PerformanceReport(
            total_return_pct=0.0, annual_return_pct=0.0, max_drawdown_pct=0.0,
            sharpe_ratio=0.0, win_rate=0.0, total_trades=0, avg_holding_days=0.0,
            initial_cash=0.0, final_value=0.0,
        )
        r = pf.StockResult(spec=spec, allocated_cash=0.0, final_value=0.0, report=report)
        assert r.return_pct == 0.0


# ---------------------------------------------------------------------- #
# run_portfolio_backtest 集成
# ---------------------------------------------------------------------- #
def _df_from_closes(closes: list[float]) -> pd.DataFrame:
    n = len(closes)
    dates = pd.date_range("2025-01-02", periods=n, freq="B")
    arr = np.array(closes, dtype=float)
    df = pd.DataFrame(
        {
            "open": arr,
            "high": arr * 1.005,
            "low": arr * 0.995,
            "close": arr,
            "volume": np.full(n, 1_000_000.0),
        },
        index=dates,
    )
    df.index.name = "date"
    return df


def _trending_closes() -> list[float]:
    return (
        [12.0 - 0.05 * i for i in range(40)]
        + [10.0 + 0.30 * j for j in range(30)]
        + [19.0 - 0.30 * j for j in range(25)]
    )


def _flat_closes(n: int = 60) -> list[float]:
    return [10.0] * n


class TestRunPortfolioBacktest:
    def test_empty_stocks_raises(self) -> None:
        with pytest.raises(ValueError, match="stocks"):
            pf.run_portfolio_backtest(strategy_cls=SmaCross, stocks=[])

    def test_zero_cash_raises(self) -> None:
        with pytest.raises(ValueError, match="initial_cash"):
            pf.run_portfolio_backtest(
                strategy_cls=SmaCross, stocks=[_spec("A")], initial_cash=0
            )

    def test_equal_weight_allocation(self) -> None:
        df = _df_from_closes(_flat_closes(60))

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        specs = [_spec("A"), _spec("B"), _spec("C")]
        with patch.object(pf, "load_backtrader_data", side_effect=fake_loader):
            report = pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=specs,
                initial_cash=300_000.0,
                strategy_params={"fast": 5, "slow": 20},
            )
        # 平稳数据，不应触发交易；最终净值应等于初始资金
        assert report.initial_cash == 300_000.0
        assert report.final_value == pytest.approx(300_000.0, rel=1e-6)
        assert report.total_return_pct == pytest.approx(0.0, abs=1e-6)
        assert report.total_trades == 0
        assert len(report.stocks) == 3
        for r in report.stocks:
            assert r.allocated_cash == pytest.approx(100_000.0)

    def test_custom_weights(self) -> None:
        df = _df_from_closes(_flat_closes(60))

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        specs = [_spec("A", 1.0), _spec("B", 3.0)]
        with patch.object(pf, "load_backtrader_data", side_effect=fake_loader):
            report = pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=specs,
                initial_cash=400_000.0,
                strategy_params={"fast": 5, "slow": 20},
            )
        assert report.stocks[0].allocated_cash == pytest.approx(100_000.0)
        assert report.stocks[1].allocated_cash == pytest.approx(300_000.0)

    def test_per_stock_strategy_overrides_default(self) -> None:
        """多策略组合：单桶 strategy_cls 覆盖默认 strategy_cls."""
        from strategies.mean_reversion import MeanReversion

        df = _df_from_closes(_flat_closes(60))

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        # B 桶强制使用 MeanReversion，A 桶沿用 SmaCross
        specs = [
            _spec("A", 1.0),
            pf.StockSpec(
                code="B",
                name="name-B",
                start_date="20250101",
                end_date="20251231",
                weight=1.0,
                strategy_cls=MeanReversion,
                strategy_params={"period": 20, "devfactor": 2.0, "stake": 100},
            ),
        ]
        # 用 spy 包一下 _run_single_stock 看每桶实际跑的策略类
        seen_classes: list[type] = []
        original = pf._run_single_stock

        def spy(*args, **kwargs):
            seen_classes.append(kwargs.get("strategy_cls"))
            return original(*args, **kwargs)

        with (
            patch.object(pf, "load_backtrader_data", side_effect=fake_loader),
            patch.object(pf, "_run_single_stock", side_effect=spy),
        ):
            pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=specs,
                initial_cash=200_000.0,
                strategy_params={"fast": 5, "slow": 20},
            )
        assert seen_classes[0] is SmaCross
        assert seen_classes[1] is MeanReversion

    def test_slippage_pct_reduces_returns_on_trending_data(self) -> None:
        """滑点开启后，触发交易的策略应至少不优于无滑点版本（通常更差）。

        用一个会触发买卖的趋势序列对比"无滑点"与"100bps 滑点"两次回测，
        断言带滑点版本的 final_value <= 无滑点版本（带等号容忍数值噪声）。
        """
        df = _df_from_closes(_trending_closes())

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        specs = [_spec("A")]
        with patch.object(pf, "load_backtrader_data", side_effect=fake_loader):
            r_no_slip = pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=specs,
                initial_cash=100_000.0,
                strategy_params={"fast": 5, "slow": 20},
                slippage_pct=0.0,
            )
            r_slip = pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=specs,
                initial_cash=100_000.0,
                strategy_params={"fast": 5, "slow": 20},
                slippage_pct=0.01,  # 故意放大到 1% 让差异显著
            )
        # 滑点版本应不优于无滑点版本（通常更差，等号兜住数值噪声）
        assert r_slip.final_value <= r_no_slip.final_value + 1e-3
        # 至少有一笔交易，否则该测试无意义
        assert r_no_slip.total_trades > 0

    def test_failure_isolated_to_single_stock(self) -> None:
        df = _df_from_closes(_flat_closes(60))
        calls = {"n": 0}

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("simulated")
            return AStockData(dataname=df, name=stock_code)

        specs = [_spec("A"), _spec("B"), _spec("C")]
        with patch.object(pf, "load_backtrader_data", side_effect=fake_loader):
            report = pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=specs,
                initial_cash=300_000.0,
                strategy_params={"fast": 5, "slow": 20},
            )
        # 失败的桶 final_value == allocated_cash，零收益
        failed = report.stocks[1]
        assert failed.final_value == pytest.approx(failed.allocated_cash)
        # 其他桶继续运行
        assert report.total_return_pct == pytest.approx(0.0, abs=1e-6)

    def test_trending_data_yields_trades(self) -> None:
        df = _df_from_closes(_trending_closes())

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        with patch.object(pf, "load_backtrader_data", side_effect=fake_loader):
            report = pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=[_spec("A"), _spec("B")],
                initial_cash=200_000.0,
                strategy_params={"fast": 5, "slow": 20},
            )
        assert report.total_trades >= 2  # 每只至少一次开平仓


# ---------------------------------------------------------------------- #
# format_portfolio_report
# ---------------------------------------------------------------------- #
class TestFormatPortfolioReport:
    def test_renders_table(self) -> None:
        df = _df_from_closes(_flat_closes(60))

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        with patch.object(pf, "load_backtrader_data", side_effect=fake_loader):
            report = pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=[_spec("A"), _spec("B")],
                initial_cash=200_000.0,
                strategy_params={"fast": 5, "slow": 20},
            )
        text = pf.format_portfolio_report(report)
        assert "组合回测" in text
        assert "name-A" in text
        assert "name-B" in text


# ---------------------------------------------------------------------- #
# Phase A · 真组合指标（基于组合 daily 净值序列）
# ---------------------------------------------------------------------- #
class TestPortfolioMetrics:
    def test_portfolio_metrics_fields_exist(self) -> None:
        df = _df_from_closes(_trending_closes())

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        specs = [_spec("A"), _spec("B")]
        with patch.object(pf, "load_backtrader_data", side_effect=fake_loader), \
             patch.object(pf, "_peek_first_close", return_value=None):
            report = pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=specs,
                initial_cash=200_000.0,
                strategy_params={"fast": 5, "slow": 20},
                skip_below_min_lot=False,
            )
        assert len(report.equity) > 0
        assert hasattr(report, "portfolio_sharpe")
        assert hasattr(report, "portfolio_sortino")
        assert hasattr(report, "portfolio_volatility_pct")
        assert hasattr(report, "portfolio_max_drawdown_pct")
        # 旧字段别名（向后兼容）
        assert report.weighted_sharpe == report.portfolio_sharpe
        assert report.weighted_max_drawdown_pct == report.portfolio_max_drawdown_pct

    def test_skipped_when_allocation_below_min_lot(self) -> None:
        df = _df_from_closes([1500.0] * 30)

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        specs = [_spec("EXPENSIVE_A"), _spec("EXPENSIVE_B")]
        with patch.object(pf, "load_backtrader_data", side_effect=fake_loader):
            report = pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=specs,
                initial_cash=200_000.0,
                strategy_params={"fast": 5, "slow": 20},
                skip_below_min_lot=True,
            )
        assert len(report.skipped) == 2
        assert report.skipped[0].min_required == 150_000.0
        assert "不足 1 手" in report.skipped[0].reason
        assert report.final_value == pytest.approx(200_000.0)

    def test_equity_series_returned(self) -> None:
        df = _df_from_closes(_trending_closes())

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        specs = [_spec("A"), _spec("B")]
        with patch.object(pf, "load_backtrader_data", side_effect=fake_loader), \
             patch.object(pf, "_peek_first_close", return_value=None):
            report = pf.run_portfolio_backtest(
                strategy_cls=SmaCross,
                stocks=specs,
                initial_cash=200_000.0,
                strategy_params={"fast": 5, "slow": 20},
                skip_below_min_lot=False,
            )
        assert len(report.equity) >= 30
        assert all("date" in p and "value" in p for p in report.equity)
        assert report.equity[-1]["value"] == pytest.approx(report.final_value, rel=0.01)
