"""网格搜索参数优化器.

用法::

    from backtest.optimizer import grid_search
    from strategies.sma_cross import SmaCross

    result = grid_search(
        strategy_cls=SmaCross,
        stock_code="600506",
        start_date="20260105",
        end_date="20260430",
        param_grid={"fast": [3, 5, 8], "slow": [15, 20, 30]},
        metric="sharpe_ratio",
    )
    print(result.best.params, result.best.report.total_return_pct)

设计要点：

- 单一标的、单一时间区间下穷举参数空间；
- 每个参数组合独立 ``cerebro``，避免互相影响；
- 仅生成笛卡尔积，不做贝叶斯优化等高级搜索；
- 默认按 ``sharpe_ratio`` 降序排序，可切换到任何 :class:`PerformanceReport` 字段；
- 用于"暴露过拟合"：top-N 之间差距过小、最优参数对邻居敏感都说明策略未必稳健。
"""

from __future__ import annotations

import itertools
import logging
from dataclasses import dataclass
from typing import Any, Callable

import backtrader as bt

from backtest.feed import load_backtrader_data
from backtest.metrics import (
    PerformanceReport,
    analyze_performance,
    attach_analyzers,
)

logger = logging.getLogger(__name__)


# 优化指标白名单：取自 PerformanceReport 字段，明确语义
SUPPORTED_METRICS: frozenset[str] = frozenset(
    {
        "total_return_pct",
        "annual_return_pct",
        "sharpe_ratio",
        "max_drawdown_pct",
        "win_rate",
        "total_trades",
    }
)

# 越小越好的指标（绝大多数指标"越大越好"，回撤是唯一例外）
_LOWER_IS_BETTER: frozenset[str] = frozenset({"max_drawdown_pct"})


@dataclass(frozen=True)
class TrialResult:
    """单次参数组合的回测结果."""

    params: dict[str, Any]
    report: PerformanceReport

    def metric(self, name: str) -> float:
        return float(getattr(self.report, name))


@dataclass(frozen=True)
class OptimizationResult:
    """整个网格搜索的输出."""

    metric: str
    trials: tuple[TrialResult, ...]
    best: TrialResult
    stock_code: str
    start_date: str
    end_date: str

    def top(self, n: int = 5) -> tuple[TrialResult, ...]:
        return self.trials[:n]


# ---------------------------------------------------------------------- #
# 内部工具
# ---------------------------------------------------------------------- #
def _expand_grid(grid: dict[str, list[Any]]) -> list[dict[str, Any]]:
    """把 ``{a: [1,2], b: [x,y]}`` 展开为 ``[{a:1,b:x},{a:1,b:y},...]``."""
    if not grid:
        return [{}]
    keys = list(grid.keys())
    values = [list(grid[k]) for k in keys]
    if any(len(v) == 0 for v in values):
        raise ValueError(f"参数网格存在空值列表: {grid}")
    return [dict(zip(keys, combo)) for combo in itertools.product(*values)]


def _sort_trials(trials: list[TrialResult], metric: str) -> list[TrialResult]:
    """按指标排序：除回撤外，越大越好；回撤越小越好."""
    reverse = metric not in _LOWER_IS_BETTER
    return sorted(trials, key=lambda t: t.metric(metric), reverse=reverse)


def _run_single(
    strategy_cls: type[bt.Strategy],
    feed: bt.feeds.PandasData,
    params: dict[str, Any],
    initial_cash: float,
    commission: float,
    risk_free_rate: float,
    slippage_pct: float = 0.0,
) -> PerformanceReport:
    """跑一次回测并返回绩效报表."""
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(initial_cash)
    cerebro.broker.setcommission(commission=commission)
    if slippage_pct > 0:
        cerebro.broker.set_slippage_perc(perc=slippage_pct)
    # PandasData feed 不能在多次 cerebro.run 中重用，需要重新 clone
    cerebro.adddata(feed)
    # 过滤掉 cls 不声明的 kwargs（防止 DSL 策略遇到上一个静态策略残留参数 → TypeError）
    try:
        declared = set(strategy_cls.params._getkeys())  # type: ignore[attr-defined]
        params = {k: v for k, v in params.items() if k in declared}
    except Exception:  # noqa: BLE001
        pass
    cerebro.addstrategy(strategy_cls, log_enabled=False, **params)
    attach_analyzers(cerebro, risk_free_rate=risk_free_rate)
    results = cerebro.run()
    return analyze_performance(
        strategy=results[0],
        initial_cash=initial_cash,
        final_value=cerebro.broker.getvalue(),
        risk_free_rate=risk_free_rate,
    )


