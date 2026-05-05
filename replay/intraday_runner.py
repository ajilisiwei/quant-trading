"""分钟级回放（Sprint 17）— 时间机器：在某一天的盘中数据上加速回放信号触发流程.

设计目的：
- 不污染生产数据（临时 SignalStore / SubscriptionStore / AccountManager）
- 强制飞书沙盒（信号推送只入 ring buffer）
- 用 :class:`utils.clock.VirtualClock` 把时间设到当前 bar 时刻，让所有读 ``clock.now()``
  的代码（含 evaluator / signals.store）都看到虚拟时间
- 速度可控：极速 / 实时 / N 倍速

回放产物（:class:`IntradayReplayReport`）：每根 bar 的扫描统计 + 命中信号清单.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time as dt_time
from pathlib import Path
from typing import Any, Callable, Literal

import pandas as pd

from data.granularity import Granularity
from utils.clock import VirtualClock, set_clock

logger = logging.getLogger(__name__)


SpeedFactor = Literal["instant", "10x", "60x", "realtime"]
_SPEED_TABLE: dict[str, float] = {
    # value 是"每根 5min bar 的真实间隔（秒）"；instant=0 表示不 sleep
    "instant": 0.0,
    "60x": 5.0,        # 5min bar 真实 5 秒（60 倍速）
    "10x": 30.0,       # 5min bar 真实 30 秒（10 倍速）
    "realtime": 300.0, # 5min bar 真实 300 秒（1:1）
}


# ---------------------------------------------------------------------- #
# 配置 + 结果 dataclass
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class SubscriptionPair:
    code: str
    strategy_id: str


@dataclass(frozen=True)
class IntradayReplayConfig:
    """单次盘中回放配置."""

    target_date: date
    granularity: Granularity = Granularity.MIN_5
    speed: SpeedFactor = "instant"
    # 临时订阅：only 这些 (code, strategy_id) 进入扫描；空 = 用空订阅表 → 0 触发
    subscriptions: tuple[SubscriptionPair, ...] = ()
    push: bool = True  # 是否推沙盒（发真飞书需 QT_FEISHU_SANDBOX=0 + webhook 配置）


@dataclass(frozen=True)
class BarResult:
    bar_time: str           # ISO datetime
    bars_loaded: int
    triggered_passed: int
    triggered_blocked: int
    skipped_warmup: int
    skipped_no_data: int
    failed: int
    signals: tuple[dict[str, Any], ...] = ()  # 命中的信号
    # 每只订阅 code 在本 bar 的收盘价（用于前端画行情曲线）
    prices: tuple[dict[str, Any], ...] = ()  # [{code, close, change_pct?}]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["signals"] = [dict(s) for s in self.signals]
        d["prices"] = [dict(p) for p in self.prices]
        return d


@dataclass
class IntradayReplayReport:
    config: IntradayReplayConfig
    total_bars: int
    bars: list[BarResult] = field(default_factory=list)
    total_passed: int = 0
    total_blocked: int = 0
    total_failed: int = 0
    sandbox_messages: int = 0
    elapsed_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "config": {
                "target_date": self.config.target_date.isoformat(),
                "granularity": self.config.granularity.value,
                "speed": self.config.speed,
                "subscriptions": [
                    {"code": s.code, "strategy_id": s.strategy_id}
                    for s in self.config.subscriptions
                ],
                "push": self.config.push,
            },
            "total_bars": self.total_bars,
            "bars": [b.to_dict() for b in self.bars],
            "total_passed": self.total_passed,
            "total_blocked": self.total_blocked,
            "total_failed": self.total_failed,
            "sandbox_messages": self.sandbox_messages,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
        }


# ---------------------------------------------------------------------- #
# Runner
# ---------------------------------------------------------------------- #
class IntradayReplaySession:
    """单 session 单线程跑 — 全局 VirtualClock 同时只能被一个 session 占用.

    使用::

        with IntradayReplaySession(config) as sess:
            report = sess.run(progress_cb=on_event)
    """

    def __init__(
        self,
        config: IntradayReplayConfig,
        progress_cb: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self._config = config
        self._progress_cb = progress_cb
        self._cleanup_dir: Path | None = None
        self._closed = False
        # 单例还原表：回放结束必须把所有被替换的全局单例还原回原值
        self._singleton_restores: list[tuple[Any, str, Any]] = []

    # ------------------------------------------------------------------ #
    # context manager
    # ------------------------------------------------------------------ #
    def __enter__(self) -> "IntradayReplaySession":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        # 1. 先还原所有全局单例（必须在删临时目录之前，否则有进程访问已删 db）
        for module, attr, prev in self._singleton_restores:
            try:
                setattr(module, attr, prev)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "还原单例失败 %s.%s: %s", module.__name__, attr, exc
                )
        self._singleton_restores.clear()
        # 2. 删临时目录
        if self._cleanup_dir is not None and self._cleanup_dir.exists():
            try:
                shutil.rmtree(self._cleanup_dir)
            except OSError:
                logger.warning("清理临时目录失败 %s", self._cleanup_dir)

    def _swap_singleton(self, module: Any, attr: str, new_value: Any) -> None:
        """记录原值后替换全局单例；close 时自动还原."""
        self._singleton_restores.append((module, attr, getattr(module, attr, None)))
        setattr(module, attr, new_value)

    # ------------------------------------------------------------------ #
    # public
    # ------------------------------------------------------------------ #
    def run(self) -> IntradayReplayReport:
        if self._config.granularity == Granularity.DAILY:
            raise ValueError("intraday replay 不支持 DAILY 粒度")

        start = time.perf_counter()
        previous_clock, sandbox_envs_to_restore = self._setup()
        try:
            return self._run_inner(start)
        finally:
            set_clock(previous_clock)
            self._restore_envs(sandbox_envs_to_restore)
            self.close()

    # ------------------------------------------------------------------ #
    # 内部
    # ------------------------------------------------------------------ #
    def _setup(self) -> tuple[Any, dict[str, str | None]]:
        # 1. 临时目录
        tmp = Path(tempfile.mkdtemp(prefix="qt_intraday_replay_"))
        self._cleanup_dir = tmp
        logger.info("intraday replay 临时目录: %s", tmp)

        # 2. 拷贝 parquet（让 ParquetFeed 能从临时目录读真实数据）
        src = (
            Path(__file__).resolve().parent.parent
            / "data"
            / "intraday"
            / self._config.granularity.value
        )
        codes_needed = {s.code for s in self._config.subscriptions}
        intra_dir = (
            tmp / "intraday" / self._config.granularity.value
        )
        intra_dir.mkdir(parents=True, exist_ok=True)
        for code in codes_needed:
            src_file = src / f"{code}.parquet"
            if src_file.exists():
                shutil.copy(src_file, intra_dir / f"{code}.parquet")
            else:
                logger.warning(
                    "missing parquet for %s @ %s — 该 code 会 no_data",
                    code,
                    self._config.granularity.value,
                )

        # 3. 隔离 ParquetFeed 单例
        from data import feed as feed_mod
        from data.feed import ParquetFeed

        self._swap_singleton(feed_mod, "_DEFAULT", ParquetFeed(base_dir=tmp))

        # 4. 隔离 watchlist + signal_subscription + signal_store
        from data import (
            signal_subscription_store as sub_mod,
            watchlist_store as wl_mod,
        )
        from signals import store as sig_store_mod

        new_wl = wl_mod.WatchlistStore(
            db_path=tmp / "watchlist.db",
            seed_config=tmp / "_no_seed.yaml",  # 不存在 → 空表
        )
        self._swap_singleton(wl_mod, "_DEFAULT", new_wl)
        # 把订阅 codes 加入临时 watchlist（仅供 name 反查；非必须）
        for code in codes_needed:
            try:
                new_wl.add(code=code, name="")
            except Exception:  # noqa: BLE001
                pass

        new_sub = sub_mod.SubscriptionStore(
            db_path=tmp / "signal_subscription.db"
        )
        self._swap_singleton(sub_mod, "_DEFAULT", new_sub)
        for s in self._config.subscriptions:
            new_sub.upsert(
                code=s.code, strategy_id=s.strategy_id, kind="intraday"
            )

        self._swap_singleton(
            sig_store_mod, "_DEFAULT",
            sig_store_mod.SignalStore(db_path=tmp / "signals.db"),
        )

        # 临时 strategy store（如果回放时希望访问已有 promoted DSL，
        # 应该从生产 db 拷贝一份过来；这里直接用生产 db 保持只读访问）
        # —— 决策：保留生产 strategy store，不隔离。回放只是"读"策略定义，
        # 不会写入新策略 / 改 promoted 标志。

        # 5. AccountManager 不替换 — scanner 不会写账户，沿用生产 default 即可.
        # 之前替换会导致回放结束删临时目录后，生产 API 访问 _DEFAULT 时打不开 db.

        # 6. 飞书沙盒强制开
        import os

        envs_to_restore: dict[str, str | None] = {
            "QT_FEISHU_SANDBOX": os.environ.get("QT_FEISHU_SANDBOX"),
        }
        os.environ["QT_FEISHU_SANDBOX"] = "1"

        from signals import feishu as feishu_mod

        feishu_mod._SANDBOX_BUFFER.clear()

        # 7. 切到虚拟时钟（先停在当日 9:30）
        clock = VirtualClock(
            datetime.combine(self._config.target_date, dt_time(9, 30, 0))
        )
        previous = set_clock(clock)
        return previous, envs_to_restore

    def _restore_envs(self, envs: dict[str, str | None]) -> None:
        import os

        for k, v in envs.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _run_inner(self, start_perf: float) -> IntradayReplayReport:
        # 加载该日的 bar 时刻（从订阅里第一只 code 的 parquet 推导）
        bar_times = self._collect_bar_times()
        report = IntradayReplayReport(config=self._config, total_bars=len(bar_times))

        if not bar_times:
            logger.warning(
                "未找到 %s %s 的任何 bar — 检查数据/订阅",
                self._config.target_date,
                self._config.granularity.value,
            )
            self._emit("done", {"reason": "no_bars"})
            report.elapsed_seconds = time.perf_counter() - start_perf
            return report

        from scripts.intraday_signal_scan import run as run_scan

        # 推进虚拟时钟 + 单 bar 扫描
        clock = self._get_clock_handle()
        sleep_per_bar = _SPEED_TABLE.get(self._config.speed, 0.0)

        for i, ts in enumerate(bar_times, 1):
            clock.set_to(ts)
            try:
                stats = run_scan(
                    granularity=self._config.granularity,
                    push=self._config.push,
                    pull_data_first=False,
                    target_time=ts,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("scan @ %s 失败: %s", ts, exc)
                report.total_failed += 1
                continue

            # 取最近落库的本 bar 信号 — 仅当本 bar **真有新触发**时才拉
            #   当日去重压制下，stats.triggered_passed/blocked 为 0 时 scanner
            #   不会写入新 row；这时不能拿 signals.db 最新 row（那是上根 bar 的），
            #   否则前端会以为每根 bar 都触发，画一堆假 marker。
            new_signals: list[dict[str, Any]] = []
            if stats.triggered_passed > 0 or stats.triggered_blocked > 0:
                new_signals = self._fetch_signals_for_run()
            # 拉每只订阅 code 在本 bar 的 close（前端画曲线 + 触发点）
            prices = self._snapshot_prices(ts)

            bar = BarResult(
                bar_time=ts.isoformat(timespec="seconds"),
                bars_loaded=stats.bars_loaded,
                triggered_passed=stats.triggered_passed,
                triggered_blocked=stats.triggered_blocked,
                skipped_warmup=stats.skipped_warmup,
                skipped_no_data=stats.skipped_no_data,
                failed=stats.failed,
                signals=tuple(new_signals),
                prices=tuple(prices),
            )
            report.bars.append(bar)
            report.total_passed += stats.triggered_passed
            report.total_blocked += stats.triggered_blocked
            report.total_failed += stats.failed

            self._emit(
                "bar",
                {
                    **bar.to_dict(),
                    "index": i,
                    "total": len(bar_times),
                },
            )

            if sleep_per_bar > 0 and i < len(bar_times):
                time.sleep(sleep_per_bar)

        # 沙盒消息计数
        from signals import feishu as feishu_mod

        report.sandbox_messages = len(feishu_mod.sandbox_messages(limit=200))
        report.elapsed_seconds = time.perf_counter() - start_perf
        self._emit("done", {"summary": report.to_dict()})
        return report

    # ------------------------------------------------------------------ #
    def _collect_bar_times(self) -> list[datetime]:
        if not self._config.subscriptions:
            return []
        from data.feed import get_default_feed

        feed = get_default_feed()
        # 用任一 code 推 bar 时刻（同粒度同日的所有 code 应该一致）
        first = self._config.subscriptions[0].code
        df = feed.get_recent_bars(
            first,
            self._config.granularity,
            count=1000,
            end_time=datetime.combine(
                self._config.target_date, dt_time(15, 30, 0)
            ),
        )
        if df.empty:
            return []
        target = pd.Timestamp(self._config.target_date)
        cutoff = target + pd.Timedelta(days=1)
        day = df[
            (pd.to_datetime(df["date"]) >= target)
            & (pd.to_datetime(df["date"]) < cutoff)
        ]
        return [pd.Timestamp(d).to_pydatetime() for d in day["date"].tolist()]

    def _snapshot_prices(self, ts: datetime) -> list[dict[str, Any]]:
        """读每只订阅 code 在 ``ts`` 时刻的最后一根 bar close."""
        from data.feed import get_default_feed

        feed = get_default_feed()
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for sub in self._config.subscriptions:
            if sub.code in seen:
                continue
            seen.add(sub.code)
            try:
                df = feed.get_recent_bars(
                    sub.code,
                    self._config.granularity,
                    count=2,
                    end_time=ts,
                )
            except Exception:  # noqa: BLE001
                continue
            if df is None or df.empty:
                continue
            close = float(df.iloc[-1]["close"])
            entry = {"code": sub.code, "close": round(close, 4)}
            # 当 bar 含 change_pct 字段就带上
            if "change_pct" in df.columns:
                try:
                    entry["change_pct"] = round(
                        float(df.iloc[-1]["change_pct"]), 3
                    )
                except (TypeError, ValueError):
                    pass
            out.append(entry)
        return out

    def _fetch_signals_for_run(self) -> list[dict[str, Any]]:
        """读临时 signals.db 最近一次 run 的 intraday 信号."""
        from signals.store import get_default_store

        store = get_default_store()
        rows = store.list_signals(kind="intraday")
        if not rows:
            return []
        latest_run = rows[0].get("run_id") or rows[0].get("run_at")
        # 取相同 run_at/run_id 的所有条目
        latest = [
            r
            for r in rows
            if (r.get("run_id") or r.get("run_at")) == latest_run
        ]
        # 去掉历史已经报过的：只保留 ts 比上次 emit 大的
        return [
            {
                "code": r.get("code"),
                "name": r.get("name"),
                "side": r.get("type"),
                "price": r.get("price"),
                "strategy": r.get("strategy"),
                "reason": r.get("reason"),
                "blocked": bool(r.get("blocked")),
            }
            for r in latest
        ]

    def _get_clock_handle(self) -> VirtualClock:
        from utils.clock import get_clock

        c = get_clock()
        if not isinstance(c, VirtualClock):
            raise RuntimeError("VirtualClock 未在 _setup 阶段成功设入全局")
        return c

    def _emit(self, ev_type: str, data: dict[str, Any]) -> None:
        if self._progress_cb is None:
            return
        try:
            self._progress_cb(ev_type, data)
        except Exception:  # noqa: BLE001
            logger.exception("progress_cb 抛错（吞）")


# ---------------------------------------------------------------------- #
# 单任务全局锁（避免多个回放争用 VirtualClock）
# ---------------------------------------------------------------------- #
import threading as _threading

_GLOBAL_LOCK = _threading.Lock()


def acquire_global_slot(timeout: float = 0.0) -> bool:
    return _GLOBAL_LOCK.acquire(timeout=timeout if timeout > 0 else False)


def release_global_slot() -> None:
    if _GLOBAL_LOCK.locked():
        _GLOBAL_LOCK.release()


__all__ = [
    "SpeedFactor",
    "SubscriptionPair",
    "IntradayReplayConfig",
    "BarResult",
    "IntradayReplayReport",
    "IntradayReplaySession",
    "acquire_global_slot",
    "release_global_slot",
]
