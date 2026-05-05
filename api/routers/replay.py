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
import os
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
    next_trading_day,
)
from signals import feishu as feishu_mod
from utils.clock import VirtualClock, get_clock, set_clock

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

    @field_validator("watchlist")
    @classmethod
    def _watchlist_codes_valid(
        cls, v: list[str] | None
    ) -> list[str] | None:
        """允许 None（不填默认全 watchlist），但**给了就必须每个 code 6 位数字**.

        防止前端把空字符串 / 非数字塞进来还能成功提交.
        """
        if v is None:
            return None
        if len(v) == 0:
            raise ValueError("watchlist 不能是空数组（None=全 watchlist；指定时至少 1 只）")
        for c in v:
            cs = str(c).strip()
            if not cs.isdigit() or len(cs) != 6:
                raise ValueError(f"watchlist 含非法 code: {c!r}（必须 6 位数字）")
        return [str(c).strip() for c in v]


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

    # 预生成 task_id 让 ReplaySession 在 run() 末尾自动落 history JSON
    import uuid

    pre_task_id = uuid.uuid4().hex[:12]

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

        with ReplaySession(
            config,
            progress_callback=cb,
            task_id=pre_task_id,
        ) as session:
            report = session.run()
        return _serialize_report(report)

    task_id = REGISTRY.submit(
        kind="replay.run", target=target, task_id=pre_task_id
    )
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
    summary="删除一次 replay 任务记录（含历史 JSON）",
)
def replay_delete(task_id: str) -> Envelope:
    """删除指定 task 的历史 JSON.

    历史的真实存储在 ``data/replay_history/<task_id>.json``，跟 REGISTRY
    内存状态独立 —— 即便 uvicorn 重启 REGISTRY 已空，本端点仍能清理历史文件。

    若任务还在 ``running`` 状态则拒绝（运行中删除会留下脏状态）。
    """

    # 安全校验：task_id 只允许字母数字（避免路径穿越 ../../）
    if not task_id.isalnum():
        raise APIError("非法 task_id", code=Code.BAD_REQUEST)

    task = REGISTRY.get(task_id)
    if task is not None and task.status == "running":
        raise APIError(
            "任务仍在运行中，请等待跑完或手动中断后再删除",
            code=Code.CONFLICT,
        )

    deleted = False
    path = DEFAULT_HISTORY_DIR / f"{task_id}.json"
    if path.exists():
        try:
            path.unlink()
            deleted = True
        except OSError as exc:
            logger.warning("删除 replay 历史 %s 失败: %s", path, exc)
            raise APIError(
                f"删除失败: {exc!s}", code=Code.INTERNAL_ERROR
            ) from exc

    return success(
        {
            "task_id": task_id,
            "deleted": deleted,
            "registry_status": task.status if task else "not_in_memory",
        }
    )


# ---------------------------------------------------------------------- #
# POST /api/replay/live-day —— "假装今天是 X 日"，对真实账户跑一次 EOD pipeline
# ---------------------------------------------------------------------- #
class LiveDayBody(BaseModel):
    """``POST /api/replay/live-day`` —— 把虚拟时钟指向 ``target_date``
    并对**真实**账户库 / pending 队列跑一次完整 EOD pipeline + match.

    主要用于休市日（周末 / 节假日）联调 "信号触发 → broker 撮合 → 飞书推送" 全链路.
    会自动把飞书强制切到沙盒模式（``QT_FEISHU_SANDBOX=1``），不打扰真实订阅者；
    跑完后还原原 clock + sandbox 开关.

    **风险提示**：``use_real_accounts=true`` 时会落真实交易到 ``data/accounts.db``，
    与生产 EOD 同等效果. 仅在确认目的为"系统联调"时打开.
    """

    target_date: date_cls
    use_real_accounts: bool = Field(
        default=False,
        description="True = 跑真实账户（会落库）；False = 临时克隆（沙盒，仅看流程）",
    )
    account_ids: list[int] | None = None
    watchlist: list[str] | None = None
    force_sandbox_feishu: bool = True


def _live_day_payload(
    target_date: date_cls,
    eod_result: Any,
    match_result: Any | None,
    sandbox_before: list[dict[str, Any]],
) -> dict[str, Any]:
    captured = feishu_mod.sandbox_messages(limit=50)
    # 只取本次新增的（按 ts 严格大于 最后一条 sandbox_before）
    last_ts = sandbox_before[0]["ts"] if sandbox_before else ""
    new_messages = [m for m in captured if m["ts"] > last_ts]
    return {
        "target_date": target_date.isoformat(),
        "eod": {
            "signals_total": getattr(eod_result, "signals_total", 0),
            "signals_passed": getattr(eod_result, "signals_passed", 0),
            "signals_blocked": getattr(eod_result, "signals_blocked", 0),
            "pending_enqueued": getattr(eod_result, "pending_enqueued", 0),
            "elapsed_seconds": getattr(eod_result, "elapsed_seconds", 0),
            "accounts_processed": list(getattr(eod_result, "accounts_processed", [])),
        },
        "match": (
            {
                "filled": int(getattr(match_result, "filled", 0)),
                "partial": int(getattr(match_result, "partial", 0)),
                "cancelled_breakdown": dict(
                    getattr(match_result, "cancelled_breakdown", {}) or {}
                ),
            }
            if match_result is not None
            else None
        ),
        "feishu_sandbox": {
            "captured_count": len(new_messages),
            "messages": new_messages,
        },
    }