# ---------------------------------------------------------------------- #
# 对外入口
# ---------------------------------------------------------------------- #
def grid_search(
    strategy_cls: type[bt.Strategy],
    stock_code: str,
    start_date: str,
    end_date: str,
    param_grid: dict[str, list[Any]],
    metric: str = "sharpe_ratio",
    initial_cash: float = 100_000.0,
    commission: float = 2.5e-4,
    risk_free_rate: float = 0.02,
    progress_cb: "Callable[[int, int, dict[str, Any], TrialResult | None], None] | None" = None,
    slippage_pct: float = 0.0,
) -> OptimizationResult:
    """穷举 ``param_grid`` 中的所有参数组合，按 ``metric`` 排序.

    :param strategy_cls: Backtrader 策略类。
    :param stock_code: 单只标的代码（暂不支持组合）。
    :param start_date: 起始日 ``YYYYMMDD``。
    :param end_date: 结束日 ``YYYYMMDD``。
    :param param_grid: 参数网格，例如 ``{"fast": [3,5,8], "slow": [15,20,30]}``。
        网格的键必须是策略 ``params`` 中存在的字段。
    :param metric: 排序指标，必须在 :data:`SUPPORTED_METRICS` 中。
    :param initial_cash: 初始资金。
    :param commission: 手续费率。
    :param risk_free_rate: 无风险利率（用于夏普比率）。
    :returns: :class:`OptimizationResult`，``trials`` 已按 metric 排好序。
    """
    if metric not in SUPPORTED_METRICS:
        raise ValueError(
            f"不支持的优化指标: {metric!r}，可选: {sorted(SUPPORTED_METRICS)}"
        )

    combos = _expand_grid(param_grid)
    if not combos:
        raise ValueError("参数网格为空")

    logger.info(
        "开始网格搜索 | 策略=%s 标的=%s 区间=%s~%s 组合数=%d 指标=%s",
        strategy_cls.__name__,
        stock_code,
        start_date,
        end_date,
        len(combos),
        metric,
    )

    trials: list[TrialResult] = []
    for i, params in enumerate(combos, start=1):
        try:
            # 每次重新加载 feed —— PandasData 不可在多次 run 之间复用
            feed = load_backtrader_data(
                stock_code=stock_code,
                start_date=start_date,
                end_date=end_date,
                name=stock_code,
            )
            report = _run_single(
                strategy_cls=strategy_cls,
                feed=feed,
                params=params,
                initial_cash=initial_cash,
                commission=commission,
                risk_free_rate=risk_free_rate,
                slippage_pct=slippage_pct,
            )
        except Exception as exc:  # noqa: BLE001 — 单个组合失败不阻塞整体
            logger.warning("参数 %s 回测失败，跳过: %s", params, exc)
            if progress_cb is not None:
                try:
                    progress_cb(i, len(combos), dict(params), None)
                except Exception:  # noqa: BLE001
                    logger.exception("progress_cb 抛错（已吞）")
            continue

        trial = TrialResult(params=dict(params), report=report)
        trials.append(trial)
        logger.info(
            "[%3d/%d] %s -> %s=%.4f, return=%.2f%%, dd=%.2f%%, trades=%d",
            i,
            len(combos),
            params,
            metric,
            trial.metric(metric),
            report.total_return_pct,
            report.max_drawdown_pct,
            report.total_trades,
        )
        if progress_cb is not None:
            try:
                progress_cb(i, len(combos), dict(params), trial)
            except Exception:  # noqa: BLE001
                logger.exception("progress_cb 抛错（已吞）")

    if not trials:
        raise RuntimeError("所有参数组合均失败，请检查策略与数据")

    sorted_trials = _sort_trials(trials, metric)
    return OptimizationResult(
        metric=metric,
        trials=tuple(sorted_trials),
        best=sorted_trials[0],
        stock_code=stock_code,
        start_date=start_date,
        end_date=end_date,
    )


@dataclass(frozen=True)
class WalkForwardWindow:
    """单个 walk-forward 切片：训练期最优参数 + 测试期前向回测."""

    train_start: str
    train_end: str
    test_start: str
    test_end: str
    best_params: dict[str, Any]
    train_metric: float
    test_report: PerformanceReport

    def test_metric(self, name: str) -> float:
        return float(getattr(self.test_report, name))


