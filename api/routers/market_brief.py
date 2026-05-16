"""``/api/market-brief`` —— Sprint 18 Phase B M2 · 市场速览 API.

5 个 endpoint：

- ``GET  /api/market-brief/today``                  当日 snapshot（缓存命中
                                                    走 JSON；不命中实时 build）
- ``GET  /api/market-brief/recent?days=7``          近 N 日 KPI 趋势（slim 版）
- ``GET  /api/market-brief/{date}``                 历史日 snapshot（只读，不重建）
- ``GET  /api/market-brief/{date}/report``          仅 markdown（``ai_summary_md``）
- ``POST /api/market-brief/regenerate?date=...``    强制重新跑聚合并落盘

注意路由顺序：``/today`` ``/recent`` 必须排在 ``/{date}`` 前面，否则会被
通配 path-param 抢匹配。
"""

from __future__ import annotations

import logging
from datetime import date as _date, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse

from analytics import market_brief as mb
from analytics.market_brief_schema import MarketBriefSnapshot
from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from utils.clock import today as clock_today

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/api/market-brief",
    tags=["market-brief"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# helper
# ---------------------------------------------------------------------- #
_DATE_RE = ("YYYY-MM-DD",)


def _parse_date(s: str) -> _date:
    """解析 ``YYYY-MM-DD`` → :class:`date`，失败抛 BAD_REQUEST."""
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError as exc:
        raise APIError(
            f"date 格式必须是 YYYY-MM-DD，收到: {s!r}",
            code=Code.BAD_REQUEST,
        ) from exc


def _snapshot_payload(snap: MarketBriefSnapshot) -> dict[str, Any]:
    return snap.model_dump(mode="json")


def _enrich_ai_summary(snap: MarketBriefSnapshot) -> MarketBriefSnapshot:
    """Run sentiment + risk_warnings + LLM ai_summary_md in-place on ``snap``.

    Fail-open per stage: any exception is logged and stamped onto
    ``snap.sources_status`` so the UI can surface the partial degradation
    instead of dropping the whole response.
    """
    # 情绪 + 风险规则（纯函数，几乎不可能失败；但仍兜底以防 schema 漂移）
    try:
        from analytics.sentiment import compute_risk_warnings, compute_sentiment

        snap.sentiment = compute_sentiment(snap)
        snap.risk_warnings = compute_risk_warnings(snap)
        snap.sources_status["sentiment"] = "ok"
    except Exception as exc:  # noqa: BLE001
        logger.warning("compute_sentiment / risk_warnings 失败: %s", exc)
        snap.sources_status["sentiment"] = f"error: {exc}"

    # LLM ai_summary_md（成本 + 网络敏感；任何异常都不能拖垮 /today）
    try:
        from analytics.market_brief_llm import generate_ai_summary

        snap.ai_summary_md = generate_ai_summary(snap)
        snap.sources_status["ai_summary"] = "ok" if snap.ai_summary_md.strip() else "empty"
    except Exception as exc:  # noqa: BLE001
        logger.warning("generate_ai_summary 失败: %s", exc)
        snap.sources_status["ai_summary"] = f"error: {exc}"
    return snap


# ---------------------------------------------------------------------- #
# GET /today
# ---------------------------------------------------------------------- #
@router.get(
    "/today",
    response_model=Envelope,
    summary="当日市场速览（缓存命中走 JSON，不命中实时 build）",
)
def get_today(
    include_ai: bool = Query(
        default=False,
        description="是否同步生成 AI 综合判断（耗 token；默认 false）",
    ),
) -> Envelope:
    today = clock_today()
    snap = mb.load_snapshot(today)
    if snap is None:
        logger.info("today snapshot 不存在，实时 build %s", today)
        snap = mb.build_market_snapshot(today)
        try:
            mb.save_snapshot(snap)
        except Exception as exc:  # noqa: BLE001
            logger.warning("save_snapshot 失败（不影响响应）: %s", exc)
    if include_ai and not (snap.ai_summary_md or "").strip():
        snap = _enrich_ai_summary(snap)
        try:
            mb.save_snapshot(snap)
        except Exception as exc:  # noqa: BLE001
            logger.warning("save_snapshot (ai) 失败: %s", exc)
    return success(_snapshot_payload(snap))


# ---------------------------------------------------------------------- #
# GET /recent
# ---------------------------------------------------------------------- #
@router.get(
    "/recent",
    response_model=Envelope,
    summary="近 N 日 KPI 趋势（slim 版，去 raw 数据）",
)
def get_recent(
    days: int = Query(default=7, ge=1, le=60, description="返回最近多少日"),
) -> Envelope:
    snaps = mb.list_recent_snapshots(days=days)
    items = [_snapshot_payload(s.slim()) for s in snaps]
    return success({"days": days, "count": len(items), "items": items})


# ---------------------------------------------------------------------- #
# POST /regenerate
# ---------------------------------------------------------------------- #
@router.post(
    "/regenerate",
    response_model=Envelope,
    summary="强制重跑聚合并落盘",
)
def regenerate(
    date: str | None = Query(default=None, description="目标日期 YYYY-MM-DD；默认今日"),
    enrich_top_n: int = Query(
        default=20, ge=0, le=100,
        description="对净买额 Top N 调单股营业部明细 enrich 以识别知名席位"
        "（深股通/机构专用/章盟主 等）。0 = 跳过（快但『知名席位』栏会空）；"
        "20 ≈ 5-20s，默认开启保证席位列非空。",
    ),
    include_ai: bool = Query(
        default=False,
        description="是否同步生成 AI 综合判断（耗 token；默认 false）",
    ),
) -> Envelope:
    target = _parse_date(date) if date else clock_today()
    logger.info(
        "regenerate market_brief date=%s enrich_top_n=%d include_ai=%s",
        target, enrich_top_n, include_ai,
    )
    try:
        snap = mb.build_market_snapshot(
            target, enrich_top_n=enrich_top_n, force_refresh=True,
        )
        if include_ai:
            snap = _enrich_ai_summary(snap)
        mb.save_snapshot(snap)
    except Exception as exc:  # noqa: BLE001
        raise APIError(
            f"重新生成 snapshot 失败: {exc}",
            code=Code.INTERNAL_ERROR,
        ) from exc
    return success(_snapshot_payload(snap))


# ---------------------------------------------------------------------- #
# POST /{date}/ai-summary  独立 LLM 段（不重跑数据聚合）
# ---------------------------------------------------------------------- #
@router.post(
    "/today/ai-summary",
    response_model=Envelope,
    summary="为今日已聚合的 snapshot 单独生成 AI 综合判断（不重跑数据）",
)
def regenerate_today_ai_summary() -> Envelope:
    target = clock_today()
    return _regenerate_ai_for(target)


@router.post(
    "/{date}/ai-summary",
    response_model=Envelope,
    summary="为指定日 snapshot 单独生成 AI 综合判断（不重跑数据）",
)
def regenerate_ai_summary(date: str) -> Envelope:
    target = _parse_date(date)
    return _regenerate_ai_for(target)


def _regenerate_ai_for(target: _date) -> Envelope:
    snap = mb.load_snapshot(target)
    if snap is None:
        raise APIError(
            f"market_brief {target.isoformat()} 不存在；请先 regenerate 数据段",
            code=Code.NOT_FOUND,
        )
    snap = _enrich_ai_summary(snap)
    try:
        mb.save_snapshot(snap)
    except Exception as exc:  # noqa: BLE001
        logger.warning("save_snapshot (ai-only) 失败: %s", exc)
    return success(_snapshot_payload(snap))


# ---------------------------------------------------------------------- #
# GET /today/report  （特殊化 today，避免 _parse_date('today') 拒绝）
#
# 必须排在 ``/{date}/report`` 之前注册：FastAPI 按声明顺序匹配，先注册的
# specific 路由会比 path-param 通配优先命中。
# ---------------------------------------------------------------------- #
@router.get(
    "/today/report",
    response_class=PlainTextResponse,
    summary="今日 ai_summary_md（content-type: text/markdown）",
)
def get_today_report_markdown() -> PlainTextResponse:
    target = clock_today()
    snap = mb.load_snapshot(target)
    if snap is None:
        raise APIError(
            f"market_brief {target.isoformat()} 不存在",
            code=Code.NOT_FOUND,
        )
    return PlainTextResponse(
        content=snap.ai_summary_md or "",
        media_type="text/markdown; charset=utf-8",
    )


# ---------------------------------------------------------------------- #
# GET /{date}/report  （markdown 段）
# ---------------------------------------------------------------------- #
@router.get(
    "/{date}/report",
    response_class=PlainTextResponse,
    summary="仅返回 ai_summary_md（content-type: text/markdown）",
)
def get_report_markdown(date: str) -> PlainTextResponse:
    target = _parse_date(date)
    snap = mb.load_snapshot(target)
    if snap is None:
        raise APIError(
            f"market_brief {target.isoformat()} 不存在",
            code=Code.NOT_FOUND,
        )
    return PlainTextResponse(
        content=snap.ai_summary_md or "",
        media_type="text/markdown; charset=utf-8",
    )


# ---------------------------------------------------------------------- #
# GET /{date}
# ---------------------------------------------------------------------- #
@router.get(
    "/{date}",
    response_model=Envelope,
    summary="读取历史日 snapshot（不重建）",
)
def get_by_date(date: str) -> Envelope:
    target = _parse_date(date)
    snap = mb.load_snapshot(target)
    if snap is None:
        raise APIError(
            f"market_brief {target.isoformat()} 不存在",
            code=Code.NOT_FOUND,
        )
    return success(_snapshot_payload(snap))


__all__ = ["router"]
