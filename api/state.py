"""进程内状态缓存：scan 结果、任务表等.

简单内存存储；进程重启会丢失。Sprint 2 计划升级为 SQLite 持久化。
"""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Any


class ScanCache:
    """最近一次信号扫描的内存缓存."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._signals: list[dict[str, Any]] = []
        self._blocked: list[dict[str, Any]] = []
        self._scan_at: str | None = None
        self._lookback_days: int = 0
        self._duration_ms: int = 0

    def store(
        self,
        signals: list[dict[str, Any]],
        blocked: list[dict[str, Any]],
        lookback_days: int,
        duration_ms: int,
    ) -> None:
        with self._lock:
            self._signals = signals
            self._blocked = blocked
            self._scan_at = datetime.now().isoformat(timespec="seconds")
            self._lookback_days = lookback_days
            self._duration_ms = duration_ms

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "scan_at": self._scan_at,
                "lookback_days": self._lookback_days,
                "duration_ms": self._duration_ms,
                "signals": list(self._signals),
                "blocked": list(self._blocked),
            }


SCAN_CACHE = ScanCache()