@dataclass(frozen=True)
class WalkForwardResult:
    """完整 walk-forward 验证结果。"""

    metric: str
    stock_code: str
    windows: tuple[WalkForwardWindow, ...]
    # Sprint 18 P0-6：跑 walk-forward 时使用的参数
    mode: str = "rolling"            # rolling | anchored
    embargo_days: int = 0

    @property
    def avg_test_metric(self) -> float:
        if not self.windows:
            return 0.0
        return sum(w.test_metric(self.metric) for w in self.windows) / len(
            self.windows
        )

    @property
    def avg_test_return_pct(self) -> float:
        if not self.windows:
            return 0.0
        return sum(w.test_report.total_return_pct for w in self.windows) / len(
            self.windows
        )

    @property
    def avg_test_max_drawdown_pct(self) -> float:
        if not self.windows:
            return 0.0
        return sum(w.test_report.max_drawdown_pct for w in self.windows) / len(
            self.windows
        )

    @property
    def stable(self) -> bool:
        """简单稳定性判定：所有测试段都正回报。"""
        return all(w.test_report.total_return_pct > 0 for w in self.windows)

    # ------------------------------------------------------------------ #
    # Sprint 18 P0-6 · IS vs OOS 衰减分析（接 architect review v2 spec）
    # ------------------------------------------------------------------ #
    @property
    def in_sample_avg_metric(self) -> float:
        """IS（训练期）平均指标值。"""
        if not self.windows:
            return 0.0
        return sum(w.train_metric for w in self.windows) / len(self.windows)

    @property
    def out_sample_avg_metric(self) -> float:
        """OOS（测试期）平均指标值，alias of avg_test_metric."""
        return self.avg_test_metric

    @property
    def consistency(self) -> float:
        """OOS 正收益窗口占比 (0~1)。1.0 = 全部正收益（最稳）；0.0 = 全部亏损."""
        if not self.windows:
            return 0.0
        positive = sum(1 for w in self.windows if w.test_report.total_return_pct > 0)
        return positive / len(self.windows)

    @property
    def decay(self) -> float:
        """OOS 与 IS 的差距幅度 = avg_test - avg_train.

        负值 = OOS 比 IS 差（典型过拟合）；接近 0 或正值 = 策略 generalize 良好.
        """
        return self.out_sample_avg_metric - self.in_sample_avg_metric


def _split_yyyymmdd(date_str: str) -> tuple[int, int, int]:
    return int(date_str[:4]), int(date_str[4:6]), int(date_str[6:8])


def _add_days(yyyymmdd: str, days: int) -> str:
    from datetime import date, timedelta

    y, m, d = _split_yyyymmdd(yyyymmdd)
    return (date(y, m, d) + timedelta(days=days)).strftime("%Y%m%d")


def _diff_days(start: str, end: str) -> int:
    from datetime import date

    sy, sm, sd = _split_yyyymmdd(start)
    ey, em, ed = _split_yyyymmdd(end)
    return (date(ey, em, ed) - date(sy, sm, sd)).days


