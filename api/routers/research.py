"""``/api/research`` —— 选股 / 研究 API.

提供：

- ``GET /api/research/playbooks``：交易剧本目录（11 套）；
- ``GET /api/research/score/{code}``：单只标的研究分（含因子明细）；
- ``POST /api/research/scan``：批量扫描（默认整 watchlist），返回排序结果。

数据来源：本地 Parquet 缓存（与回测共用），缺失时由 :mod:`backtest.feed` 自动拉取。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from api.routers.market import _read_watchlist
from research import (
    DEFAULT_WEIGHTS,
    ResearchScore,
    list_playbooks,
    scan_codes,
)
from research.scanner import DEFAULT_LOOKBACK_DAYS

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/research",
    tags=["research"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# 序列化辅助
# ---------------------------------------------------------------------- #
def _serialize_score(score: ResearchScore | None) -> dict[str, Any] | None:
    if score is None:
        return None
    b = score.indicators
    return {
        "code": score.code,
        "name": score.name,
        "last_date": score.last_date,
        "last_close": score.last_close,
        "score": score.score,
        "signal": score.signal,
        "sub_scores": dict(score.sub_scores),
        "reasons": list(score.reasons),
        "risks": list(score.risks),
        "indicators": {
            "ma": {
                "label": b.ma.label,
                "ma5": round(b.ma.ma5, 4),
                "ma10": round(b.ma.ma10, 4),
                "ma20": round(b.ma.ma20, 4),
                "ma60": round(b.ma.ma60, 4) if b.ma.ma60 is not None else None,
                "strength": b.ma.strength,
            },
            "bias": {
                "bias_ma5_pct": b.bias.bias_ma5_pct,
                "bias_ma10_pct": b.bias.bias_ma10_pct,
                "bias_ma20_pct": b.bias.bias_ma20_pct,
                "label": b.bias.label,
                "chasing": b.bias.chasing,
            },
            "volume": {
                "last": b.volume.last_volume,
                "avg_5d": b.volume.avg_5d,
                "ratio": b.volume.ratio,
                "label": b.volume.label,
            },
            "macd": {
                "dif": b.macd.dif,
                "dea": b.macd.dea,
                "bar": b.macd.bar,
                "cross": b.macd.cross,
                "above_zero": b.macd.above_zero,
            },
            "rsi": {
                "rsi6": b.rsi.rsi6,
                "rsi14": b.rsi.rsi14,
                "label": b.rsi.label,
            },
            "support_resistance": {
                "support": b.sr.support,
                "resistance": b.sr.resistance,
                "distance_to_support_pct": b.sr.distance_to_support_pct,
                "distance_to_resistance_pct": b.sr.distance_to_resistance_pct,
            },
        },
    }


# ---------------------------------------------------------------------- #
# GET /api/research/playbooks
# ---------------------------------------------------------------------- #
@router.get(
    "/playbooks",
    response_model=Envelope,
    summary="交易剧本目录（11 套人类可读手册）",
)
def get_playbooks() -> Envelope:
    items = [p.to_dict() for p in list_playbooks()]
    return success({"items": items, "total": len(items)})


# ---------------------------------------------------------------------- #
# GET /api/research/weights —— 当前默认权重，便于前端展示参数
# ---------------------------------------------------------------------- #
@router.get(
    "/weights",
    response_model=Envelope,
    summary="当前研究分权重（用于 UI 解释）",
)
def get_weights() -> Envelope:
    return success({"weights": dict(DEFAULT_WEIGHTS)})


# ---------------------------------------------------------------------- #
# GET /api/research/score/{code}
# ---------------------------------------------------------------------- #
@router.get(
    "/score/{code}",
    response_model=Envelope,
    summary="单只标的研究分（含因子明细）",
)
def score_one(
    code: str,
    name: str | None = Query(None),
    lookback_days: int = Query(DEFAULT_LOOKBACK_DAYS, ge=30, le=720),
) -> Envelope:
    rows = scan_codes(
        [(code, name or "")],
        lookback_days=lookback_days,
    )
    if not rows:
        raise APIError("研究失败: 空结果", code=Code.INTERNAL_ERROR)
    row = rows[0]
    if not row.ok:
        raise APIError(row.error or "研究失败", code=Code.BAD_REQUEST)
    return success(_serialize_score(row.score))


# ---------------------------------------------------------------------- #
# POST /api/research/scan
# ---------------------------------------------------------------------- #
class ScanRequestBody(BaseModel):
    """批量扫描入参 —— 留空 codes 时扫整个 watchlist."""

    codes: list[str] = Field(default_factory=list)
    lookback_days: int = Field(DEFAULT_LOOKBACK_DAYS, ge=30, le=720)
    min_score: float | None = Field(None, ge=0, le=100)
    only_signals: list[str] = Field(default_factory=list)


@router.post(
    "/scan",
    response_model=Envelope,
    summary="批量扫描研究分（默认整 watchlist），返回排序后的列表",
)
def scan(body: ScanRequestBody) -> Envelope:
    if body.codes:
        items = [(c, "") for c in body.codes]
    else:
        wl = _read_watchlist()
        items = [(w["code"], w.get("name", "")) for w in wl]

    if not items:
        return success(
            {
                "items": [],
                "total": 0,
                "ok": 0,
                "failed": 0,
                "note": "watchlist 为空且未提供 codes",
            }
        )

    rows = scan_codes(
        items,
        lookback_days=body.lookback_days,
        min_score=body.min_score,
        only_signals=tuple(body.only_signals),
    )
    items_payload = [
        {
            **(_serialize_score(r.score) or {"code": r.code, "name": r.name}),
            "ok": r.ok,
            "error": r.error or None,
        }
        for r in rows
    ]
    ok_n = sum(1 for r in rows if r.ok)
    failed_n = sum(1 for r in rows if not r.ok)
    return success(
        {
            "items": items_payload,
            "total": len(items_payload),
            "ok": ok_n,
            "failed": failed_n,
            "lookback_days": body.lookback_days,
        }
    )


__all__ = ["router"]
