"""examples.run_backtest 单元测试 (聚焦飞书集成与 TradeRecorder)."""

from __future__ import annotations

from unittest.mock import patch

import backtrader as bt
import numpy as np
import pandas as pd
import pytest

from backtest.feed import AStockData
from backtest.metrics import PerformanceReport
from examples import run_backtest as rb
from strategies.sma_cross import SmaCross


pytestmark = pytest.mark.unit


def _df(closes: list[float]) -> pd.DataFrame:
    n = len(closes)
    dates = pd.date_range("2026-01-02", periods=n, freq="B")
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


# ---------------------------------------------------------------------- #
# _TradeRecorder
# ---------------------------------------------------------------------- #
class TestTradeRecorder:
    def test_captures_executed_orders(self) -> None:
        # 三段式让 SmaCross 走完一次开平仓
        closes = (
            [12.0 - 0.05 * i for i in range(40)]
            + [10.0 + 0.30 * j for j in range(30)]
            + [19.0 - 0.30 * j for j in range(25)]
        )
        cerebro = bt.Cerebro()
        cerebro.broker.setcash(100_000.0)
        cerebro.adddata(AStockData(dataname=_df(closes), name="X"))
        cerebro.addstrategy(SmaCross, fast=5, slow=20, log_enabled=False)
        cerebro.addanalyzer(rb._TradeRecorder, _name="recorder")
        results = cerebro.run()
        trades = results[0].analyzers.recorder.get_analysis()
        assert len(trades) >= 2  # 至少一次 BUY + 一次 SELL
        sides = {t["side"] for t in trades}
        assert sides == {"BUY", "SELL"}
        for t in trades:
            assert isinstance(t["price"], float)
            assert isinstance(t["size"], int) and t["size"] > 0
            assert len(t["date"]) == 10  # YYYY-MM-DD


# ---------------------------------------------------------------------- #
# _push_to_feishu
# ---------------------------------------------------------------------- #
def _fake_run() -> rb.BacktestRun:
    report = PerformanceReport(
        total_return_pct=12.34,
        annual_return_pct=8.0,
        max_drawdown_pct=4.5,
        sharpe_ratio=1.4,
        win_rate=55.0,
        total_trades=4,
        avg_holding_days=7.5,
        initial_cash=100_000.0,
        final_value=112_340.0,
    )
    trades = [
        {"date": "2026-01-08", "side": "BUY", "price": 10.5, "size": 100},
        {"date": "2026-02-08", "side": "SELL", "price": 11.5, "size": 100},
    ]
    return rb.BacktestRun(label="SmaCross", report=report, trades=trades)


class TestPushToFeishu:
    def test_skips_without_webhook(self) -> None:
        run = _fake_run()
        target = rb.StockSpec(code="000001", name="平安银行", start_date="20260101", end_date="20261231")
        with (
            patch.object(rb, "get_webhook_url", return_value=""),
            patch.object(rb, "send_backtest_report") as mocked,
        ):
            rb._push_to_feishu(run, target)
        mocked.assert_not_called()

    def test_pushes_when_webhook_configured(self) -> None:
        run = _fake_run()
        target = rb.StockSpec(code="000001", name="平安银行", start_date="20260101", end_date="20261231")
        with (
            patch.object(rb, "get_webhook_url", return_value="https://x"),
            patch.object(rb, "send_backtest_report", return_value=True) as mocked,
        ):
            rb._push_to_feishu(run, target)
        mocked.assert_called_once()
        kwargs = mocked.call_args.kwargs
        assert kwargs["strategy_name"] == "SmaCross"
        assert "000001" in kwargs["stock_code"]
        assert kwargs["report_data"]["total_return_pct"] == 12.34
        assert len(kwargs["trades"]) == 2

    def test_logs_failure_without_raising(self) -> None:
        run = _fake_run()
        target = rb.StockSpec(code="000001", name="X", start_date="20260101", end_date="20261231")
        with (
            patch.object(rb, "get_webhook_url", return_value="https://x"),
            patch.object(rb, "send_backtest_report", return_value=False),
        ):
            # 不应抛异常
            rb._push_to_feishu(run, target)
