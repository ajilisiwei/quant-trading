"""``/api/risk`` —— 风控规则与黑名单管理."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from risk import load_risk_rules

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_YAML = PROJECT_ROOT / "config" / "config.yaml"

router = APIRouter(
    prefix="/api/risk",
    tags=["risk"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# GET /api/risk/rules
# ---------------------------------------------------------------------- #
@router.get("/rules", response_model=Envelope, summary="当前风控规则")
def get_rules() -> Envelope:
    rules = load_risk_rules()
    return success(
        {
            "max_position_pct": rules.max_position_pct,
            "daily_loss_limit_pct": rules.daily_loss_limit_pct,
            "blacklist": [
                {"code": e.code, "reason": e.reason} for e in rules.blacklist
            ],
        }
    )


# ---------------------------------------------------------------------- #
# PATCH /api/risk/rules
# ---------------------------------------------------------------------- #
class PatchRulesRequest(BaseModel):
    max_position_pct: float | None = Field(None, ge=0.0, le=1.0)
    daily_loss_limit_pct: float | None = Field(None, ge=-100.0, le=0.0)


@router.patch("/rules", response_model=Envelope, summary="更新规则数值")
def patch_rules(body: PatchRulesRequest) -> Envelope:
    raw = _read_yaml()
    risk_cfg = raw.setdefault("risk", {})
    if body.max_position_pct is not None:
        risk_cfg["max_position_pct"] = body.max_position_pct
    if body.daily_loss_limit_pct is not None:
        risk_cfg["daily_loss_limit_pct"] = body.daily_loss_limit_pct
    _write_yaml(raw)
    return get_rules()


# ---------------------------------------------------------------------- #
# Blacklist
# ---------------------------------------------------------------------- #
class BlacklistItem(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    reason: str = Field("", max_length=100)


@router.get("/blacklist", response_model=Envelope, summary="黑名单列表")
def list_blacklist() -> Envelope:
    rules = load_risk_rules()
    items = [{"code": e.code, "reason": e.reason} for e in rules.blacklist]
    return success({"items": items, "total": len(items)})


@router.post("/blacklist", response_model=Envelope, summary="添加黑名单条目")
def add_blacklist(body: BlacklistItem) -> Envelope:
    raw = _read_yaml()
    risk_cfg = raw.setdefault("risk", {})
    bl = risk_cfg.setdefault("blacklist", [])
    if not isinstance(bl, list):
        bl = []
        risk_cfg["blacklist"] = bl
    if any(
        isinstance(it, dict) and str(it.get("code")) == body.code for it in bl
    ):
        raise APIError(
            f"代码 {body.code} 已在黑名单",
            code=Code.CONFLICT,
        )
    bl.append({"code": body.code, "reason": body.reason})
    _write_yaml(raw)
    return list_blacklist()


@router.delete(
    "/blacklist/{code}", response_model=Envelope, summary="删除黑名单条目"
)
def remove_blacklist(code: str) -> Envelope:
    raw = _read_yaml()
    risk_cfg = raw.get("risk")
    if not isinstance(risk_cfg, dict):
        raise APIError(f"代码 {code} 不在黑名单", code=Code.NOT_FOUND)
    bl = risk_cfg.get("blacklist")
    if not isinstance(bl, list):
        raise APIError(f"代码 {code} 不在黑名单", code=Code.NOT_FOUND)
    new_bl = [it for it in bl if not (
        isinstance(it, dict) and str(it.get("code")) == code
    )]
    if len(new_bl) == len(bl):
        raise APIError(f"代码 {code} 不在黑名单", code=Code.NOT_FOUND)
    risk_cfg["blacklist"] = new_bl
    _write_yaml(raw)
    return list_blacklist()


# ---------------------------------------------------------------------- #
# GET /api/risk/blocked  —— 历史拦截记录（暂为空，待 Sprint 扩展持久化）
# ---------------------------------------------------------------------- #
@router.get("/blocked", response_model=Envelope, summary="拦截记录")
def list_blocked() -> Envelope:
    return success(
        {
            "items": [],
            "total": 0,
            "note": "拦截记录尚未持久化；扫描时实时返回，不入库",
        }
    )


# ---------------------------------------------------------------------- #
# Helpers
# ---------------------------------------------------------------------- #
def _read_yaml() -> dict[str, Any]:
    import yaml

    if not CONFIG_YAML.exists():
        return {}
    raw = yaml.safe_load(CONFIG_YAML.read_text(encoding="utf-8")) or {}
    return raw if isinstance(raw, dict) else {}


def _write_yaml(data: dict[str, Any]) -> None:
    import yaml

    CONFIG_YAML.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_YAML.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    logger.info("已写入 %s", CONFIG_YAML)
