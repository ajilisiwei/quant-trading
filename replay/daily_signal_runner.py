"""日级信号演练 (Sprint 17 Phase 2).

在历史 N 天数据上循环跑 ``daily_signal_scan._scan_all``，捕获每日产生的
BUY/SELL 信号 + 风控状态 + 飞书沙盒推送，验证 EOD 信号触发链路.

与 :class:`replay.runner.ReplaySession`（多账户 P&L 回测）的区别：
- 本 runner **不**起 broker / 撮合 / 持仓 — 仅扫描层
- 只输出信号列表，不出 P&L 曲线
- 跑 N 天比 ReplaySession 快 10x+

与 :class:`replay.intraday_runner.IntradayReplaySession`（盘中 5min）对称：
盘中是 5min × 1 日；本 runner 是 EOD × N 日.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time as dt_time, timedelta
from pathlib import Path
from typing import Any, Callable

from utils.clock import VirtualClock, set_clock

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 配置 / 结果
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class DailySignalReplayConfig:
    target_code: str             # 单股 6 位代码
    strategy_ids: tuple[str, ...]  # 静态 sma_cross 等 / promoted DSL dsl_X
    start_date: date
    end_date: date
    push: bool = True            # 沙盒推送（强制 sandbox）
    skip_weekends: bool = True


@dataclass
class DailySignalEvent:
    """单条信号事件（在 N 日中的某天产生的 BUY/SELL）."""
    date: str           # YYYY-MM-DD
    type: str           # BUY/SELL/HOLD
    code: str
    name: str
    price: float | None
    strategy: str
    reason: str
    blocked: bool = False
    risk_rule: str | None = None
    risk_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DailySignalReport:
    config: DailySignalReplayConfig
    total_days: int
    days_with_signals: int = 0
    total_passed: int = 0
    total_blocked: int = 0
    sandbox_messages: int = 0
    elapsed_seconds: float = 0.0
    signals: list[DailySignalEvent] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "config": {
                "target_code": self.config.target_code,
                "strategy_ids": list(self.config.strategy_ids),
                "start_date": self.config.start_date.isoformat(),
                "end_date": self.config.end_date.isoformat(),
                "push": self.config.push,
            },
            "total_days": self.total_days,
            "days_with_signals": self.days_with_signals,
            "total_passed": self.total_passed,
            "total_blocked": self.total_blocked,
            "sandbox_messages": self.sandbox_messages,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
            "signals": [s.to_dict() for s in self.signals],
        }


# ---------------------------------------------------------------------- #
# Runner
# ---------------------------------------------------------------------- #
class DailySignalReplaySession:
    """单 session 单线程跑；全局 VirtualClock 同时只能被一个 session 占用."""

    def __init__(
        self,
        config: DailySignalReplayConfig,
        progress_cb: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self._config = config
        self._progress_cb = progress_cb
        self._cleanup_dir: Path | None = None
        self._closed = False
        self._singleton_restores: list[tuple[Any, str, Any]] = []

    def __enter__(self) -> "DailySignalReplaySession":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        # 还原单例（顺序：先还原再删临时目录）
        for module, attr, prev in self._singleton_restores:
            try:
                setattr(module, attr, prev)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "还原单例失败 %s.%s: %s", module.__name__, attr, exc
                )
        self._singleton_restores.clear()
        if self._cleanup_dir is not None and self._cleanup_dir.exists():
            try:
                shutil.rmtree(self._cleanup_dir)
            except OSError:
                logger.warning("清理临时目录失败 %s", self._cleanup_dir)

    def _swap_singleton(self, module: Any, attr: str, new_value: Any) -> None:
        self._singleton_restores.append(
            (module, attr, getattr(module, attr, None))
        )
        setattr(module, attr, new_value)

    # ------------------------------------------------------------------ #
    def run(self) -> DailySignalReport:
        if self._config.start_date > self._config.end_date:
            raise ValueError("start_date 不能晚于 end_date")
        if not self._config.target_code or not self._config.target_code.isdigit():
            raise ValueError("target_code 必须是 6 位数字")
        if not self._config.strategy_ids:
            raise ValueError("strategy_ids 不能为空")

        start = time.perf_counter()
        previous_clock, envs = self._setup()
        try:
            return self._run_inner(start)
        finally:
            set_clock(previous_clock)
            self._restore_envs(envs)
            self.close()

    # ------------------------------------------------------------------ #
    def _setup(self) -> tuple[Any, dict[str, str | None]]:
        tmp = Path(tempfile.mkdtemp(prefix="qt_daily_signal_"))
        self._cleanup_dir = tmp
        logger.info("daily-signal replay 临时目录: %s", tmp)

        # 隔离 watchlist + signal_store + signal_subscription
        # 关键：必须隔离订阅表为空 → resolve_scan_targets 走 fallback (自选 ×
        # strategies)，否则生产订阅表非空时会强制 subscription 模式，
        # 没匹配的 (code, strategy) 就 targets=0 → 0 信号
        from data import (
            signal_subscription_store as sub_mod,
            watchlist_store as wl_mod,
        )
        from signals import store as sig_mod

        new_wl = wl_mod.WatchlistStore(
            db_path=tmp / "watchlist.db",
            seed_config=tmp / "_no_seed.yaml",
        )
        # 加目标 code 到临时 watchlist（scanner 从这里读）
        try:
            new_wl.add(code=self._config.target_code, name="")
        except Exception:  # noqa: BLE001
            pass
        self._swap_singleton(wl_mod, "_DEFAULT", new_wl)

        # 临时空订阅表 → fallback 模式
        self._swap_singleton(
            sub_mod,
            "_DEFAULT",
            sub_mod.SubscriptionStore(db_path=tmp / "signal_subscription.db"),
        )

        self._swap_singleton(
            sig_mod, "_DEFAULT", sig_mod.SignalStore(db_path=tmp / "signals.db")
        )

        # 强制飞书沙盒
        envs_to_restore: dict[str, str | None] = {
            "QT_FEISHU_SANDBOX": os.environ.get("QT_FEISHU_SANDBOX"),
        }
        os.environ["QT_FEISHU_SANDBOX"] = "1"

        from signals import feishu as feishu_mod

        feishu_mod._SANDBOX_BUFFER.clear()

        # 起始 VirtualClock 在 start_date 收盘后
        clock = VirtualClock(
            datetime.combine(self._config.start_date, dt_time(15, 0, 0))
        )
        previous = set_clock(clock)
        return previous, envs_to_restore

    def _restore_envs(self, envs: dict[str, str | None]) -> None:
        for k, v in envs.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    # ------------------------------------------------------------------ #
    def _run_inner(self, start_perf: float) -> DailySignalReport:
        from scripts.daily_signal_scan import (
            REGISTERED_STRATEGIES,
            STRATEGY_BY_ID,
            StrategySpec,
            _scan_all,
        )
        from utils.clock import get_clock

        # 解析 strategy_ids → StrategySpec：
        # - 静态策略：从 STRATEGY_BY_ID 直接取
        # - AI/DSL 策略：promote 后的 class 在 api.routers.backtest._STRATEGY_REGISTRY
        #   构造 StrategySpec 包一层即可走 cerebro
        from api.routers.backtest import _STRATEGY_REGISTRY as cerebro_registry

        target_specs: list[StrategySpec] = []
        for sid in self._config.strategy_ids:
            spec = STRATEGY_BY_ID.get(sid)
            if spec is not None:
                target_specs.append(spec)
                continue
            cls = cerebro_registry.get(sid)
            if cls is not None:
                target_specs.append(StrategySpec(id=sid, cls=cls, name=sid))
                continue
            logger.warning("daily-signal: 未识别 strategy_id=%s（静态/DSL 都不在）", sid)

        if not target_specs:
            logger.warning("daily-signal: 所有 strategy_id 都解析失败")
            target_specs = []

        watchlist = [
            {"code": self._config.target_code, "name": ""},
        ]
        clock = get_clock()
        if not isinstance(clock, VirtualClock):
            raise RuntimeError("VirtualClock 未在 _setup 阶段成功设入全局")

        all_days = _trading_days(
            self._config.start_date,
            self._config.end_date,
            skip_weekends=self._config.skip_weekends,
        )
        report = DailySignalReport(config=self._config, total_days=len(all_days))
        if not all_days:
            self._emit("done", {"reason": "no_days"})
            report.elapsed_seconds = time.perf_counter() - start_perf
            return report

        from risk import filter_signals, load_risk_rules
        from signals.feishu import send_daily_summary
        from signals.store import get_default_store

        rules = load_risk_rules()

        # 虚拟持仓状态 —— 跟踪 (code, strategy) 是否已经发过 BUY 但还没 SELL，
        # 用于过滤"已持仓还发 BUY"和"已空仓还发 SELL"的伪信号（每日独立扫描的副作用）。
        # 真实 cron 跑法没有这个上下文，所以会重复推送；演练里强制模拟连续持仓。
        held: set[tuple[str, str]] = set()

        for i, d in enumerate(all_days, 1):
            clock.set_to(datetime.combine(d, dt_time(15, 0, 0)))
            try:
                hits, _prices = _scan_all(
                    watchlist,
                    strategies=tuple(target_specs) if target_specs else REGISTERED_STRATEGIES,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("daily scan @ %s 失败: %s", d, exc)
                continue

            # 跨日去重：基于虚拟持仓状态过滤
            if hits:
                filtered: list[dict[str, Any]] = []
                for s in hits:
                    key = (str(s.get("code", "")), str(s.get("strategy", "")))
                    sig_type = str(s.get("type", "")).upper()
                    if sig_type == "BUY":
                        if key in held:
                            continue  # 已持仓，BUY 多余
                        held.add(key)
                        filtered.append(s)
                    elif sig_type == "SELL":
                        if key not in held:
                            continue  # 空仓，SELL 多余
                        held.discard(key)
                        filtered.append(s)
                    else:
                        filtered.append(s)
                hits = filtered

            if not hits:
                self._emit(
                    "day",
                    {"date": d.isoformat(), "passed": 0, "blocked": 0, "index": i, "total": len(all_days)},
                )
                continue

            # 风控
            try:
                passed, blocked = filter_signals(hits, rules=rules)
            except Exception as exc:  # noqa: BLE001
                logger.warning("风控失败（视为全放行）: %s", exc)
                passed, blocked = hits, []

            # 落库（kind=eod，复用静态 EOD 路径）
            try:
                get_default_store().record_run(
                    passed=passed,
                    blocked=blocked,
                    kind="eod",
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("写库失败: %s", exc)

            # 飞书（强制 sandbox）
            if self._config.push and (passed or blocked):
                try:
                    send_daily_summary(
                        date=d.isoformat(),
                        stats={
                            "positions": 0,
                            "positions_detail": [],
                            "daily_pnl": None,
                        },
                        signals_today=[
                            {
                                "type": s.get("type"),
                                "code": s.get("code"),
                                "name": s.get("name") or s.get("code"),
                                "price": s.get("price"),
                                "strategy": s.get("strategy"),
                                "reason": s.get("reason"),
                            }
                            for s in passed[:20]
                        ],
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("飞书失败: %s", exc)

            # 收集事件
            for s in passed:
                report.signals.append(_to_event(s, d, blocked=False))
            for b in blocked:
                report.signals.append(_to_event(b, d, blocked=True))

            if passed or blocked:
                report.days_with_signals += 1
                report.total_passed += len(passed)
                report.total_blocked += len(blocked)

            self._emit(
                "day",
                {
                    "date": d.isoformat(),
                    "passed": len(passed),
                    "blocked": len(blocked),
                    "index": i,
                    "total": len(all_days),
                    "signals": [_to_event(s, d, blocked=False).to_dict() for s in passed]
                    + [_to_event(b, d, blocked=True).to_dict() for b in blocked],
                },
            )

        # 沙盒计数
        from signals import feishu as feishu_mod

        report.sandbox_messages = len(feishu_mod.sandbox_messages(limit=500))
        report.elapsed_seconds = time.perf_counter() - start_perf
        self._emit("done", {"summary": report.to_dict()})
        return report

    # ------------------------------------------------------------------ #
    def _emit(self, ev_type: str, data: dict[str, Any]) -> None:
        if self._progress_cb is None:
            return
        try:
            self._progress_cb(ev_type, data)
        except Exception:  # noqa: BLE001
            logger.exception("progress_cb 抛错（吞）")


# ---------------------------------------------------------------------- #
# helpers
# ---------------------------------------------------------------------- #
def _trading_days(
    start: date, end: date, *, skip_weekends: bool = True
) -> list[date]:
    out: list[date] = []
    cur = start
    while cur <= end:
        if not (skip_weekends and cur.weekday() >= 5):
            out.append(cur)
        cur += timedelta(days=1)
    return out


def _to_event(sig: dict[str, Any], d: date, *, blocked: bool) -> DailySignalEvent:
    return DailySignalEvent(
        date=d.isoformat(),
        type=str(sig.get("type") or "HOLD"),
        code=str(sig.get("code") or ""),
        name=str(sig.get("name") or ""),
        price=_safe_float(sig.get("price")),
        strategy=str(sig.get("strategy") or ""),
        reason=str(sig.get("reason") or ""),
        blocked=blocked,
        risk_rule=sig.get("risk_rule"),
        risk_reason=sig.get("risk_reason"),
    )


def _safe_float(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# 全局单任务锁
import threading as _threading

_GLOBAL_LOCK = _threading.Lock()


def acquire_global_slot() -> bool:
    return _GLOBAL_LOCK.acquire(blocking=False)


def release_global_slot() -> None:
    if _GLOBAL_LOCK.locked():
        _GLOBAL_LOCK.release()


__all__ = [
    "DailySignalReplayConfig",
    "DailySignalEvent",
    "DailySignalReport",
    "DailySignalReplaySession",
    "acquire_global_slot",
    "release_global_slot",
]
