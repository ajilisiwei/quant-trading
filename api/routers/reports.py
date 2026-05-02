"""``/api/reports`` —— 周/月/年报生成、查询、删除入口.

四个端点：

- ``POST   /api/reports/generate``               同步生成一份报告
- ``GET    /api/reports/list``                   列出已生成的报告元数据
- ``GET    /api/reports/{period}/{label}``       读取单份报告（PeriodResult JSON）
- ``GET    /api/reports/{period}/{label}/markdown`` 读取单份报告原始 Markdown
- ``DELETE /api/reports/{period}/{label}``       删除一份报告（md + json 一并删）

鉴权与 envelope 风格与 ``api/routers/eod.py`` 保持一致（Bearer token）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from scripts import period_report

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/api/reports",
    tags=["reports"],
    dependencies=[Depends(require_token)],
)


_VALID_PERIODS = ("week", "month", "year")


# ---------------------------------------------------------------------- #
# 工具
# ---------------------------------------------------------------------- #
def _reports_dir() -> Path:
    """允许 monkeypatch period_report.REPORTS_DIR 注入临时路径."""
    return Path(period_report.REPORTS_DIR)


def _validate_period(period: str) -> None:
    if period not in _VALID_PERIODS:
        raise APIError(
            f"period 必须是 {_VALID_PERIODS}，收到: {period!r}",
            code=Code.BAD_REQUEST,
        )


def _resolve_paths(period: str, label: str) -> tuple[Path, Path]:
    base = _reports_dir() / period
    return base / f"{label}.md", base / f"{label}.json"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise APIError(
            f"读取报告 JSON 失败 {path.name}: {exc}",
            code=Code.INTERNAL_ERROR,
        ) from exc


# ---------------------------------------------------------------------- #
# POST /api/reports/generate
# ---------------------------------------------------------------------- #
class GenerateReportRequest(BaseModel):
    period: str = Field(..., description="报告周期 week/month/year")
    period_label: str | None = Field(
        None,
        description="周期标签（缺省按当前日期推断）",
    )
    push: bool = Field(True, description="是否推送飞书")
    include_archived: bool = Field(False, description="是否包含归档账户")


@router.post(
    "/generate",
    response_model=Envelope,
    summary="生成周报 / 月报 / 年报（同步阻塞）",
)
def generate_report(body: GenerateReportRequest) -> Envelope:
    _validate_period(body.period)
    try:
        result = period_report.main(
            period=body.period,  # type: ignore[arg-type]
            period_label=body.period_label,
            push=body.push,
            include_archived=body.include_archived,
        )
    except ValueError as exc:
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("生成 %s 报告失败: %s", body.period, exc)
        raise APIError(
            f"生成报告失败: {exc}", code=Code.INTERNAL_ERROR
        ) from exc
    return success(result.to_serializable())


# ---------------------------------------------------------------------- #
# GET /api/reports/list
# ---------------------------------------------------------------------- #
@router.get(
    "/list",
    response_model=Envelope,
    summary="列出已生成的报告元数据",
)
def list_reports(
    period: str = Query(
        "week",
        description="报告周期 week/month/year",
    ),
    limit: int = Query(20, ge=1, le=500),
) -> Envelope:
    _validate_period(period)
    base = _reports_dir() / period
    if not base.exists():
        return success({"items": [], "total": 0, "limit": limit})

    json_files = sorted(
        [p for p in base.iterdir() if p.is_file() and p.suffix == ".json"],
        key=lambda p: p.name,
        reverse=True,
    )[:limit]

    items: list[dict[str, Any]] = []
    for p in json_files:
        try:
            data = _read_json(p)
        except APIError as exc:
            logger.warning("跳过损坏报告 %s: %s", p, exc)
            continue
        items.append(
            {
                "period": data.get("period", period),
                "period_label": data.get("period_label", p.stem),
                "start_date": data.get("start_date"),
                "end_date": data.get("end_date"),
                "accounts_count": len(data.get("accounts_summary") or {}),
                "has_benchmark": data.get("benchmark_summary") is not None,
                "md_path": data.get("md_path"),
                "json_path": data.get("json_path"),
                "push_success": data.get("push_success", False),
            }
        )
    return success({"items": items, "total": len(items), "limit": limit})


# ---------------------------------------------------------------------- #
# GET /api/reports/{period}/{label}/markdown
# ---------------------------------------------------------------------- #
@router.get(
    "/{period}/{label}/markdown",
    response_model=Envelope,
    summary="读取报告原始 Markdown 内容",
)
def get_report_markdown(period: str, label: str) -> Envelope:
    _validate_period(period)
    md_path, _ = _resolve_paths(period, label)
    if not md_path.exists():
        raise APIError(
            f"报告 {period}/{label} 的 Markdown 不存在",
            code=Code.NOT_FOUND,
        )
    try:
        content = md_path.read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        raise APIError(
            f"读取 Markdown 失败: {exc}",
            code=Code.INTERNAL_ERROR,
        ) from exc
    return success(
        {
            "period": period,
            "period_label": label,
            "markdown": content,
            "path": str(md_path),
        }
    )


# ---------------------------------------------------------------------- #
# GET /api/reports/{period}/{label}
# ---------------------------------------------------------------------- #
@router.get(
    "/{period}/{label}",
    response_model=Envelope,
    summary="读取单份报告 (PeriodResult JSON)",
)
def get_report(period: str, label: str) -> Envelope:
    _validate_period(period)
    _, json_path = _resolve_paths(period, label)
    if not json_path.exists():
        raise APIError(
            f"报告 {period}/{label} 不存在",
            code=Code.NOT_FOUND,
        )
    return success(_read_json(json_path))


# ---------------------------------------------------------------------- #
# DELETE /api/reports/{period}/{label}
# ---------------------------------------------------------------------- #
@router.delete(
    "/{period}/{label}",
    response_model=Envelope,
    summary="删除一份报告（md + json）",
)
def delete_report(period: str, label: str) -> Envelope:
    _validate_period(period)
    md_path, json_path = _resolve_paths(period, label)
    if not md_path.exists() and not json_path.exists():
        raise APIError(
            f"报告 {period}/{label} 不存在",
            code=Code.NOT_FOUND,
        )
    deleted: list[str] = []
    for p in (md_path, json_path):
        if p.exists():
            p.unlink()
            deleted.append(str(p))
    logger.info("删除报告 %s/%s · files=%d", period, label, len(deleted))
    return success(
        {"period": period, "period_label": label, "deleted": deleted}
    )


__all__ = ["router"]
