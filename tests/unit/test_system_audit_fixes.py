"""锁定系统审计发现的 6 个 bug 的修复，防止回归.

参见 ``tmp/qt-system-test/findings/`` 与 commit 历史.
"""
from __future__ import annotations

import math
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from strategies.dsl.compiler import compile_dsl
from strategies.dsl.evaluator import BrokerState, evaluate_dsl
from strategies.dsl.spec import StrategyDSL


def _base_dsl(**overrides):
    """构造最简单合法 DSL，便于测试在其上做变体."""
    base = {
        "name": "test",
        "applicable_codes": ["600506"],
        "entries": [{
            "when": {"all_of": [{"indicator": "rsi", "op": "<", "value": 30, "period": 14}]},
            "size_pct": 1.0, "label": "x",
        }],
        "exits": [{
            "when": {"all_of": [{"indicator": "rsi", "op": ">", "value": 70, "period": 14}]},
            "fraction": 1.0, "label": "y",
        }],
        "position_sizing": {"type": "pct_of_cash", "size": 0.95},
    }
    base.update(overrides)
    return base


# =================================================================== #
# Bug A: RSI/ATR/bollinger period=1 必须被拒
# =================================================================== #
class TestBugA_RSIPeriodValidation:
    def test_rsi_period_1_rejected(self):
        with pytest.raises(Exception, match="period 必须 ≥ 2"):
            StrategyDSL(**_base_dsl(entries=[{
                "when": {"all_of": [{"indicator": "rsi", "op": "<", "value": 30, "period": 1}]},
                "size_pct": 1.0, "label": "x",
            }]))

    def test_atr_period_1_rejected(self):
        with pytest.raises(Exception, match="period 必须 ≥ 2"):
            StrategyDSL(**_base_dsl(entries=[{
                "when": {"all_of": [{"indicator": "atr", "op": ">", "value": 0.5, "period": 1}]},
                "size_pct": 1.0, "label": "x",
            }]))

    def test_sma_period_1_allowed(self):
        # SMA(1) 数学上等价当前价，是合法用法 —— 不应被新规则拒绝
        dsl = StrategyDSL(**_base_dsl(entries=[{
            "when": {"all_of": [{"indicator": "sma", "op": "<", "value": 21, "period": 1}]},
            "size_pct": 1.0, "label": "x",
        }]))
        assert dsl.entries is not None

    def test_rsi_period_2_allowed(self):
        dsl = StrategyDSL(**_base_dsl(entries=[{
            "when": {"all_of": [{"indicator": "rsi", "op": "<", "value": 30, "period": 2}]},
            "size_pct": 1.0, "label": "x",
        }]))
        assert dsl.entries is not None


# =================================================================== #
# Bug B: 数据 < period 时 evaluator 必须给 warning
# =================================================================== #
class TestBugB_ShortDataWarning:
    def test_short_data_emits_warning(self):
        dsl = StrategyDSL(**_base_dsl())
        # 5 行 < RSI(14) 需要的 14
        df = pd.DataFrame({
            "date": pd.date_range("2024-01-01", periods=5, freq="D"),
            "open": [100.0]*5, "close": [100.0, 101, 99, 98, 100],
            "high": [101.0]*5, "low": [99.0]*5, "volume": [1000.0]*5,
        })
        res = evaluate_dsl(dsl, df, date(2024, 1, 5), BrokerState())
        assert "warning" in res.debug
        assert "history" in res.debug["warning"]
        assert "max_indicator_period" in res.debug["warning"]


# =================================================================== #
# Bug C: 缺 high/low 列时 evaluator 必须明确报错（不是静默用 close）
# =================================================================== #
class TestBugC_MissingOHLCRaises:
    def test_missing_high_raises(self):
        dsl = StrategyDSL(**_base_dsl(entries=[{
            "when": {"all_of": [{"event": "break_n_day_high", "days": 20}]},
            "size_pct": 1.0, "label": "x",
        }]))
        df = pd.DataFrame({
            "date": pd.date_range("2024-01-01", periods=30, freq="D"),
            "close": list(range(100, 130)),
            "open": list(range(100, 130)),
            "low": [99.0]*30,
            "volume": [1000.0]*30,
            # 故意缺 high
        })
        with pytest.raises(ValueError, match="缺少 'high' 列"):
            evaluate_dsl(dsl, df, date(2024, 1, 30), BrokerState())

    def test_missing_low_raises(self):
        dsl = StrategyDSL(**_base_dsl())
        df = pd.DataFrame({
            "date": pd.date_range("2024-01-01", periods=30, freq="D"),
            "close": list(range(100, 130)),
            "open": list(range(100, 130)),
            "high": [101.0]*30,
            "volume": [1000.0]*30,
            # 缺 low
        })
        with pytest.raises(ValueError, match="缺少 'low' 列"):
            evaluate_dsl(dsl, df, date(2024, 1, 30), BrokerState())


