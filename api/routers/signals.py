"""``/api/signals`` —— 信号扫描 + 历史查询.

Sprint 1 简化版：同步扫描（快），结果存内存 cache，进程重启丢失。
Sprint 2 计划：异步任务 + SSE 进度 + SQLite 持久化。
"""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import APIRouter, Depends

from api.auth import require_token
from api.envelope import Envelope, success
from api.state import SCAN_CACHE
from risk import filter_signals, load_risk_rules

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/signals",
    tags=["signals"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# POST /api/signals/scan —— 同步触发扫描
# ---------------------------------------------------------------------- #
@router.post("/scan", response_model=Envelope, summary="立即扫描 watchlist × 策略")
def scan() -> Envelope:
    from scripts.daily_signal_scan import _load_watchlist, _scan_all

    started = time.perf_counter()

    watchlist = _load_watchlist()
    if not watchlist:
        SCAN_CACHE.store([], [], 0, 0)
        return success(
            {
                "passed": 0,
                "blocked": 0,
                "total": 0,
                "duration_ms": 0,
                "items": [],
                "blocked_items": [],
                "note": "watchlist 为空",
            }
        )

    try:
        signals, _prices = _scan_all(watchlist)
    except Exception as exc:  # noqa: BLE001
        logger.exception("信号扫描失败")
        return success(
            {
                "passed": 0,
                "blocked": 0,
                "total": 0,
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "items": [],
                "blocked_items": [],
                "error": str(exc),
            }
        )

    rules = load_risk_rules()
    passed, blocked = filter_signals(signals, rules=rules)
    duration_ms = int((time.perf_counter() - started) * 1000)
    SCAN_CACHE.store(passed, blocked, 120, duration_ms)

    return success(
        {
            "passed": len(passed),
            "blocked": len(blocked),
            "total": len(signals),
            "duration_ms": duration_ms,
            "items": [_serialize(s) for s in passed],
            "blocked_items": [_serialize(b) for b in blocked],
        }
    )


# ---------------------------------------------------------------------- #
# GET /api/signals/today
# ---------------------------------------------------------------------- #
@router.get("/today", response_model=Envelope, summary="最近一次扫描结果")
def today() -> Envelope:
    snap = SCAN_CACHE.snapshot()
    passed = len(snap["signals"])
    blocked = len(snap["blocked"])
    return success(
        {
            "scan_at": snap["scan_at"],
            "lookback_days": snap["lookback_days"],
            "duration_ms": snap["duration_ms"],
            "items": [_serialize(s) for s in snap["signals"]],
            "blocked_items": [_serialize(b) for b in snap["blocked"]],
            "passed": passed,
            "blocked": blocked,
            "total": passed + blocked,
        }
    )


# ---------------------------------------------------------------------- #
# GET /api/signals/history —— 历史信号（暂未持久化）
# ---------------------------------------------------------------------- #
@router.get("/history", response_model=Envelope, summary="历史信号（占位）")
def history() -> Envelope:
    return success(
        {
            "items": [],
            "total": 0,
            "note": "信号历史尚未持久化；Sprint 2 升级后落 SQLite",
        }
    )


# ---------------------------------------------------------------------- #
# Helpers
# ---------------------------------------------------------------------- #
def _serialize(sig: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": sig.get("type"),
        "code": sig.get("code"),
        "name": sig.get("name"),
        "price": sig.get("price"),
        "date": sig.get("date"),
        "strategy": sig.get("strategy"),
        "reason": sig.get("reason"),
        "risk_rule": sig.get("risk_rule"),
        "risk_reason": sig.get("risk_reason"),
    }
