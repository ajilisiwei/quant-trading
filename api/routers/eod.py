"""``/api/eod`` —— EOD 流水手动触发 + 历史日志查询.

提供三个端点：

- ``POST /api/eod/run``  阻塞式手动触发 EOD，立即返回 :class:`scripts.eod_pipeline.EODResult`。
- ``GET  /api/eod/last`` 读取 ``data/eod_logs/`` 最新一份日志。
- ``GET  /api/eod/logs`` 列出近 N 条 EOD 日志。

鉴权与 envelope 风格与 ``api/routers/risk.py`` 保持一致（Bearer token）。
"""

from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from scripts import eod_match, eod_pipeline

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/api/eod",
    tags=["eod"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# POST /api/eod/run
# ---------------------------------------------------------------------- #
class RunEODRequest(BaseModel):
    target_date: str | None = Field(
        None,
        description="目标日期 YYYY-MM-DD；缺省 = 今日（utils.clock）",
    )
    account_ids: list[int] | None = Field(
        None, description="仅处理指定账户；缺省 = 全部非 benchmark/skip 账户"
    )
    push: bool = Field(True, description="是否推送飞书；replay 模式建议 False")


def _parse_date(s: str | None) -> date | None:
    if s is None:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError as exc:
        raise APIError(
            f"target_date 解析失败: {s!r}",
            code=Code.BAD_REQUEST,
        ) from exc


@router.post("/run", response_model=Envelope, summary="手动触发 EOD 流水（同步阻塞）")
def run_eod(body: RunEODRequest) -> Envelope:
    target = _parse_date(body.target_date)
    try:
        result = eod_pipeline.main(
            target_date=target,
            account_ids=body.account_ids,
            push=body.push,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("EOD 流水抛错: %s", exc)
        raise APIError(
            f"EOD 流水失败: {exc}",
            code=Code.INTERNAL_ERROR,
        ) from exc
    return success(result.to_serializable())


# ---------------------------------------------------------------------- #
# GET /api/eod/last
# ---------------------------------------------------------------------- #
def _logs_dir() -> Path:
    """读 logs 目录（允许 monkeypatch eod_pipeline.DEFAULT_LOGS_DIR 注入临时路径）."""
    return Path(eod_pipeline.DEFAULT_LOGS_DIR)


def _list_log_files() -> list[Path]:
    """按文件名（=日期）倒序列出 ``data/eod_logs/*.json``."""
    d = _logs_dir()
    if not d.exists():
        return []
    files = [p for p in d.iterdir() if p.is_file() and p.suffix == ".json"]
    files.sort(key=lambda p: p.name, reverse=True)
    return files


def _read_log(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise APIError(
            f"读取 EOD 日志失败 {path.name}: {exc}",
            code=Code.INTERNAL_ERROR,
        ) from exc


@router.get("/last", response_model=Envelope, summary="最近一次 EOD 日志")
def get_last_eod() -> Envelope:
    files = _list_log_files()
    if not files:
        raise APIError("尚无 EOD 历史日志", code=Code.NOT_FOUND)
    return success(_read_log(files[0]))


# ---------------------------------------------------------------------- #
# GET /api/eod/logs
# ---------------------------------------------------------------------- #
@router.get("/logs", response_model=Envelope, summary="EOD 历史日志列表")
def list_eod_logs(
    since: str | None = Query(
        None,
        description="起始日期（含），YYYY-MM-DD；缺省 = 不过滤",
    ),
    limit: int = Query(10, ge=1, le=200),
) -> Envelope:
    files = _list_log_files()
    if since is not None:
        try:
            since_d = date.fromisoformat(since)
        except ValueError as exc:
            raise APIError(
                f"since 解析失败: {since!r}", code=Code.BAD_REQUEST
            ) from exc
        files = [p for p in files if p.stem >= since_d.isoformat()]
    files = files[:limit]
    items: list[dict[str, Any]] = []
    for p in files:
        try:
            items.append(_read_log(p))
        except APIError as exc:  # 单条损坏不阻塞列表
            logger.warning("跳过损坏日志 %s: %s", p, exc)
    return success({"items": items, "total": len(items), "limit": limit})


# ---------------------------------------------------------------------- #
# POST /api/eod/match — 开盘撮合（同步阻塞）
# ---------------------------------------------------------------------- #
class RunMatchRequest(BaseModel):
    target_date: str | None = Field(
        None,
        description="目标日期 YYYY-MM-DD；缺省 = 今日（utils.clock）",
    )
    push: bool = Field(
        True, description="是否推送飞书；replay 模式建议 False"
    )
    liquidity_pct: float = Field(
        0.01,
        description="单笔可占 5 日均额比例，默认 0.01（即 1%）",
        ge=0.0,
        le=1.0,
    )


@router.post(
    "/match",
    response_model=Envelope,
    summary="手动触发开盘撮合（同步阻塞）",
)
def run_match(body: RunMatchRequest) -> Envelope:
    target = _parse_date(body.target_date)
    try:
        result = eod_match.main(
            target_date=target,
            push=body.push,
            liquidity_pct=body.liquidity_pct,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("开盘撮合抛错: %s", exc)
        raise APIError(
            f"开盘撮合失败: {exc}",
            code=Code.INTERNAL_ERROR,
        ) from exc
    return success(result.to_serializable())


# ---------------------------------------------------------------------- #
# GET /api/eod/match/last
# ---------------------------------------------------------------------- #
def _match_logs_dir() -> Path:
    return Path(eod_match.DEFAULT_LOGS_DIR)


def _list_match_log_files() -> list[Path]:
    d = _match_logs_dir()
    if not d.exists():
        return []
    files = [p for p in d.iterdir() if p.is_file() and p.suffix == ".json"]
    files.sort(key=lambda p: p.name, reverse=True)
    return files


@router.get(
    "/match/last",
    response_model=Envelope,
    summary="最近一次开盘撮合日志",
)
def get_last_match() -> Envelope:
    files = _list_match_log_files()
    if not files:
        raise APIError("尚无撮合历史日志", code=Code.NOT_FOUND)
    return success(_read_log(files[0]))


__all__ = ["router"]