# =================================================================== #
# Bug D: 0 交易时 sharpe 必须是 NaN（不能是 0.0，避免与"刚好 0 风险调整"混淆）
# =================================================================== #
class TestBugD_ZeroTradeSharpeNaN:
    def test_zero_trade_returns_nan_sharpe(self):
        import backtrader as bt
        from backtest.feed import load_backtrader_data
        from backtest.metrics import attach_analyzers, analyze_performance

        # 永不入场的策略 (RSI < -1 不可能)
        dsl = StrategyDSL(**_base_dsl(entries=[{
            "when": {"all_of": [{"indicator": "rsi", "op": "<", "value": -1, "period": 14}]},
            "size_pct": 1.0, "label": "x",
        }]))
        cls = compile_dsl(dsl)
        cerebro = bt.Cerebro()
        cerebro.adddata(load_backtrader_data(stock_code="600506", start_date="20250501", end_date="20260430"))
        cerebro.addstrategy(cls)
        cerebro.broker.setcash(50000.0)
        attach_analyzers(cerebro, risk_free_rate=0.02)
        results = cerebro.run()
        fv = cerebro.broker.getvalue()
        rep = analyze_performance(results[0], 50000.0, fv, risk_free_rate=0.02)
        assert rep.total_trades == 0
        assert math.isnan(rep.sharpe_ratio)


# =================================================================== #
# Bug E: PerformanceReport.win_rate_pct 别名存在 + as_dict 含两者
# =================================================================== #
class TestBugE_WinRateAlias:
    def test_win_rate_pct_alias(self):
        from backtest.metrics import PerformanceReport
        r = PerformanceReport(
            total_return_pct=10.0, annual_return_pct=10.0,
            max_drawdown_pct=2.0, sharpe_ratio=1.5,
            win_rate=66.7,  # 0~100 百分比
            total_trades=3, avg_holding_days=5.0,
            initial_cash=50000.0, final_value=55000.0,
        )
        # 新别名等于老字段
        assert r.win_rate_pct == r.win_rate == 66.7
        # as_dict 包含两个字段
        d = r.as_dict()
        assert "win_rate" in d and "win_rate_pct" in d
        assert d["win_rate"] == d["win_rate_pct"]


# =================================================================== #
# Bug F: 同 name 不同 DSL 编译的 class 名必须不同（hash 后缀）
# =================================================================== #
class TestBugF_UniqueClassNames:
    def test_same_name_different_dsl_unique_class_name(self):
        cls_a = compile_dsl(StrategyDSL(**_base_dsl(entries=[{
            "when": {"all_of": [{"indicator": "rsi", "op": "<", "value": 30, "period": 14}]},
            "size_pct": 1.0, "label": "a",
        }])))
        cls_b = compile_dsl(StrategyDSL(**_base_dsl(entries=[{
            "when": {"all_of": [{"indicator": "rsi", "op": "<", "value": 40, "period": 14}]},  # 不同 value
            "size_pct": 1.0, "label": "a",
        }])))
        assert cls_a.__name__ != cls_b.__name__, "同 name 不同 DSL 必须有不同 class name"

    def test_identical_dsl_produces_same_class_name(self):
        # 完全相同的 DSL 编译多次应得到相同的 class name（hash 一致）
        cls_a = compile_dsl(StrategyDSL(**_base_dsl()))
        cls_b = compile_dsl(StrategyDSL(**_base_dsl()))
        assert cls_a.__name__ == cls_b.__name__


# =================================================================== #
# Bug G: filter_signals(context=None) 发 warning 日志
# =================================================================== #
class TestBugG_FilterSignalsContextWarning:
    def test_no_context_warns(self, caplog):
        import logging
        from risk import filter_signals, load_risk_rules

        rules = load_risk_rules()
        sigs = [{"type": "BUY", "code": "600506", "strategy": "x", "price": 22.0,
                 "qty": 1000, "date": "2026-04-30"}]
        with caplog.at_level(logging.WARNING, logger="risk.checker"):
            passed, blocked = filter_signals(sigs, rules=rules)
        assert "context=None" in caplog.text
        # 信号本身仍然过 (合理 fallback)
        assert len(passed) + len(blocked) == 1
