"""Replay 模式：用 VirtualClock 驱动整套 EOD pipeline + 撮合，在历史数据上快放.

跟生产 EOD pipeline 共用同一套代码 —— 这是 forward test 的精髓.
我们不再维护两套 backtest / production 的策略代码分叉。

使用方式::

    from replay.runner import ReplayConfig, AccountConfig, run_replay
    from datetime import date

    cfg = ReplayConfig(
        start_date=date(2024, 1, 2),
        end_date=date(2024, 3, 29),
        accounts=(
            AccountConfig(name="SMA", initial_cash=1_000_000, strategy_id="sma_cross"),
            AccountConfig(name="MACD", initial_cash=1_000_000, strategy_id="macd"),
        ),
    )
    report = run_replay(cfg)
    for aid, m in report.metrics.items():
        print(aid, m)

线程安全：单 session 在单线程内跑；多个 session 不应共享同一进程的全局
``_GLOBAL_CLOCK``，因此 :class:`ReplaySession` 用 try/finally 严格还原。
"""

from __future__ import annotations

import json
import logging
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from broker.accounts import (
    AccountManager,
    AccountSpec,
    get_default_manager,
    temporary_manager,
)
from data.fees import FeeModel
from utils.clock import VirtualClock, set_clock

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 配置 / 结果数据类（全部不可变，便于序列化）
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class AccountConfig:
    """单个回放账户的初始化配置."""

    name: str
    initial_cash: float
    strategy_id: str
    description: str = ""


@dataclass(frozen=True)
class ReplayConfig:
    """一次回放的全部参数（不可变）."""

    start_date: date
    end_date: date
    accounts: tuple[AccountConfig, ...]
    watchlist: tuple[str, ...] | None = None
    push_to_feishu: bool = False
    use_temporary_dir: bool = True
    skip_weekends: bool = True
    fee_model: FeeModel | None = None
    liquidity_pct: float = 0.01


@dataclass(frozen=True)
class ReplayProgress:
    """progress callback 单条事件载荷."""

    current_date: date
    total_days: int
    days_processed: int
    elapsed_seconds: float
    last_event: str


@dataclass(frozen=True)
class AccountSnapshot:
    """单账户在某一日的资金 / 持仓快照（用于 metrics 计算）."""

    account_id: int
    name: str
    portfolio_value: float
    cash: float
    positions_value: float


@dataclass(frozen=True)
class ReplayDayResult:
    """单个交易日的回放结果（信号数 + 撮合数 + 各账户快照）."""

    date: date
    pipeline_signals: int
    matched: int
    cancelled: int
    partial: int
    account_snapshots: dict[int, AccountSnapshot]
    error: str | None = None


@dataclass(frozen=True)
class PerformanceMetrics:
    """单账户在整段回放期间的绩效指标."""

    total_return_pct: float
    annual_return_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float


@dataclass(frozen=True)
class ReplayReport:
    """整次回放的最终报告（便于落库 + API 返回）."""

    config: ReplayConfig
    days: tuple[ReplayDayResult, ...]
    accounts_final: dict[int, AccountSpec]
    metrics: dict[int, PerformanceMetrics]
    elapsed_seconds: float
    artifacts_path: Path | None


# ---------------------------------------------------------------------- #
# 交易日辅助
# ---------------------------------------------------------------------- #
def generate_trading_days(
    start: date, end: date, skip_weekends: bool = True
) -> list[date]:
    """生成 ``[start, end]`` 闭区间内的交易日列表.

    简单实现：仅跳过周六 / 周日。
    TODO: 接 AKShare 交易日历做完整版（含 A 股节假日）。
    """
    if end < start:
        return []
    out: list[date] = []
    cursor = start
    while cursor <= end:
        if skip_weekends and cursor.weekday() >= 5:
            cursor = cursor + timedelta(days=1)
            continue
        out.append(cursor)
        cursor = cursor + timedelta(days=1)
    return out


def next_trading_day(day: date, skip_weekends: bool = True) -> date:
    """返回 ``day`` 之后第一个工作日（仅跳周末，TODO 接交易日历）."""
    nxt = day + timedelta(days=1)
    if not skip_weekends:
        return nxt
    while nxt.weekday() >= 5:
        nxt = nxt + timedelta(days=1)
    return nxt