@router.post(
    "/live-day",
    response_model=Envelope,
    summary="假装今天是 target_date，对真实账户跑一次完整 EOD（休市日联调用）",
)
def replay_live_day(body: LiveDayBody) -> Envelope:
    if body.use_real_accounts is False and body.account_ids:
        raise APIError(
            "use_real_accounts=False 时不能指定 account_ids（会与临时账户冲突）",
            code=Code.BAD_REQUEST,
        )

    # 1. 切换虚拟时钟
    previous_clock = get_clock()
    virtual_clock = VirtualClock(body.target_date, intra_day_hour=15)
    set_clock(virtual_clock)
    sandbox_orig = os.environ.get(feishu_mod.ENV_FEISHU_SANDBOX)
    if body.force_sandbox_feishu:
        os.environ[feishu_mod.ENV_FEISHU_SANDBOX] = "1"
    sandbox_before = feishu_mod.sandbox_messages(limit=1)
    eod_result = None
    match_result = None
    try:
        # 2. 跑 EOD pipeline
        from scripts import eod_match, eod_pipeline

        if body.use_real_accounts:
            eod_result = eod_pipeline.main(
                target_date=body.target_date,
                account_ids=body.account_ids,
                push=True,  # 沙盒模式下 push=True 也只走 ring buffer，安全
                watchlist_override=body.watchlist,
            )
            # 3. 跑撮合（T+1 09:35）
            virtual_clock.set_to(next_trading_day(body.target_date))
            virtual_clock.set_intra_day(9, 35)
            try:
                match_result = eod_match.main(target_date=virtual_clock.cursor, push=True)
            except Exception as exc:  # noqa: BLE001
                logger.warning("live-day match 抛错（仍返回 EOD 结果）: %s", exc)
        else:
            # 临时账户模式：复用现有 ReplayConfig 跑单日
            from broker.accounts import temporary_manager
            import tempfile
            from pathlib import Path

            tmp = Path(tempfile.mkdtemp(prefix="live_day_"))
            mgr = temporary_manager(tmp)
            from data import pending_orders as pending_mod

            pstore = pending_mod.PendingOrderStore(db_path=tmp / "pending.db")
            # 用一个默认账户跑
            spec = mgr.create(
                name="LIVE-DAY-PROBE",
                initial_cash=100_000,
                strategy_id="sma_cross",
            )
            eod_result = eod_pipeline.main(
                target_date=body.target_date,
                account_ids=[spec.id],
                push=True,
                watchlist_override=body.watchlist,
                manager=mgr,
                pending_store=pstore,
            )
            virtual_clock.set_to(next_trading_day(body.target_date))
            virtual_clock.set_intra_day(9, 35)
            try:
                match_result = eod_match.main(
                    target_date=virtual_clock.cursor,
                    push=True,
                    manager=mgr,
                    pending_store=pstore,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("live-day match 抛错（仍返回 EOD 结果）: %s", exc)
    finally:
        # 4. 还原时钟 + sandbox 开关
        set_clock(previous_clock)
        if not body.force_sandbox_feishu:
            pass
        elif sandbox_orig is None:
            os.environ.pop(feishu_mod.ENV_FEISHU_SANDBOX, None)
        else:
            os.environ[feishu_mod.ENV_FEISHU_SANDBOX] = sandbox_orig

    return success(_live_day_payload(body.target_date, eod_result, match_result, sandbox_before))


# ====================================================================== #
# 盘中分钟级回放 (Sprint 17 时间机器)
# ====================================================================== #
class IntradaySubscriptionBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=16)
    strategy_id: str = Field(..., min_length=1, max_length=64)


class IntradayReplayBody(BaseModel):
    target_date: date_cls
    granularity: str = Field("5min", description="5min / 15min / 30min / 60min")
    speed: str = Field("instant", description="instant / 60x / 10x / realtime")
    subscriptions: list[IntradaySubscriptionBody] = Field(..., min_length=1)
    push: bool = True

    @field_validator("granularity")
    @classmethod
    def _validate_gran(cls, v: str) -> str:
        if v not in ("5min", "15min", "30min", "60min", "1min"):
            raise ValueError(f"非法 granularity: {v!r}")
        return v

    @field_validator("speed")
    @classmethod
    def _validate_speed(cls, v: str) -> str:
        if v not in ("instant", "60x", "10x", "realtime"):
            raise ValueError(f"非法 speed: {v!r} (合法: instant/60x/10x/realtime)")
        return v


