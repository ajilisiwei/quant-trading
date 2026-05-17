"""``/api/llm/chat`` —— 自然语言问股 + 会话管理.

端点：

- ``POST /api/llm/chat/ask``         单次问答（同步，可能多轮工具调用）
- ``GET  /api/llm/chat/sessions``    会话列表
- ``GET  /api/llm/chat/sessions/{id}`` 单会话 + 消息历史
- ``POST /api/llm/chat/sessions/{id}/archive``
- ``DELETE /api/llm/chat/sessions/{id}``
- ``GET  /api/llm/usage/today``      今日 token / 成本 / 预算
- ``GET  /api/llm/tools``            工具白名单（管理员调试 / 前端用于显示）
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from llm.cost import BudgetExceeded, usage_today
from llm.provider.base import ProviderError
from llm.qa import QAContext, ask
from llm.qa.analyze import analyze_stock
from llm.qa.sector_analyze import analyze_sector_landscape
from llm.qa.sector_briefing import analyze_sector_briefing
from llm.session import get_session_store
from llm.tools.registry import ALL_TOOLS

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/llm",
    tags=["llm"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# /chat/ask
# ---------------------------------------------------------------------- #
class AskBody(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    session_id: int | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    title: str | None = Field(default=None, max_length=64)


@router.post("/chat/ask", response_model=Envelope, summary="自然语言问股（同步多轮）")
def chat_ask(body: AskBody) -> Envelope:
    ctx = QAContext(
        current_code=str(body.context.get("current_code"))
        if body.context.get("current_code")
        else None,
        current_account_id=int(body.context["current_account_id"])
        if body.context.get("current_account_id") is not None
        else None,
        current_date=str(body.context.get("current_date"))
        if body.context.get("current_date")
        else None,
        user_persona=str(body.context.get("user_persona") or "散户"),
    )
    try:
        resp = ask(
            question=body.question,
            session_id=body.session_id,
            context=ctx,
            title=body.title,
        )
    except BudgetExceeded as exc:
        raise APIError(
            f"今日 LLM 预算已耗尽 ({exc.used:.3f} / {exc.limit:.3f} 元)",
            code=Code.UNPROCESSABLE,
        ) from exc
    except ProviderError as exc:
        raise APIError(f"LLM provider 错误: {exc}", code=Code.TASK_FAILED) from exc
    except ValueError as exc:
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc
    return success(resp.to_dict())


# ---------------------------------------------------------------------- #
# /chat/analyze · 个股结构化 AI 分析（Tier 1）
# ---------------------------------------------------------------------- #
@router.post(
    "/chat/analyze",
    response_model=Envelope,
    summary="个股结构化 AI 分析（情绪/操作/狙击点位/风险）",
)
def analyze(
    code: str = Query(
        ...,
        min_length=6,
        max_length=6,
        pattern=r"^\d{6}$",
        description="6 位 A 股代码",
    ),
) -> Envelope:
    """同步生成结构化分析报告。后端 prefetch K 线 + 多因子评分 + 7 日新闻
    后调一次 LLM，强制 JSON 输出。失败自动重试 1 次。
    """
    try:
        analysis = analyze_stock(code)
    except BudgetExceeded as exc:
        raise APIError(
            f"今日 LLM 预算已耗尽 ({exc.used:.3f} / {exc.limit:.3f} 元)",
            code=Code.UNPROCESSABLE,
        ) from exc
    except ProviderError as exc:
        raise APIError(f"LLM provider 错误: {exc}", code=Code.TASK_FAILED) from exc
    except ValueError as exc:
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc

    payload = analysis.model_dump()
    # 落历史库（失败不阻断响应：仅写日志）。后续可通过
    # GET /chat/analyze/history 列表回看。
    try:
        store = get_session_store()
        record_id = store.save_analysis(payload)
        payload["id"] = record_id
    except Exception as exc:  # noqa: BLE001
        logger.warning("save_analysis(%s) 失败: %s", code, exc)
    return success(payload)


# ---------------------------------------------------------------------- #
# /chat/analyze/history —— 历史记录列表 / 详情 / 删除
# ---------------------------------------------------------------------- #
@router.get(
    "/chat/analyze/history",
    response_model=Envelope,
    summary="个股分析历史（分页）",
)
def list_analysis_history(
    code: str | None = Query(None, min_length=6, max_length=6),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Envelope:
    """按 ``created_at DESC`` 列表；可按 ``code`` 过滤."""
    if code is not None and not (code.isdigit() and len(code) == 6):
        raise APIError("code 需为 6 位数字", code=Code.INVALID_INPUT)
    store = get_session_store()
    items, total = store.list_analysis_history(code=code, limit=limit, offset=offset)
    return success({"items": items, "total": total, "limit": limit, "offset": offset})


@router.get(
    "/chat/analyze/history/{analysis_id}",
    response_model=Envelope,
    summary="个股分析历史详情（完整 StockAnalysis payload）",
)
def get_analysis_history(analysis_id: int) -> Envelope:
    store = get_session_store()
    data = store.get_analysis(analysis_id)
    if data is None:
        raise APIError(f"未找到分析记录 id={analysis_id}", code=Code.NOT_FOUND)
    return success(data)


@router.delete(
    "/chat/analyze/history/{analysis_id}",
    response_model=Envelope,
    summary="删除个股分析历史",
)
def delete_analysis_history(analysis_id: int) -> Envelope:
    store = get_session_store()
    if not store.delete_analysis(analysis_id):
        raise APIError(f"未找到分析记录 id={analysis_id}", code=Code.NOT_FOUND)
    return success({"id": analysis_id, "deleted": True})


class BatchDeleteBody(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=500)


@router.post(
    "/chat/analyze/history/batch-delete",
    response_model=Envelope,
    summary="批量删除个股分析历史",
)
def batch_delete_analysis_history(body: BatchDeleteBody) -> Envelope:
    ids = sorted({i for i in body.ids if i > 0})
    if not ids:
        raise APIError("ids 必须非空且为正整数", code=Code.INVALID_INPUT)
    deleted = get_session_store().batch_delete_analysis(ids)
    return success({"requested": len(ids), "deleted": deleted})


# ---------------------------------------------------------------------- #
# /chat/analyze/sectors · 板块主线 AI 分析（Tier 2）
# ---------------------------------------------------------------------- #
@router.post(
    "/chat/analyze/sectors",
    response_model=Envelope,
    summary="板块资金主线 AI 分析",
)
def analyze_sectors() -> Envelope:
    """同步生成板块主线报告 + 落历史库."""
    try:
        analysis = analyze_sector_landscape()
    except BudgetExceeded as exc:
        raise APIError(
            f"今日 LLM 预算已耗尽 ({exc.used:.3f} / {exc.limit:.3f} 元)",
            code=Code.UNPROCESSABLE,
        ) from exc
    except ProviderError as exc:
        raise APIError(f"LLM provider 错误: {exc}", code=Code.TASK_FAILED) from exc
    except ValueError as exc:
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc

    payload = analysis.model_dump()
    try:
        store = get_session_store()
        rid = store.save_sector_analysis(payload)
        payload["id"] = rid
    except Exception as exc:  # noqa: BLE001
        logger.warning("save_sector_analysis 失败: %s", exc)
    return success(payload)


@router.get(
    "/chat/analyze/sectors/history",
    response_model=Envelope,
    summary="板块主线分析历史（分页）",
)
def list_sector_analysis_history(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Envelope:
    store = get_session_store()
    items, total = store.list_sector_analysis(limit=limit, offset=offset)
    return success({"items": items, "total": total, "limit": limit, "offset": offset})


@router.get(
    "/chat/analyze/sectors/history/{analysis_id}",
    response_model=Envelope,
    summary="板块主线分析历史详情",
)
def get_sector_analysis_history(analysis_id: int) -> Envelope:
    data = get_session_store().get_sector_analysis(analysis_id)
    if data is None:
        raise APIError(f"未找到记录 id={analysis_id}", code=Code.NOT_FOUND)
    return success(data)


@router.delete(
    "/chat/analyze/sectors/history/{analysis_id}",
    response_model=Envelope,
    summary="删除板块主线分析历史",
)
def delete_sector_analysis_history(analysis_id: int) -> Envelope:
    if not get_session_store().delete_sector_analysis(analysis_id):
        raise APIError(f"未找到记录 id={analysis_id}", code=Code.NOT_FOUND)
    return success({"id": analysis_id, "deleted": True})


@router.post(
    "/chat/analyze/sectors/history/batch-delete",
    response_model=Envelope,
    summary="批量删除板块主线分析历史",
)
def batch_delete_sector_analysis_history(body: BatchDeleteBody) -> Envelope:
    ids = sorted({i for i in body.ids if i > 0})
    if not ids:
        raise APIError("ids 必须非空且为正整数", code=Code.INVALID_INPUT)
    deleted = get_session_store().batch_delete_sector_analysis(ids)
    return success({"requested": len(ids), "deleted": deleted})


# ---------------------------------------------------------------------- #
# /briefings/sector · 板块每日简报（cron-driven，含 emerging/明日关注，飞书推送）
# ---------------------------------------------------------------------- #
@router.post(
    "/briefings/sector",
    response_model=Envelope,
    summary="生成板块每日简报（含趋势对比 + 明日关注），可选推送飞书",
)
def create_sector_briefing(
    slot: str = Query("manual", description="manual / morning / evening"),
    push: bool = Query(True, description="生成后是否推送飞书"),
) -> Envelope:
    """同步生成 SectorBriefing + 落库 + 可选飞书推送."""
    if slot not in {"manual", "morning", "evening"}:
        raise APIError("非法 slot", code=Code.INVALID_INPUT)

    try:
        briefing = analyze_sector_briefing(slot=slot)
    except BudgetExceeded as exc:
        raise APIError(
            f"今日 LLM 预算已耗尽 ({exc.used:.3f} / {exc.limit:.3f} 元)",
            code=Code.UNPROCESSABLE,
        ) from exc
    except ProviderError as exc:
        raise APIError(f"LLM provider 错误: {exc}", code=Code.TASK_FAILED) from exc
    except ValueError as exc:
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc

    payload = briefing.model_dump()
    briefing_date = (payload.get("as_of") or "")[:10] or _today()
    payload["briefing_date"] = briefing_date
    payload["slot"] = slot

    store = get_session_store()
    try:
        rid = store.save_sector_briefing(
            payload, briefing_date=briefing_date, slot=slot,
        )
        payload["id"] = rid
    except Exception as exc:  # noqa: BLE001
        logger.warning("save_sector_briefing 失败: %s", exc)
        rid = None

    pushed = False
    if push and rid:
        try:
            from signals.feishu_sector_briefing import push_sector_briefing

            pushed = push_sector_briefing(payload, briefing_id=rid)
            if pushed:
                store.mark_briefing_pushed(rid)
                payload["pushed_at"] = payload.get("as_of")
        except Exception as exc:  # noqa: BLE001
            logger.exception("push_sector_briefing 失败: %s", exc)
            pushed = False

    payload["pushed"] = pushed
    return success(payload)


@router.get(
    "/briefings/sector/latest",
    response_model=Envelope,
    summary="最新一条板块简报（首屏快速渲染用）",
)
def get_latest_sector_briefing() -> Envelope:
    data = get_session_store().get_latest_sector_briefing()
    if data is None:
        return success(None)
    return success(data)


@router.get(
    "/briefings/sector/history",
    response_model=Envelope,
    summary="板块简报历史（分页）",
)
def list_sector_briefing_history(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Envelope:
    items, total = get_session_store().list_sector_briefings(
        limit=limit, offset=offset
    )
    return success({"items": items, "total": total, "limit": limit, "offset": offset})


@router.get(
    "/briefings/sector/{briefing_id}",
    response_model=Envelope,
    summary="板块简报详情",
)
def get_sector_briefing(briefing_id: int) -> Envelope:
    data = get_session_store().get_sector_briefing(briefing_id)
    if data is None:
        raise APIError(f"未找到简报 id={briefing_id}", code=Code.NOT_FOUND)
    return success(data)


@router.delete(
    "/briefings/sector/{briefing_id}",
    response_model=Envelope,
    summary="删除板块简报",
)
def delete_sector_briefing(briefing_id: int) -> Envelope:
    if not get_session_store().delete_sector_briefing(briefing_id):
        raise APIError(f"未找到简报 id={briefing_id}", code=Code.NOT_FOUND)
    return success({"id": briefing_id, "deleted": True})


def _today() -> str:
    from datetime import datetime as _dt
    return _dt.now().strftime("%Y-%m-%d")


# ---------------------------------------------------------------------- #
# /chat/sessions
# ---------------------------------------------------------------------- #
@router.get("/chat/sessions", response_model=Envelope, summary="会话列表")
def list_sessions(
    kind: str | None = Query(None),
    archived: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> Envelope:
    items, total = get_session_store().list_sessions(
        kind=kind,
        archived=archived,
        limit=limit,
        offset=offset,
    )
    return success(
        {
            "items": [s.to_dict() for s in items],
            "total": total,
            "limit": limit,
            "offset": offset,
        }
    )


@router.get("/chat/sessions/{session_id}", response_model=Envelope, summary="会话详情 + 消息")
def get_session_detail(session_id: int) -> Envelope:
    store = get_session_store()
    sess = store.get_session(session_id)
    if sess is None:
        raise APIError(f"session {session_id} 不存在", code=Code.NOT_FOUND)
    msgs = store.list_messages(session_id)
    return success(
        {
            "session": sess.to_dict(),
            "messages": [m.to_dict() for m in msgs],
        }
    )


@router.post(
    "/chat/sessions/{session_id}/archive",
    response_model=Envelope,
    summary="归档会话（前端列表默认隐藏）",
)
def archive_session(session_id: int) -> Envelope:
    store = get_session_store()
    if store.get_session(session_id) is None:
        raise APIError("session 不存在", code=Code.NOT_FOUND)
    store.archive(session_id)
    return success({"id": session_id, "archived": True})


@router.delete("/chat/sessions/{session_id}", response_model=Envelope, summary="删除会话")
def delete_session(session_id: int) -> Envelope:
    store = get_session_store()
    if store.get_session(session_id) is None:
        raise APIError("session 不存在", code=Code.NOT_FOUND)
    store.delete(session_id)
    return success({"id": session_id, "deleted": True})


class RenameBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=64)


@router.post("/chat/sessions/{session_id}/rename", response_model=Envelope, summary="重命名会话")
def rename_session(session_id: int, body: RenameBody) -> Envelope:
    store = get_session_store()
    if store.get_session(session_id) is None:
        raise APIError("session 不存在", code=Code.NOT_FOUND)
    store.rename(session_id, body.title)
    return success({"id": session_id, "title": body.title})


# ---------------------------------------------------------------------- #
# /usage/today, /tools
# ---------------------------------------------------------------------- #
@router.get("/usage/today", response_model=Envelope, summary="今日 token / 成本 / 预算")
def get_usage_today() -> Envelope:
    return success(usage_today())


@router.get("/tools", response_model=Envelope, summary="可用工具白名单")
def list_tools() -> Envelope:
    items = [
        {
            "id": t.definition.id,
            "description": t.definition.description,
            "schema": t.definition.schema,
        }
        for t in ALL_TOOLS.values()
    ]
    return success({"items": items, "total": len(items)})