# ---------------------------------------------------------------------- #
# Metrics 计算（基于每日 portfolio_value 序列）
# ---------------------------------------------------------------------- #
def compute_performance_metrics(
    days: list[ReplayDayResult],
    account_id: int,
    risk_free_rate: float = 0.02,
) -> PerformanceMetrics:
    """从每日 portfolio_value 序列算 total_return / annual / max_dd / sharpe.

    复用 :mod:`backtest.metrics` 里的 :func:`metrics_from_equity`。
    """
    from backtest.metrics import metrics_from_equity

    values: list[float] = []
    for d in days:
        snap = d.account_snapshots.get(account_id)
        if snap is None:
            continue
        values.append(float(snap.portfolio_value))

    if len(values) < 2:
        return PerformanceMetrics(
            total_return_pct=0.0,
            annual_return_pct=0.0,
            max_drawdown_pct=0.0,
            sharpe_ratio=0.0,
        )

    initial = values[0]
    final = values[-1]
    total_return_pct = ((final - initial) / initial) * 100.0 if initial > 0 else 0.0
    # 简化：年化 = total / N * 252（其中 N 为有效天数）
    n = max(len(values) - 1, 1)
    annual_return_pct = total_return_pct * (252.0 / n)

    equity = [{"date": str(i), "value": v} for i, v in enumerate(values)]
    derived = metrics_from_equity(equity, risk_free_rate=risk_free_rate)
    return PerformanceMetrics(
        total_return_pct=total_return_pct,
        annual_return_pct=annual_return_pct,
        max_drawdown_pct=float(derived.get("max_drawdown_pct", 0.0)),
        sharpe_ratio=float(derived.get("sharpe_ratio", 0.0)),
    )


# ---------------------------------------------------------------------- #
# 持久化路径
# ---------------------------------------------------------------------- #
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HISTORY_DIR = PROJECT_ROOT / "data" / "replay_history"


def _serialize_config(cfg: ReplayConfig) -> dict[str, Any]:
    return {
        "start_date": cfg.start_date.isoformat(),
        "end_date": cfg.end_date.isoformat(),
        "accounts": [asdict(a) for a in cfg.accounts],
        "watchlist": list(cfg.watchlist) if cfg.watchlist else None,
        "push_to_feishu": cfg.push_to_feishu,
        "use_temporary_dir": cfg.use_temporary_dir,
        "skip_weekends": cfg.skip_weekends,
        "liquidity_pct": cfg.liquidity_pct,
        "fee_model": asdict(cfg.fee_model) if cfg.fee_model is not None else None,
    }


def _serialize_metrics(metrics: dict[int, PerformanceMetrics]) -> dict[str, Any]:
    return {str(aid): asdict(m) for aid, m in metrics.items()}


def _serialize_accounts_final(
    accounts: dict[int, AccountSpec],
) -> dict[str, Any]:
    return {str(aid): asdict(spec) for aid, spec in accounts.items()}


def _persist_history(
    *,
    task_id: str,
    report: ReplayReport,
    history_dir: Path = DEFAULT_HISTORY_DIR,
) -> Path:
    """写一份 ``data/replay_history/{task_id}.json`` —— 不含 days 详情."""
    history_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "task_id": task_id,
        "config": _serialize_config(report.config),
        "metrics": _serialize_metrics(report.metrics),
        "accounts_final": _serialize_accounts_final(report.accounts_final),
        "elapsed_seconds": report.elapsed_seconds,
        "days_count": len(report.days),
        "artifacts_path": str(report.artifacts_path) if report.artifacts_path else None,
    }
    path = history_dir / f"{task_id}.json"
    try:
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.warning("写入 replay 历史失败 %s: %s", path, exc)
    return path


# ---------------------------------------------------------------------- #
# Session 主体
# ---------------------------------------------------------------------- #
ProgressCallback = Callable[[ReplayProgress], None]


