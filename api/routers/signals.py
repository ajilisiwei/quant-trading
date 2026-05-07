"""``/api/signals`` —— 信号扫描 + 历史查询.

Sprint 2 升级：
- 扫描结果除内存缓存外，**同步落库** 到 ``data/signals.db``
  （``signals.store.SignalStore``），``/history`` 直接查表。
- 新增异步扫描 ``POST /api/signals/scan/async`` + SSE
  ``GET /api/signals/scan/{task_id}/events``。
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from api.state import SCAN_CACHE
from api.tasks import REGISTRY
from data.signal_subscription_store import (
    NotFoundError as SubscriptionNotFound,
    SubscriptionError,
    VALID_KINDS,
    get_default_store as get_subscription_store,
)
from risk import filter_signals, load_risk_rules
from signals import feishu as feishu_mod
from signals.store import get_default_store
from utils.clock import today_str

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/signals",
    tags=["signals"],
    dependencies=[Depends(require_token)],
)


def _maybe_push_summary_in_sandbox(
    passed: list[dict[str, Any]],
    blocked: list[dict[str, Any]],
) -> None:
    """沙盒模式下，每次手动扫描自动推送一次每日简报到沙盒 buffer.

    生产路径（cron 入口 ``scripts/daily_signal_scan.main``）依然只在它自己的流程
    里调 ``send_daily_summary``；这里只在 ``QT_FEISHU_SANDBOX=1`` 时补一份给前端
    联调用，**绝不**在沙盒关闭时打到真实 webhook.
    """
    if not feishu_mod.is_sandbox():
        return
    try:
        feishu_mod.send_daily_summary(
            date=today_str(),
            stats={"positions": 0, "positions_detail": [], "daily_pnl": None},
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
        logger.warning("沙盒推送每日简报失败（不阻塞）: %s", exc)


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

    # 当日同组合去重 — 避免一天内多次手动触发同 (code, type, strategy) 时重复推送
    from signals.store import dedup_today_signals
    from utils.clock import today as clock_today

    today_iso = clock_today().isoformat()
    new_passed = dedup_today_signals(passed, today_iso, kind="eod")
    new_blocked = dedup_today_signals(blocked, today_iso, kind="eod")
    suppressed = (
        (len(passed) - len(new_passed)) + (len(blocked) - len(new_blocked))
    )
    if suppressed > 0:
        logger.info("EOD 当日去重压制 %d 条已发过的信号", suppressed)
    passed, blocked = new_passed, new_blocked

    duration_ms = int((time.perf_counter() - started) * 1000)
    SCAN_CACHE.store(passed, blocked, 120, duration_ms)

    # 落库历史（失败仅记日志，不影响响应）
    run_id = get_default_store().record_run(passed=passed, blocked=blocked)

    _maybe_push_summary_in_sandbox(passed, blocked)

    return success(
        {
            "run_id": run_id,
            "passed": len(passed),
            "blocked": len(blocked),
            "total": len(signals),
            "duration_ms": duration_ms,
            "items": [_serialize(s) for s in passed],
            "blocked_items": [_serialize(b) for b in blocked],
            "deduped": suppressed,
        }
    )


# ---------------------------------------------------------------------- #
# POST /api/signals/scan/async —— 异步扫描（立即返回 task_id）
# ---------------------------------------------------------------------- #
@router.post(
    "/scan/async",
    response_model=Envelope,
    summary="异步触发扫描；立刻返回 task_id，监听 SSE 拿进度",
)
def scan_async() -> Envelope:
    from scripts.daily_signal_scan import _load_watchlist, _scan_all

    def target(update):
        started = time.perf_counter()
        watchlist = _load_watchlist()
        total = len(watchlist)
        update("progress", {"current": 0, "total": total, "phase": "init"})
        if not watchlist:
            SCAN_CACHE.store([], [], 0, 0)
            return {
                "passed": 0,
                "blocked": 0,
                "total": 0,
                "duration_ms": 0,
                "items": [],
                "blocked_items": [],
                "note": "watchlist 为空",
            }

        def progress_cb(current: int, total: int, item: dict[str, str]) -> None:
            update(
                "progress",
                {
                    "current": current,
                    "total": total,
                    "phase": "scanning",
                    "current_code": item.get("code"),
                    "current_name": item.get("name"),
                },
            )

        signals, _prices = _scan_all(watchlist, progress_cb=progress_cb)
        update(
            "progress", {"current": total, "total": total, "phase": "filtering"}
        )

        rules = load_risk_rules()
        passed, blocked = filter_signals(signals, rules=rules)

        # 当日同组合去重（与同步 /scan 一致）
        from signals.store import dedup_today_signals
        from utils.clock import today as clock_today

        today_iso = clock_today().isoformat()
        passed = dedup_today_signals(passed, today_iso, kind="eod")
        blocked = dedup_today_signals(blocked, today_iso, kind="eod")

        duration_ms = int((time.perf_counter() - started) * 1000)
        SCAN_CACHE.store(passed, blocked, 120, duration_ms)
        run_id = get_default_store().record_run(passed=passed, blocked=blocked)

        _maybe_push_summary_in_sandbox(passed, blocked)

        return {
            "run_id": run_id,
            "passed": len(passed),
            "blocked": len(blocked),
            "total": len(signals),
            "duration_ms": duration_ms,
            "items": [_serialize(s) for s in passed],
            "blocked_items": [_serialize(b) for b in blocked],
        }

    task_id = REGISTRY.submit(kind="signals.scan", target=target)
    return success({"task_id": task_id, "kind": "signals.scan"})


@router.get(
    "/scan/{task_id}/events",
    summary="SSE：订阅扫描任务进度",
)
def scan_events(task_id: str):
    """SSE 进度流。前端::

        const es = new EventSource('/api/signals/scan/<id>/events');
        es.onmessage = (e) => console.log(JSON.parse(e.data));
    """

    def stream():
        for ev in REGISTRY.subscribe(task_id):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/scan/{task_id}",
    response_model=Envelope,
    summary="任务状态快照（SSE 之外的兜底查询）",
)
def scan_task_status(task_id: str) -> Envelope:
    task = REGISTRY.get(task_id)
    if task is None:
        return success({"status": "not_found"})
    return success(task.as_dict())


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
# GET /api/signals/history —— SQLite 落库历史
# ---------------------------------------------------------------------- #
@router.get(
    "/history",
    response_model=Envelope,
    summary="历史信号（含放行 + 拦截）",
)
def history(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    type_filter: str | None = Query(
        None, alias="type", description="BUY / SELL / HOLD（可选）"
    ),
    code: str | None = Query(None, description="代码精确匹配"),
    blocked: bool | None = Query(None, description="只看拦截 / 只看放行"),
    since: str | None = Query(
        None, description="起始日期（ISO8601 含时分；按 run_at 过滤）"
    ),
) -> Envelope:
    store = get_default_store()
    items = store.list_signals(
        limit=limit,
        offset=offset,
        type_filter=type_filter,
        code=code,
        blocked=blocked,
        since=since,
    )
    total = store.count(
        type_filter=type_filter, code=code, blocked=blocked, since=since
    )
    return success({"items": items, "total": total, "limit": limit, "offset": offset})


# ---------------------------------------------------------------------- #
# Sprint 3 · P1-12 — 半自动审核
# ---------------------------------------------------------------------- #
@router.get(
    "/pending",
    response_model=Envelope,
    summary="待审核信号（放行 + 未决策，默认仅 BUY）",
)
def pending(
    limit: int = Query(50, ge=1, le=200),
    type_filter: str | None = Query("BUY", alias="type"),
) -> Envelope:
    items = get_default_store().list_pending(
        limit=limit, type_filter=type_filter
    )
    return success({"items": items, "total": len(items)})


class DecideRequest(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    note: str = Field("", max_length=300)


@router.post(
    "/{signal_id}/decide",
    response_model=Envelope,
    summary="对单条放行信号录入审核结果（approve / reject）",
)
def decide(signal_id: int, body: DecideRequest) -> Envelope:
    store = get_default_store()
    sig = store.get_signal(signal_id)
    if sig is None:
        raise APIError(f"信号 {signal_id} 不存在", code=Code.NOT_FOUND)
    if sig.get("blocked"):
        raise APIError(
            f"信号 {signal_id} 已被风控拦截，无法审核",
            code=Code.BAD_REQUEST,
        )
    ok = store.record_decision(signal_id, body.decision, note=body.note)
    if not ok:
        raise APIError(
            f"信号 {signal_id} 决策写入失败", code=Code.INTERNAL_ERROR
        )
    updated = store.get_signal(signal_id)
    return success(updated)


# ---------------------------------------------------------------------- #
# Sprint 18 — 已读管理
# 注：静态前缀路由（/batch/* / /unread-count / /read-all-today）必须**在**
# 参数化 ``/{signal_id}/read`` **之前**注册；FastAPI 按声明顺序匹配。
# ---------------------------------------------------------------------- #
class _BatchReadRequest(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=500)


@router.get(
    "/unread-count",
    response_model=Envelope,
    summary="今日未读信号计数（轻量轮询用）",
)
def unread_count() -> Envelope:
    store = get_default_store()
    eod = store.count_unread(kind="eod")
    intraday = store.count_unread(kind="intraday")
    return success(
        {
            "eod": eod,
            "intraday": intraday,
            "total": eod + intraday,
            "as_of": today_str(),
        }
    )


@router.post(
    "/batch/read",
    response_model=Envelope,
    summary="批量标已读（最多 500 条 / 次）",
)
def batch_mark_read(body: _BatchReadRequest) -> Envelope:
    n = get_default_store().mark_read(body.ids)
    return success({"updated": n, "requested": len(body.ids)})


@router.post(
    "/batch/unread",
    response_model=Envelope,
    summary="批量撤销已读",
)
def batch_mark_unread(body: _BatchReadRequest) -> Envelope:
    n = get_default_store().mark_unread(body.ids)
    return success({"updated": n, "requested": len(body.ids)})


@router.post(
    "/read-all-today",
    response_model=Envelope,
    summary="今日所有未读一键已读（kind 可选过滤）",
)
def mark_all_read_today(
    kind: str | None = Query(None, pattern="^(eod|intraday)$"),
) -> Envelope:
    n = get_default_store().mark_all_read_today(kind=kind)
    return success({"updated": n, "kind": kind or "all"})


@router.post(
    "/{signal_id}/read",
    response_model=Envelope,
    summary="把单条信号标为已读",
)
def mark_signal_read(signal_id: int) -> Envelope:
    store = get_default_store()
    if store.get_signal(signal_id) is None:
        raise APIError(f"信号 {signal_id} 不存在", code=Code.NOT_FOUND)
    store.mark_read([signal_id])
    return success(store.get_signal(signal_id))


@router.post(
    "/{signal_id}/unread",
    response_model=Envelope,
    summary="撤销单条信号的已读标记",
)
def mark_signal_unread(signal_id: int) -> Envelope:
    store = get_default_store()
    if store.get_signal(signal_id) is None:
        raise APIError(f"信号 {signal_id} 不存在", code=Code.NOT_FOUND)
    store.mark_unread([signal_id])
    return success(store.get_signal(signal_id))


# ---------------------------------------------------------------------- #
# GET /api/signals/runs —— 近 N 次扫描元信息
# ---------------------------------------------------------------------- #
@router.get(
    "/runs",
    response_model=Envelope,
    summary="近 N 次扫描元信息（聚合）",
)
def runs(limit: int = Query(30, ge=1, le=200)) -> Envelope:
    items = get_default_store().list_runs(limit=limit)
    return success({"items": items, "total": len(items)})


# ---------------------------------------------------------------------- #
# Sprint 16 Task 89 — Intraday signals
# ---------------------------------------------------------------------- #
@router.get(
    "/intraday/today",
    response_model=Envelope,
    summary="今日盘中信号（kind=intraday，按 run_at 倒序）",
)
def intraday_today() -> Envelope:
    """查 ``signals.db kind=intraday`` 中 today_str() 起的全部信号."""
    items = get_default_store().list_signals(
        kind="intraday",
        since=today_str(),
        limit=200,
    )
    return success(
        {
            "items": items,
            "total": len(items),
            "scan_at": today_str(),
            "source": "signals.db kind=intraday",
        }
    )


class ScanIntradayRequest(BaseModel):
    period: str = Field("5min", description="粒度：1min/5min/15min/30min/60min")
    push: bool = True
    pull_data_first: bool = True


@router.post(
    "/scan-intraday",
    response_model=Envelope,
    summary="立即跑一次盘中信号扫描（同步）",
)
def scan_intraday(body: ScanIntradayRequest) -> Envelope:
    """同步调用 ``scripts.intraday_signal_scan.run``.

    ``pull_data_first=True`` 时会先内嵌一次数据拉取（``intraday_data_pipeline``
    lookback 2 天）；若调用方刚刚 refresh 过，可置 False 节省 RTT。
    """
    from data.granularity import Granularity
    from scripts.intraday_signal_scan import run as run_scan

    try:
        gran = Granularity.from_str(body.period)
    except (ValueError, KeyError) as exc:
        raise APIError(f"非法 period: {body.period}", code=Code.INVALID_INPUT) from exc
    if gran == Granularity.DAILY:
        raise APIError("此端点仅用于分钟级", code=Code.INVALID_INPUT)

    try:
        stats = run_scan(
            granularity=gran,
            push=body.push,
            pull_data_first=body.pull_data_first,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("intraday scan 失败")
        raise APIError(f"intraday scan failed: {exc!s}", code=Code.INTERNAL_ERROR) from exc

    payload = stats.as_dict()
    payload["success"] = stats.failed == 0
    return success(payload)


# ---------------------------------------------------------------------- #
# Sprint 17 — 信号订阅 (标的 × 策略 配置化扫描)
# ---------------------------------------------------------------------- #
class SubscriptionPayload(BaseModel):
    code: str = Field(..., min_length=1, max_length=16)
    strategy_id: str = Field(..., min_length=1, max_length=64)
    kind: str = Field("both", description="eod / intraday / both")
    enabled: bool = True
    note: str = ""


class SubscriptionUpdatePayload(BaseModel):
    enabled: bool | None = None
    note: str | None = None


class SubscriptionBulkOp(BaseModel):
    op: str = Field(..., description="upsert | delete")
    code: str | None = None
    strategy_id: str | None = None
    kind: str = "both"
    enabled: bool = True
    note: str = ""
    id: int | None = None


class SubscriptionBulkPayload(BaseModel):
    operations: list[SubscriptionBulkOp]


class SubscriptionImportPayload(BaseModel):
    codes: list[str] = Field(..., min_length=1)
    strategy_ids: list[str] = Field(..., min_length=1)
    kind: str = "both"
    skip_existing: bool = True


@router.get(
    "/subscriptions",
    response_model=Envelope,
    summary="列出信号订阅 (标的 × 策略)",
)
def list_subscriptions(
    kind: str | None = Query(None, description="eod / intraday / both"),
    code: str | None = None,
    strategy_id: str | None = None,
    enabled: bool | None = None,
) -> Envelope:
    if kind is not None and kind not in VALID_KINDS:
        raise APIError(
            f"kind 必须是 {VALID_KINDS} 之一", code=Code.BAD_REQUEST
        )
    items = get_subscription_store().list_all(
        kind=kind, code=code, strategy_id=strategy_id, enabled=enabled,
    )
    return success(
        {
            "items": [s.to_dict() for s in items],
            "total": len(items),
            "mode": "subscription" if items else "fallback",
        }
    )


@router.get(
    "/subscriptions/matrix",
    response_model=Envelope,
    summary="订阅矩阵视图 (codes × strategies)",
)
def subscriptions_matrix() -> Envelope:
    """前端勾选界面的数据源.

    返回结构::

        {
            cells: { code: { strategy_id: { kinds: { eod?: {id, enabled},
                                                     intraday?: {id, enabled},
                                                     both?: {id, enabled} } } } },
            total: <int>,
        }
    """
    store = get_subscription_store()
    return success(
        {
            "cells": store.matrix(),
            "total": store.count(),
        }
    )


@router.post(
    "/subscriptions",
    response_model=Envelope,
    summary="新增 / 更新订阅",
)
def upsert_subscription(payload: SubscriptionPayload) -> Envelope:
    try:
        sub = get_subscription_store().upsert(
            code=payload.code,
            strategy_id=payload.strategy_id,
            kind=payload.kind,
            enabled=payload.enabled,
            note=payload.note,
        )
    except SubscriptionError as exc:
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc
    return success(sub.to_dict())


@router.put(
    "/subscriptions/{sub_id}",
    response_model=Envelope,
    summary="修改订阅 (enabled / note)",
)
def update_subscription(
    sub_id: int, payload: SubscriptionUpdatePayload
) -> Envelope:
    try:
        sub = get_subscription_store().update(
            sub_id,
            enabled=payload.enabled,
            note=payload.note,
        )
    except SubscriptionNotFound as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc
    except SubscriptionError as exc:
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc
    return success(sub.to_dict())


@router.delete(
    "/subscriptions/{sub_id}",
    response_model=Envelope,
    summary="删除订阅",
)
def delete_subscription(sub_id: int) -> Envelope:
    try:
        get_subscription_store().delete(sub_id)
    except SubscriptionNotFound as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc
    return success({"id": sub_id, "deleted": True})


@router.post(
    "/subscriptions/bulk",
    response_model=Envelope,
    summary="批量 upsert / delete 订阅",
)
def bulk_subscriptions(payload: SubscriptionBulkPayload) -> Envelope:
    ops = [op.model_dump() for op in payload.operations]
    result = get_subscription_store().bulk_apply(ops)
    return success(result)


@router.post(
    "/subscriptions/import-defaults",
    response_model=Envelope,
    summary="一键写入 codes × strategies 默认订阅",
)
def import_default_subscriptions(payload: SubscriptionImportPayload) -> Envelope:
    try:
        added = get_subscription_store().import_defaults(
            codes=payload.codes,
            strategy_ids=payload.strategy_ids,
            kind=payload.kind,
            skip_existing=payload.skip_existing,
        )
    except SubscriptionError as exc:
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc
    return success({"added": added})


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
        "atr": sig.get("atr"),
        "stop_loss": sig.get("stop_loss"),
        "take_profit": sig.get("take_profit"),
    }
