"""backtest.optimizer 单元测试."""

from __future__ import annotations

from unittest.mock import patch

import backtrader as bt
import numpy as np
import pandas as pd
import pytest

from backtest import optimizer as opt
from backtest.feed import AStockData
from backtest.metrics import PerformanceReport
from strategies.sma_cross import SmaCross

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# _expand_grid
# ---------------------------------------------------------------------- #
class TestExpandGrid:
    def test_two_keys(self) -> None:
        result = opt._expand_grid({"a": [1, 2], "b": [10, 20]})
        assert {(d["a"], d["b"]) for d in result} == {(1, 10), (1, 20), (2, 10), (2, 20)}

    def test_single_key(self) -> None:
        assert opt._expand_grid({"a": [1, 2]}) == [{"a": 1}, {"a": 2}]

    def test_empty_grid(self) -> None:
        assert opt._expand_grid({}) == [{}]

    def test_empty_value_list_raises(self) -> None:
        with pytest.raises(ValueError, match="空值列表"):
            opt._expand_grid({"a": []})


# ---------------------------------------------------------------------- #
# _sort_trials
# ---------------------------------------------------------------------- #
def _trial(metric_value: float, **report_kwargs) -> opt.TrialResult:
    defaults = dict(
        total_return_pct=0.0,
        annual_return_pct=0.0,
        max_drawdown_pct=0.0,
        sharpe_ratio=0.0,
        win_rate=0.0,
        total_trades=0,
        avg_holding_days=0.0,
        initial_cash=100_000.0,
        final_value=100_000.0,
    )
    defaults.update(report_kwargs)
    return opt.TrialResult(
        params={"x": metric_value},
        report=PerformanceReport(**defaults),
    )


class TestSortTrials:
    def test_sort_by_sharpe_desc(self) -> None:
        trials = [
            _trial(1.0, sharpe_ratio=0.5),
            _trial(2.0, sharpe_ratio=1.5),
            _trial(3.0, sharpe_ratio=1.0),
        ]
        sorted_ = opt._sort_trials(trials, "sharpe_ratio")
        sharpes = [t.report.sharpe_ratio for t in sorted_]
        assert sharpes == [1.5, 1.0, 0.5]

    def test_sort_by_drawdown_asc(self) -> None:
        trials = [
            _trial(1.0, max_drawdown_pct=10.0),
            _trial(2.0, max_drawdown_pct=2.0),
            _trial(3.0, max_drawdown_pct=20.0),
        ]
        sorted_ = opt._sort_trials(trials, "max_drawdown_pct")
        dds = [t.report.max_drawdown_pct for t in sorted_]
        assert dds == [2.0, 10.0, 20.0]


# ---------------------------------------------------------------------- #
# grid_search 集成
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
    """先跌后涨再跌，能让 SmaCross 走完一次 BUY/SELL."""
    return (
        [12.0 - 0.05 * i for i in range(40)]
        + [10.0 + 0.30 * j for j in range(30)]
        + [19.0 - 0.30 * j for j in range(25)]
    )


