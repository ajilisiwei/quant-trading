"""``/api/replay`` —— 历史快放（forward test）API.

设计：
- ``POST /api/replay/start`` 提交一次回放，返回 task_id（异步跑）
- ``GET /api/replay/{task_id}`` 状态快照
- ``GET /api/replay/{task_id}/events`` SSE 进度流
- ``GET /api/replay/{task_id}/report`` 最终报告（跑完才有）
- ``GET /api/replay/history`` 落库的历史 replay 列表
- ``DELETE /api/replay/{task_id}`` 中断 + 清理

复用 :mod:`api.tasks` 的 REGISTRY 异步框架，进度通过 callback → update("progress") → SSE 推到前端。
"""

from __future__ import annotations

import json
import logging
from datetime import date as date_cls
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from api.tasks import REGISTRY
from data.fees import FeeModel
from replay.runner import (
    AccountConfig,
    DEFAULT_HISTORY_DIR,
    ReplayConfig,
    ReplayProgress,
    ReplaySession,
    generate_trading_days,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/replay",
    tags=["replay"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# Pydantic 请求 schemas
# ---------------------------------------------------------------------- #
class AccountConfigBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    initial_cash: float = Field(..., ge=0)
    strategy_id: str = Field(..., min_length=1, max_length=64)
    description: str = Field("", max_length=200)


class FeeModelBody(BaseModel):
    commission_rate: float = 2.5e-4
    stamp_duty_rate: float = 5e-4
    transfer_fee_rate: float = 1e-5
    min_commission: float = 5.0


class StartReplayBody(BaseModel):
    """``POST /api/replay/start`` 请求体."""

    start_date: date_cls
    end_date: date_cls
    accounts: list[AccountConfigBody]
    watchlist: list[str] | None = None
    push_to_feishu: bool = False
    use_temporary_dir: bool = True
    skip_weekends: bool = True
    liquidity_pct: float = 0.01
    fee_model: FeeModelBody | None = None

    @field_validator("end_date")
    @classmethod
    def _end_after_start(cls, v: date_cls, info) -> date_cls:
        start = info.data.get("start_date")
        if start is not None and v < start:
            raise ValueError("end_date 必须 ≥ start_date")
        return v

    @field_validator("accounts")
    @classmethod
    def _accounts_non_empty(
        cls, v: list[AccountConfigBody]
    ) -> list[AccountConfigBody]:
        if not v:
            raise ValueError("accounts 至少 1 个")
        return v


# ---------------------------------------------------------------------- #
# helpers
# ---------------------------------------------------------------------- #
def _to_replay_config(body: StartReplayBody) -> ReplayConfig:
    fee = (
        FeeModel(
            commission_rate=body.fee_model.commission_rate,
            stamp_duty_rate=body.fee_model.stamp_duty_rate,
            transfer_fee_rate=body.fee_model.transfer_fee_rate,
            min_commission=body.fee_model.min_commission,
        )
        if body.fee_model is not None
        else None
    )
    return ReplayConfig(
        start_date=body.start_date,
        end_date=body.end_date,
        accounts=tuple(
            AccountConfig(
                name=a.name,
                initial_cash=a.initial_cash,
                strategy_id=a.strategy_id,
                description=a.description,
            )
            for a in body.accounts
        ),
        watchlist=tuple(body.watchlist) if body.watchlist else None,
        push_to_feishu=body.push_to_feishu,
        use_temporary_dir=body.use_temporary_dir,
        skip_weekends=body.skip_weekends,
        fee_model=fee,
        liquidity_pct=body.liquidity_pct,
    )


def _serialize_day(d: Any) -> dict[str, Any]:
    """把 ReplayDayResult 转 JSON 友好 dict（含每账户快照）."""
    return {
        "date": d.date.isoformat(),
        "pipeline_signals": d.pipeline_signals,
        "matched": d.matched,
        "cancelled": d.cancelled,
        "partial": d.partial,
        "error": d.error,
        "account_snapshots": {
            str(aid): {
                "account_id": s.account_id,
                "name": s.name,
                "portfolio_value": s.portfolio_value,
                "cash": s.cash,
                "positions_value": s.positions_value,
            }
            for aid, s in d.account_snapshots.items()
        },
    }


def _serialize_report(report: Any) -> dict[str, Any]:
    """把 ReplayReport 转 JSON 友好 dict（含 days 详情）."""
    from dataclasses import asdict

    return {
        "elapsed_seconds": report.elapsed_seconds,
        "days_count": len(report.days),
        "days": [_serialize_day(d) for d in report.days],
        "metrics": {
            str(aid): asdict(m) for aid, m in report.metrics.items()
        },
        "accounts_final": {
            str(aid): asdict(spec) for aid, spec in report.accounts_final.items()
        },
        "artifacts_path": (
            str(report.artifacts_path) if report.artifacts_path else None
        ),
        "config": {
            "start_date": report.config.start_date.isoformat(),
            "end_date": report.config.end_date.isoformat(),
            "accounts": [asdict(a) for a in report.config.accounts],
            "use_temporary_dir": report.config.use_temporary_dir,
            "push_to_feishu": report.config.push_to_feishu,
            "skip_weekends": report.config.skip_weekends,
            "liquidity_pct": report.config.liquidity_pct,
        },
    }


# ---------------------------------------------------------------------- #
# POST /api/replay/start
# ---------------------------------------------------------------------- #
@router.post(
    "/start", response_model=Envelope, summary="提交一次历史回放（异步）"
)
def start_replay(body: StartReplayBody) -> Envelope:
    config = _to_replay_config(body)
    trading_days = generate_trading_days(
        config.start_date,
        config.end_date,
        skip_weekends=config.skip_weekends,
    )
    if not trading_days:
        raise APIError(
            "区间内无可回放交易日（可能全为周末）",
            code=Code.BAD_REQUEST,
        )

    def target(update):
        def cb(p: ReplayProgress) -> None:
            update(
                "progress",
                {
                    "current_date": p.current_date.isoformat(),
                    "total_days": p.total_days,
                    "days_processed": p.days_processed,
                    "elapsed_seconds": round(p.elapsed_seconds, 2),
                    "last_event": p.last_event,
                },
            )

        # task_id 在 REGISTRY.submit 内部生成，replay 报告落库就用这个
        # 但 target 闭包此时还拿不到 task_id；这里通过 REGISTRY 获取
        # 当前线程对应任务 —— 简化做法：让 ReplaySession 不主动落库，
        # 任务收尾时由 router 单独写一份。
        with ReplaySession(config, progress_callback=cb) as session:
            report = session.run()
        return _serialize_report(report)

    task_id = REGISTRY.submit(kind="replay.run", target=target)
    return success(
        {
            "task_id": task_id,
            "kind": "replay.run",
            "total_days": len(trading_days),
        }
    )


# ---------------------------------------------------------------------- #
# GET /api/replay/{task_id}
# ---------------------------------------------------------------------- #
@router.get(
    "/{task_id}",
    response_model=Envelope,
    summary="任务状态快照",
)
def replay_status(task_id: str) -> Envelope:
    task = REGISTRY.get(task_id)
    if task is None:
        return success({"status": "not_found"})
    return success(task.as_dict())


# ---------------------------------------------------------------------- #
# GET /api/replay/{task_id}/events  (SSE)
# ---------------------------------------------------------------------- #
@router.get(
    "/{task_id}/events",
    summary="SSE 进度流",
)
def replay_events(task_id: str):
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


# ---------------------------------------------------------------------- #
# GET /api/replay/{task_id}/report
# ---------------------------------------------------------------------- #
@router.get(
    "/{task_id}/report",
    response_model=Envelope,
    summary="跑完后取最终报告",
)
def replay_report(task_id: str) -> Envelope:
    task = REGISTRY.get(task_id)
    if task is None:
        raise APIError(f"task {task_id} 不存在", code=Code.NOT_FOUND)
    if task.status != "succeeded":
        return success(
            {
                "status": task.status,
                "error": task.error,
                "ready": False,
            }
        )
    return success({"status": "succeeded", "ready": True, "report": task.result})


# ---------------------------------------------------------------------- #
# GET /api/replay/history
# ---------------------------------------------------------------------- #
@router.get(
    "/history/list",
    response_model=Envelope,
    summary="历史 replay 列表（基于 data/replay_history/*.json）",
)
def replay_history(
    limit: int = Query(20, ge=1, le=200),
) -> Envelope:
    """读 ``data/replay_history/*.json`` 排序，最近 ``limit`` 条."""
    history_dir = DEFAULT_HISTORY_DIR
    if not history_dir.exists():
        return success({"items": [], "total": 0})
    files = sorted(
        history_dir.glob("*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    items: list[dict[str, Any]] = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            data["mtime"] = f.stat().st_mtime
            items.append(data)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("读取 replay 历史 %s 失败: %s", f, exc)
    return success({"items": items, "total": len(items)})


# ---------------------------------------------------------------------- #
# DELETE /api/replay/{task_id}
# ---------------------------------------------------------------------- #
@router.delete(
    "/{task_id}",
    response_model=Envelope,
    summary="删除（中断）一次 replay 任务记录",
)
def replay_delete(task_id: str) -> Envelope:
    task = REGISTRY.get(task_id)
    if task is None:
        return success({"status": "not_found"})
    # 注意：当前 REGISTRY 没有「真中断」机制；只能标记 + 等待自然结束
    # 这里软处理：仅在终态时清掉历史 json
    if task.status in ("succeeded", "failed", "cancelled"):
        path = DEFAULT_HISTORY_DIR / f"{task_id}.json"
        if path.exists():
            try:
                path.unlink()
            except OSError as exc:
                logger.warning("删除 replay 历史 %s 失败: %s", path, exc)
    return success({"task_id": task_id, "status": task.status})


__all__ = ["router"]