def walk_forward(
    strategy_cls: type[bt.Strategy],
    stock_code: str,
    start_date: str,
    end_date: str,
    param_grid: dict[str, list[Any]],
    train_days: int = 180,
    test_days: int = 60,
    step_days: int | None = None,
    metric: str = "sharpe_ratio",
    initial_cash: float = 100_000.0,
    commission: float = 2.5e-4,
    risk_free_rate: float = 0.02,
    slippage_pct: float = 0.0,
    *,
    embargo_days: int = 0,
    mode: str = "rolling",
) -> WalkForwardResult:
    """Walk-Forward 验证：训练期 grid_search 选最优 → 测试期前向回测。

    Sprint 18 P0-6 升级：

    :param embargo_days: 训练结束日 + ``embargo_days`` 才开始测试；
        默认 0。设为 ≥1 可避免 lookback 指标（如 MA20）在训练 / 测试
        交界泄漏。

    :param mode:
        - ``"rolling"``（默认，原有行为）：训练窗口固定大小往前滚.

          ::

              |--train--|--test--|
                      |--train--|--test--|

        - ``"anchored"``：训练窗口起点固定为 ``start_date``，仅 ``train_end``
          往后推。适合『历史数据越多越能推断未来』的场景.

          ::

              |---train---|--test--|
              |----train----|--test--|

    :param train_days: 初始训练窗口长度（自然日）。
    :param test_days:  测试窗口长度（自然日）。
    :param step_days:  滑动步长；默认等于 ``test_days``（OOS 段不重叠）。

    :raises ValueError: 区间不足以容纳一个 train+test+embargo 窗口；mode 非法。
    """
    if metric not in SUPPORTED_METRICS:
        raise ValueError(f"不支持的优化指标: {metric!r}")
    if train_days <= 0 or test_days <= 0:
        raise ValueError("train_days / test_days 必须为正")
    if embargo_days < 0:
        raise ValueError(f"embargo_days 不能为负: {embargo_days}")
    if mode not in ("rolling", "anchored"):
        raise ValueError(f"非法 mode: {mode!r}（仅 rolling / anchored）")
    step = step_days if step_days is not None else test_days
    if step <= 0:
        raise ValueError("step_days 必须为正")

    total_days = _diff_days(start_date, end_date)
    min_required = train_days + embargo_days + test_days
    if total_days < min_required:
        raise ValueError(
            f"区间 {start_date}~{end_date} ({total_days} 天) 不足以容纳一个 "
            f"train({train_days}) + embargo({embargo_days}) + test({test_days}) 窗口"
        )

    windows: list[WalkForwardWindow] = []
    # rolling 模式：cursor 是 train_start，每次 +step
    # anchored 模式：train_start 固定 = start_date；cursor 是 train_end，
    #               每次 +step（train_end 越往后训练数据越多）
    train_start_anchor = start_date
    if mode == "rolling":
        cursor = start_date
    else:  # anchored
        cursor = _add_days(start_date, train_days - 1)  # 初始 train_end
    while True:
        if mode == "rolling":
            train_start = cursor
            train_end = _add_days(train_start, train_days - 1)
        else:  # anchored
            train_start = train_start_anchor
            train_end = cursor
        # embargo gap
        test_start = _add_days(train_end, 1 + embargo_days)
        test_end = _add_days(test_start, test_days - 1)
        if _diff_days(start_date, test_end) > total_days:
            break

        # 训练期 grid_search 选最优
        train_result = grid_search(
            strategy_cls=strategy_cls,
            stock_code=stock_code,
            start_date=train_start,
            end_date=train_end,
            param_grid=param_grid,
            metric=metric,
            initial_cash=initial_cash,
            commission=commission,
            risk_free_rate=risk_free_rate,
            slippage_pct=slippage_pct,
        )
        # 测试期单次回测最优参数
        test_feed = load_backtrader_data(
            stock_code=stock_code,
            start_date=test_start,
            end_date=test_end,
            name=stock_code,
        )
        test_report = _run_single(
            strategy_cls=strategy_cls,
            feed=test_feed,
            params=dict(train_result.best.params),
            initial_cash=initial_cash,
            commission=commission,
            risk_free_rate=risk_free_rate,
            slippage_pct=slippage_pct,
        )
        windows.append(
            WalkForwardWindow(
                train_start=train_start,
                train_end=train_end,
                test_start=test_start,
                test_end=test_end,
                best_params=dict(train_result.best.params),
                train_metric=train_result.best.metric(metric),
                test_report=test_report,
            )
        )
        logger.info(
            "WF[%s] 窗口 train=%s~%s embargo=%dd test=%s~%s | best=%s | "
            "train_%s=%.3f test_%s=%.3f return=%.2f%%",
            mode,
            train_start, train_end,
            embargo_days,
            test_start, test_end,
            train_result.best.params,
            metric, train_result.best.metric(metric),
            metric, float(getattr(test_report, metric)),
            test_report.total_return_pct,
        )
        # 推进
        if mode == "rolling":
            cursor = _add_days(cursor, step)
        else:  # anchored
            cursor = _add_days(cursor, step)  # train_end 每次 +step

    return WalkForwardResult(
        metric=metric,
        stock_code=stock_code,
        windows=tuple(windows),
        mode=mode,
        embargo_days=embargo_days,
    )


def format_optimization_table(result: OptimizationResult, top_n: int = 10) -> str:
    """把网格搜索结果渲染成定宽表格字符串."""
    header = (
        f"{'rank':>4}  {'params':<40}"
        f"{'sharpe':>10}{'return%':>10}{'dd%':>10}{'trades':>8}{'win%':>8}"
    )
    lines = [
        f"==== 网格搜索 {result.stock_code} | {result.start_date}~{result.end_date} | "
        f"sort by {result.metric} ====",
        header,
        "-" * len(header),
    ]
    for rank, trial in enumerate(result.top(top_n), start=1):
        rep = trial.report
        params_str = ",".join(f"{k}={v}" for k, v in trial.params.items())
        lines.append(
            f"{rank:>4}  {params_str:<40}"
            f"{rep.sharpe_ratio:>10.2f}"
            f"{rep.total_return_pct:>10.2f}"
            f"{rep.max_drawdown_pct:>10.2f}"
            f"{rep.total_trades:>8d}"
            f"{rep.win_rate:>8.2f}"
        )
    lines.append("-" * len(header))
    rep = result.best.report
    params_str = ",".join(f"{k}={v}" for k, v in result.best.params.items())
    lines.append(
        f"BEST: {params_str} -> sharpe={rep.sharpe_ratio:.2f} "
        f"return={rep.total_return_pct:.2f}% dd={rep.max_drawdown_pct:.2f}% "
        f"trades={rep.total_trades}"
    )
    return "\n".join(lines)


__all__ = [
    "SUPPORTED_METRICS",
    "TrialResult",
    "OptimizationResult",
    "WalkForwardWindow",
    "WalkForwardResult",
    "grid_search",
    "walk_forward",
    "format_optimization_table",
]