class TestGridSearch:
    def test_invalid_metric_raises(self) -> None:
        with pytest.raises(ValueError, match="不支持的优化指标"):
            opt.grid_search(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20251231",
                param_grid={"fast": [3]},
                metric="bogus",
            )

    def test_empty_grid_raises(self) -> None:
        with pytest.raises(ValueError, match="不能为空|empty|空"):
            opt.grid_search(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20251231",
                param_grid={"fast": []},
            )

    def test_runs_all_combos_and_sorts(self) -> None:
        df = _df_from_closes(_trending_closes())

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        with patch.object(opt, "load_backtrader_data", side_effect=fake_loader):
            result = opt.grid_search(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20251231",
                param_grid={"fast": [3, 5], "slow": [15, 20]},
                metric="sharpe_ratio",
            )
        assert len(result.trials) == 4
        assert result.best is result.trials[0]
        # 已按 sharpe 降序排列
        sharpes = [t.report.sharpe_ratio for t in result.trials]
        assert sharpes == sorted(sharpes, reverse=True)

    def test_top_n(self) -> None:
        df = _df_from_closes(_trending_closes())

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        with patch.object(opt, "load_backtrader_data", side_effect=fake_loader):
            result = opt.grid_search(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20251231",
                param_grid={"fast": [3, 5, 8], "slow": [15, 20, 30]},
            )
        assert len(result.top(3)) == 3

    def test_failure_does_not_break_search(self) -> None:
        df = _df_from_closes(_trending_closes())
        loader_calls = {"n": 0}

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            loader_calls["n"] += 1
            if loader_calls["n"] == 2:
                raise RuntimeError("simulated failure")
            return AStockData(dataname=df, name=stock_code)

        with patch.object(opt, "load_backtrader_data", side_effect=fake_loader):
            result = opt.grid_search(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20251231",
                param_grid={"fast": [3, 5, 8]},
            )
        # 3 个组合，失败 1 个，剩 2 个有效
        assert len(result.trials) == 2

    def test_all_failures_raises(self) -> None:
        with patch.object(
            opt, "load_backtrader_data", side_effect=RuntimeError("nope")
        ):
            with pytest.raises(RuntimeError, match="所有参数组合"):
                opt.grid_search(
                    strategy_cls=SmaCross,
                    stock_code="X",
                    start_date="20250101",
                    end_date="20251231",
                    param_grid={"fast": [3, 5]},
                )


# ---------------------------------------------------------------------- #
# format_optimization_table
# ---------------------------------------------------------------------- #
class TestFormatOptimizationTable:
    def test_renders_top_n(self) -> None:
        df = _df_from_closes(_trending_closes())

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        with patch.object(opt, "load_backtrader_data", side_effect=fake_loader):
            result = opt.grid_search(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20251231",
                param_grid={"fast": [3, 5], "slow": [15, 20]},
            )
        text = opt.format_optimization_table(result, top_n=3)
        assert "BEST" in text
        assert "X" in text
        assert "sharpe" in text.lower()