class ReplaySession:
    """单次回放会话.

    使用 ``with`` 语法或手动 :meth:`run` —— 后者退出时仍会清理临时目录。
    """

    def __init__(
        self,
        config: ReplayConfig,
        progress_callback: ProgressCallback | None = None,
        task_id: str | None = None,
    ) -> None:
        self._config = config
        self._progress_cb = progress_callback
        self._task_id = task_id
        self._days: list[ReplayDayResult] = []
        self._cleanup_dir: Path | None = None
        self._start_time: float = 0.0
        self._closed: bool = False

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    def __enter__(self) -> "ReplaySession":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        """清理临时目录（idempotent）."""
        if self._closed:
            return
        self._closed = True
        if self._cleanup_dir is not None and self._config.use_temporary_dir:
            shutil.rmtree(self._cleanup_dir, ignore_errors=True)
            self._cleanup_dir = None

    @property
    def config(self) -> ReplayConfig:
        return self._config

    # ------------------------------------------------------------------ #
    # run
    # ------------------------------------------------------------------ #
    def run(self) -> ReplayReport:
        """同步阻塞跑完整段回放，返回 :class:`ReplayReport`."""
        self._start_time = time.perf_counter()
        clock = VirtualClock(self._config.start_date, intra_day_hour=15)
        previous_clock = set_clock(clock)
        try:
            manager = self._setup_manager()
            pending_store = self._setup_pending_store()
            account_ids = self._create_accounts(manager)
            trading_days = generate_trading_days(
                self._config.start_date,
                self._config.end_date,
                skip_weekends=self._config.skip_weekends,
            )
            for i, day in enumerate(trading_days):
                self._run_one_day(
                    clock=clock,
                    day=day,
                    account_ids=account_ids,
                    manager=manager,
                    pending_store=pending_store,
                    day_index=i,
                    total_days=len(trading_days),
                )

            metrics = {
                aid: compute_performance_metrics(self._days, aid)
                for aid in account_ids
            }
            accounts_final = {aid: manager.get(aid) for aid in account_ids}
            elapsed = time.perf_counter() - self._start_time

            report = ReplayReport(
                config=self._config,
                days=tuple(self._days),
                accounts_final=accounts_final,
                metrics=metrics,
                elapsed_seconds=round(elapsed, 4),
                artifacts_path=(
                    None if self._config.use_temporary_dir else self._cleanup_dir
                ),
            )
            if self._task_id:
                try:
                    _persist_history(task_id=self._task_id, report=report)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("replay 历史落库失败（不阻塞）: %s", exc)
            return report
        finally:
            set_clock(previous_clock)

    # ------------------------------------------------------------------ #
    # 内部
    # ------------------------------------------------------------------ #
    def _setup_manager(self) -> AccountManager:
        if self._config.use_temporary_dir:
            tmp_dir = Path(tempfile.mkdtemp(prefix="replay_"))
            self._cleanup_dir = tmp_dir
            logger.info("Replay 使用临时账户目录: %s", tmp_dir)
            return temporary_manager(tmp_dir)
        logger.warning(
            "Replay 使用 default AccountManager（会污染生产数据库）—— "
            "请确认这是有意的"
        )
        return get_default_manager()

    def _setup_pending_store(self):
        """同样隔离 pending_orders 队列，避免 replay 污染生产 pending.db."""
        from data import pending_orders as pending_mod

        if self._config.use_temporary_dir and self._cleanup_dir is not None:
            return pending_mod.PendingOrderStore(
                db_path=self._cleanup_dir / "pending.db"
            )
        return pending_mod.get_default_store()

    def _create_accounts(self, manager: AccountManager) -> list[int]:
        ids: list[int] = []
        for cfg in self._config.accounts:
            spec = manager.create(
                name=cfg.name,
                initial_cash=cfg.initial_cash,
                strategy_id=cfg.strategy_id,
                description=cfg.description,
            )
            ids.append(spec.id)
        return ids

    def _run_one_day(
        self,
        *,
        clock: VirtualClock,
        day: date,
        account_ids: list[int],
        manager: AccountManager,
        pending_store,
        day_index: int,
        total_days: int,
    ) -> None:
        """跑单日：EOD signals → 撮合 (T+1) → 取快照 → progress callback.

        单日 pipeline 抛错时仅 warn，记录 error 字段并继续后续日。
        """
        # 4a. EOD pipeline
        clock.set_to(day)
        clock.set_intra_day(17, 30)

        # 进度上报：开始处理本日（让 UI 立刻看到游标推进，不必等本日结束）
        if self._progress_cb is not None:
            try:
                self._progress_cb(
                    ReplayProgress(
                        current_date=day,
                        total_days=total_days,
                        days_processed=day_index,
                        elapsed_seconds=time.perf_counter() - self._start_time,
                        last_event="day started",
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("progress_callback 抛错（已吞）: %s", exc)

        pipeline_signals = 0
        pipeline_error: str | None = None
        try:
            from scripts import eod_pipeline

            eod_result = eod_pipeline.main(
                target_date=day,
                account_ids=account_ids,
                push=self._config.push_to_feishu,
                watchlist_override=list(self._config.watchlist) if self._config.watchlist else None,
                manager=manager,
                pending_store=pending_store,
            )
            pipeline_signals = int(eod_result.signals_total)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Replay %s EOD pipeline 抛错: %s", day, exc)
            pipeline_error = f"eod_pipeline: {exc}"

        # 4b. 时钟前进到 T+1 09:35
        nxt = next_trading_day(day, skip_weekends=self._config.skip_weekends)
        clock.set_to(nxt)
        clock.set_intra_day(9, 35)

        # 4c. 撮合
        matched = 0
        cancelled = 0
        partial = 0
        try:
            from scripts import eod_match

            match_result = eod_match.main(
                target_date=nxt,
                push=self._config.push_to_feishu,
                fee_model=self._config.fee_model,
                liquidity_pct=self._config.liquidity_pct,
                manager=manager,
                pending_store=pending_store,
            )
            matched = int(getattr(match_result, "filled", 0))
            partial = int(getattr(match_result, "partial", 0))
            cb = getattr(match_result, "cancelled_breakdown", {}) or {}
            cancelled = int(sum(cb.values()))
        except Exception as exc:  # noqa: BLE001
            logger.exception("Replay %s eod_match 抛错: %s", nxt, exc)
            err = f"eod_match: {exc}"
            pipeline_error = (
                f"{pipeline_error} | {err}" if pipeline_error else err
            )

        # 4c+. HS300 基准账户维护（每日，eod_pipeline 跳过 benchmark_hs300，
        #      因此在 replay 这里手动调用 hs300_baseline 让基准账户也跑起来）
        try:
            from scripts import hs300_baseline as _hs300

            for aid in account_ids:
                spec = manager.get(aid)
                if spec.strategy_id == "benchmark_hs300":
                    _hs300.maintain_baseline_account(
                        account_id=aid,
                        target_date=nxt,
                        manager=manager,
                    )
        except Exception as exc:  # noqa: BLE001
            logger.warning("HS300 基准维护抛错（不阻塞）: %s", exc)

        # 4d. mark-to-market 收盘
        clock.set_intra_day(15, 0)
        snapshots = self._collect_snapshots(account_ids, manager)

        self._days.append(
            ReplayDayResult(
                date=day,
                pipeline_signals=pipeline_signals,
                matched=matched,
                cancelled=cancelled,
                partial=partial,
                account_snapshots=snapshots,
                error=pipeline_error,
            )
        )

        if self._progress_cb is not None:
            try:
                self._progress_cb(
                    ReplayProgress(
                        current_date=day,
                        total_days=total_days,
                        days_processed=day_index + 1,
                        elapsed_seconds=time.perf_counter() - self._start_time,
                        last_event="day completed"
                        if pipeline_error is None
                        else f"day failed: {pipeline_error}",
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("progress_callback 抛错（已吞）: %s", exc)

    def _collect_snapshots(
        self,
        account_ids: list[int],
        manager: AccountManager,
    ) -> dict[int, AccountSnapshot]:
        # 取当日 510300 ETF 估值（来自 HS300 index 缓存）— 给 benchmark 账户用.
        # 其他持仓暂走 cost 兜底（足够展示 v1 vs v2 一致性 + 策略对比）.
        eod_prices: dict[str, float] = {}
        try:
            from scripts.hs300_baseline import _fetch_etf_close
            from utils.clock import today

            etf_price = _fetch_etf_close(target_date=today())
            if etf_price is not None and etf_price > 0:
                eod_prices["510300"] = etf_price
        except Exception as exc:  # noqa: BLE001
            logger.debug("HS300 估值取价失败（忽略）: %s", exc)

        out: dict[int, AccountSnapshot] = {}
        for aid in account_ids:
            try:
                broker = manager.get_broker(aid)
                spec = manager.get(aid)
                portfolio = float(broker.get_portfolio_value(eod_prices))
                cash = float(broker.get_cash())
                out[aid] = AccountSnapshot(
                    account_id=aid,
                    name=spec.name,
                    portfolio_value=portfolio,
                    cash=cash,
                    positions_value=portfolio - cash,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("账户 #%d 取快照失败: %s", aid, exc)
                out[aid] = AccountSnapshot(
                    account_id=aid,
                    name=f"#{aid}",
                    portfolio_value=0.0,
                    cash=0.0,
                    positions_value=0.0,
                )
        return out


# ---------------------------------------------------------------------- #
# 函数式 API
# ---------------------------------------------------------------------- #
def run_replay(
    config: ReplayConfig,
    progress_callback: ProgressCallback | None = None,
    task_id: str | None = None,
) -> ReplayReport:
    """函数式封装 :class:`ReplaySession`，自动 ``with`` 进出."""
    with ReplaySession(
        config, progress_callback=progress_callback, task_id=task_id
    ) as session:
        return session.run()


__all__ = [
    "AccountConfig",
    "ReplayConfig",
    "ReplayProgress",
    "AccountSnapshot",
    "ReplayDayResult",
    "PerformanceMetrics",
    "ReplayReport",
    "ReplaySession",
    "run_replay",
    "generate_trading_days",
    "next_trading_day",
    "compute_performance_metrics",
    "DEFAULT_HISTORY_DIR",
]