@router.post(
    "/intraday",
    response_model=Envelope,
    summary="盘中分钟级回放 (时间机器)",
)
def start_intraday_replay(body: IntradayReplayBody) -> Envelope:
    """异步触发分钟级回放。返回 ``task_id``，用 SSE
    ``GET /api/replay/intraday/{task_id}/events`` 监听进度。
    """
    from data.granularity import Granularity
    from replay.intraday_runner import (
        IntradayReplayConfig,
        IntradayReplaySession,
        SubscriptionPair,
        acquire_global_slot,
        release_global_slot,
    )

    if not acquire_global_slot():
        raise APIError(
            "已有盘中回放任务在运行，请等待完成后再触发",
            code=Code.CONFLICT,
        )

    try:
        cfg = IntradayReplayConfig(
            target_date=body.target_date,
            granularity=Granularity.from_str(body.granularity),
            speed=body.speed,  # type: ignore[arg-type]
            subscriptions=tuple(
                SubscriptionPair(code=s.code, strategy_id=s.strategy_id)
                for s in body.subscriptions
            ),
            push=body.push,
        )
    except ValueError as exc:
        release_global_slot()
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc

    def runner(update):
        try:
            with IntradayReplaySession(
                cfg,
                progress_cb=lambda t, d: update(t, d),
            ) as sess:
                report = sess.run()
            return report.to_dict()
        finally:
            release_global_slot()

    task_id = REGISTRY.submit("intraday-replay", runner)
    return success(
        {"task_id": task_id, "status": "running", "kind": "intraday-replay"}
    )


@router.get(
    "/intraday/{task_id}/events",
    summary="盘中回放 SSE 进度流",
)
def intraday_replay_events(task_id: str):
    def stream():
        for ev in REGISTRY.subscribe(task_id):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/intraday/{task_id}/report",
    response_model=Envelope,
    summary="盘中回放最终报告",
)
def intraday_replay_report(task_id: str) -> Envelope:
    task = REGISTRY.get(task_id)
    if task is None:
        raise APIError("task_id 不存在", code=Code.NOT_FOUND)
    if task.status not in ("succeeded", "failed"):
        return success({"status": task.status})
    return success(
        {
            "status": task.status,
            "report": task.result,
            "error": task.error,
        }
    )


# ====================================================================== #
# 日级信号演练 (Sprint 17 Phase 2) — EOD × N 日
# ====================================================================== #
class DailySignalBody(BaseModel):
    target_code: str = Field(..., min_length=6, max_length=6)
    strategy_ids: list[str] = Field(..., min_length=1)
    start_date: date_cls
    end_date: date_cls
    push: bool = True
    skip_weekends: bool = True


@router.post(
    "/daily-signal",
    response_model=Envelope,
    summary="日级信号演练 (EOD × N 日)",
)
def start_daily_signal_replay(body: DailySignalBody) -> Envelope:
    from replay.daily_signal_runner import (
        DailySignalReplayConfig,
        DailySignalReplaySession,
        acquire_global_slot,
        release_global_slot,
    )

    if not acquire_global_slot():
        raise APIError(
            "已有日级信号演练在跑，请等待完成", code=Code.CONFLICT
        )

    cfg = DailySignalReplayConfig(
        target_code=body.target_code,
        strategy_ids=tuple(body.strategy_ids),
        start_date=body.start_date,
        end_date=body.end_date,
        push=body.push,
        skip_weekends=body.skip_weekends,
    )

    def runner(update):
        try:
            with DailySignalReplaySession(
                cfg, progress_cb=lambda t, d: update(t, d),
            ) as sess:
                report = sess.run()
            return report.to_dict()
        finally:
            release_global_slot()

    task_id = REGISTRY.submit("daily-signal-replay", runner)
    return success(
        {"task_id": task_id, "status": "running", "kind": "daily-signal-replay"}
    )


@router.get(
    "/daily-signal/{task_id}/events",
    summary="日级信号演练 SSE 进度流",
)
def daily_signal_replay_events(task_id: str):
    def stream():
        for ev in REGISTRY.subscribe(task_id):
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/daily-signal/{task_id}/report",
    response_model=Envelope,
    summary="日级信号演练最终报告",
)
def daily_signal_replay_report(task_id: str) -> Envelope:
    task = REGISTRY.get(task_id)
    if task is None:
        raise APIError("task_id 不存在", code=Code.NOT_FOUND)
    if task.status not in ("succeeded", "failed"):
        return success({"status": task.status})
    return success({
        "status": task.status, "report": task.result, "error": task.error,
    })


__all__ = ["router"]