# ---------------------------------------------------------------------- #
# walk_forward
# ---------------------------------------------------------------------- #
class TestWalkForward:
    def _setup_loader(self):
        # 6 年的合成数据，覆盖任何 walk-forward 切片
        long_closes = _trending_closes() * 20  # ~1900 个工作日
        df = _df_from_closes(long_closes)

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            sliced = df[
                (df.index >= pd.to_datetime(start_date, format="%Y%m%d"))
                & (df.index <= pd.to_datetime(end_date, format="%Y%m%d"))
            ]
            if len(sliced) < 25:
                raise RuntimeError("数据不足")
            return AStockData(dataname=sliced, name=stock_code)

        return fake_loader

    def test_raises_when_range_too_short(self) -> None:
        with pytest.raises(ValueError, match="不足以容纳"):
            opt.walk_forward(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20250131",  # 30 天 < train(180)+test(60)
                param_grid={"fast": [3, 5]},
                train_days=180,
                test_days=60,
            )

    def test_invalid_metric(self) -> None:
        with pytest.raises(ValueError, match="不支持的优化指标"):
            opt.walk_forward(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20251231",
                param_grid={"fast": [3]},
                metric="bogus",
            )

    def test_invalid_train_test_days(self) -> None:
        with pytest.raises(ValueError, match="必须为正"):
            opt.walk_forward(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20251231",
                param_grid={"fast": [3]},
                train_days=0,
                test_days=60,
            )

    def test_runs_at_least_one_window(self) -> None:
        loader = self._setup_loader()
        with patch.object(opt, "load_backtrader_data", side_effect=loader):
            result = opt.walk_forward(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20260601",  # 留够 train+test
                param_grid={"fast": [5], "slow": [20]},
                train_days=180,
                test_days=60,
                step_days=60,
                metric="sharpe_ratio",
            )
        assert len(result.windows) >= 1
        assert result.metric == "sharpe_ratio"
        # 默认 mode=rolling, embargo=0
        assert result.mode == "rolling"
        assert result.embargo_days == 0
        for w in result.windows:
            assert w.train_end < w.test_start  # OOS 严格在训练期之后
            # 训练期选出来的最优参数被记录
            assert "fast" in w.best_params
            assert "slow" in w.best_params

    # ------------------------------------------------------------------ #
    # Sprint 18 P0-6 · embargo + anchored mode + IS/OOS metrics
    # ------------------------------------------------------------------ #
    def test_embargo_creates_gap_between_train_and_test(self) -> None:
        loader = self._setup_loader()
        with patch.object(opt, "load_backtrader_data", side_effect=loader):
            result = opt.walk_forward(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20260601",
                param_grid={"fast": [5], "slow": [20]},
                train_days=180,
                test_days=60,
                step_days=60,
                embargo_days=5,
            )
        from datetime import date
        for w in result.windows:
            te = date.fromisoformat(
                f"{w.train_end[:4]}-{w.train_end[4:6]}-{w.train_end[6:8]}"
            )
            ts = date.fromisoformat(
                f"{w.test_start[:4]}-{w.test_start[4:6]}-{w.test_start[6:8]}"
            )
            assert (ts - te).days == 6  # embargo=5 → 间隔 5 天 + 1（次日）
        assert result.embargo_days == 5

    def test_invalid_embargo_negative(self) -> None:
        with pytest.raises(ValueError, match="embargo_days 不能为负"):
            opt.walk_forward(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20260601",
                param_grid={"fast": [5]},
                embargo_days=-1,
            )

    def test_invalid_mode(self) -> None:
        with pytest.raises(ValueError, match="非法 mode"):
            opt.walk_forward(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20260601",
                param_grid={"fast": [5]},
                mode="bogus",
            )

    def test_anchored_mode_keeps_train_start_fixed(self) -> None:
        loader = self._setup_loader()
        with patch.object(opt, "load_backtrader_data", side_effect=loader):
            result = opt.walk_forward(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20261201",
                param_grid={"fast": [5], "slow": [20]},
                train_days=180,
                test_days=60,
                step_days=60,
                mode="anchored",
            )
        assert result.mode == "anchored"
        assert len(result.windows) >= 2
        # anchored 模式：所有窗口的 train_start 都相同
        train_starts = {w.train_start for w in result.windows}
        assert len(train_starts) == 1, (
            f"anchored 应只有一个 train_start，实际 {train_starts}"
        )
        # train_end 严格递增
        ends = [w.train_end for w in result.windows]
        assert ends == sorted(ends)
        assert len(set(ends)) == len(ends)

    def test_metrics_consistency_decay_and_is_oos(self) -> None:
        loader = self._setup_loader()
        with patch.object(opt, "load_backtrader_data", side_effect=loader):
            result = opt.walk_forward(
                strategy_cls=SmaCross,
                stock_code="X",
                start_date="20250101",
                end_date="20260601",
                param_grid={"fast": [5], "slow": [20]},
                train_days=180,
                test_days=60,
                step_days=60,
            )
        import math
        # IS / OOS 平均值定义
        is_ = result.in_sample_avg_metric
        oos = result.out_sample_avg_metric
        # alias 一致性（NaN 也算一致）
        if math.isnan(oos) and math.isnan(result.avg_test_metric):
            pass
        else:
            assert oos == result.avg_test_metric
        # decay = OOS - IS（处理 NaN）
        if not (math.isnan(is_) or math.isnan(oos)):
            assert result.decay == pytest.approx(oos - is_)
        # consistency 在 [0, 1] 范围
        assert 0.0 <= result.consistency <= 1.0
