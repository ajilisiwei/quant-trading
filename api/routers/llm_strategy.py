"""``/api/llm/strategy`` —— 自然语言策略生成 / 迭代 / promote.

端点：

- ``POST /api/llm/strategy/build``         自然语言 → DSL → 入库
- ``POST /api/llm/strategy/iterate/{id}``  基于现有版本迭代
- ``GET  /api/llm/strategy``               列表（默认每个 name 取最新版）
- ``GET  /api/llm/strategy/{id}``          单个详情
- ``GET  /api/llm/strategy/{id}/versions`` 整棵迭代树
- ``GET  /api/llm/strategy/{id}/replays``  历史 replay 记录
- ``POST /api/llm/strategy/{id}/promote``  注册到 _STRATEGY_REGISTRY
- ``DELETE /api/llm/strategy/{id}``        软删除
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from llm.cost import BudgetExceeded
from llm.provider.base import ProviderError
from llm.strategy import build_from_text, iterate_strategy
from llm.strategy.store import get_strategy_store
from strategies.dsl.compiler import DSLCompileError, compile_dsl
from strategies.dsl.registry import promote_dsl, unregister_dsl
from strategies.dsl.spec import validate_dsl_payload

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/llm/strategy",
    tags=["llm"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# /build
# ---------------------------------------------------------------------- #
class BuildBody(BaseModel):
    description: str = Field(..., min_length=4, max_length=4000)
    name: str | None = Field(default=None, max_length=64)


@router.post("/build", response_model=Envelope, summary="自然语言 → DSL（新策略）")
def build(body: BuildBody) -> Envelope:
    try:
        result = build_from_text(body.description, name=body.name)
    except BudgetExceeded as exc:
        raise APIError(str(exc), code=Code.UNPROCESSABLE) from exc
    except ProviderError as exc:
        raise APIError(f"LLM provider 错误: {exc}", code=Code.TASK_FAILED) from exc
    except (ValueError, DSLCompileError) as exc:
        raise APIError(str(exc), code=Code.UNPROCESSABLE) from exc
    return success(
        {
            **result.strategy.to_dict(),
            "explanation": result.explanation,
            "warnings": result.warnings,
            "dry_run": result.dry_run.to_dict() if result.dry_run else None,
        }
    )


class IterateBody(BaseModel):
    instruction: str = Field(..., min_length=4, max_length=4000)


@router.post("/iterate/{parent_id}", response_model=Envelope, summary="基于现有版本迭代")
def iterate(parent_id: int, body: IterateBody) -> Envelope:
    try:
        result = iterate_strategy(parent_id, body.instruction)
    except BudgetExceeded as exc:
        raise APIError(str(exc), code=Code.UNPROCESSABLE) from exc
    except ProviderError as exc:
        raise APIError(f"LLM provider 错误: {exc}", code=Code.TASK_FAILED) from exc
    except (ValueError, DSLCompileError) as exc:
        raise APIError(str(exc), code=Code.UNPROCESSABLE) from exc
    return success(
        {
            **result.strategy.to_dict(),
            "explanation": result.explanation,
            "warnings": result.warnings,
            "dry_run": result.dry_run.to_dict() if result.dry_run else None,
        }
    )


# ---------------------------------------------------------------------- #
# 列表 / 详情
# ---------------------------------------------------------------------- #
@router.get("", response_model=Envelope, summary="LLM 策略列表（默认每名最新版）")
def list_strategies(
    archived: bool = Query(False),
    latest_per_name: bool = Query(True),
) -> Envelope:
    items = get_strategy_store().list(
        archived=archived,
        latest_per_name=latest_per_name,
    )
    return success({"items": [s.to_dict() for s in items], "total": len(items)})


@router.get("/{strategy_id}", response_model=Envelope, summary="策略详情")
def get_strategy(strategy_id: int) -> Envelope:
    s = get_strategy_store().get(strategy_id)
    if s is None:
        raise APIError("策略不存在", code=Code.NOT_FOUND)
    return success(s.to_dict())


@router.get("/{strategy_id}/versions", response_model=Envelope, summary="同 name 的全部版本")
def list_versions(strategy_id: int) -> Envelope:
    store = get_strategy_store()
    s = store.get(strategy_id)
    if s is None:
        raise APIError("策略不存在", code=Code.NOT_FOUND)
    items = store.list_versions(s.name)
    return success({"items": [v.to_dict() for v in items], "total": len(items)})


@router.get("/{strategy_id}/replays", response_model=Envelope, summary="该版本的历史 replay")
def list_replays(strategy_id: int) -> Envelope:
    store = get_strategy_store()
    if store.get(strategy_id) is None:
        raise APIError("策略不存在", code=Code.NOT_FOUND)
    items = store.list_replays(strategy_id)
    return success({"items": [r.to_dict() for r in items], "total": len(items)})


# ---------------------------------------------------------------------- #
# Promote / 删除
# ---------------------------------------------------------------------- #
class ApplicableCodesBody(BaseModel):
    codes: list[str] = Field(default_factory=list)


@router.put(
    "/{strategy_id}/applicable-codes",
    response_model=Envelope,
    summary="编辑策略的适用标的（仅 DSL 字段，不重跑 LLM）",
)
def update_applicable_codes(strategy_id: int, body: ApplicableCodesBody) -> Envelope:
    """声明该 DSL 适用于哪些股票. 空列表 = 无限制（任何 code 都可订阅）."""
    store = get_strategy_store()
    s = store.get(strategy_id)
    if s is None:
        raise APIError("策略不存在", code=Code.NOT_FOUND)
    # 校验 + 写回 DSL JSON
    new_dsl = dict(s.dsl)
    new_dsl["applicable_codes"] = body.codes if body.codes else None
    try:
        validated = validate_dsl_payload(new_dsl)
    except ValueError as exc:
        raise APIError(f"代码校验失败：{exc}", code=Code.BAD_REQUEST) from exc
    store.update_dsl(strategy_id, validated.to_json())
    refreshed = store.get(strategy_id)
    assert refreshed is not None
    return success(refreshed.to_dict())


@router.post(
    "/{strategy_id}/promote",
    response_model=Envelope,
    summary="把 DSL 注册到主策略表（之后可以在回测 / 信号扫描中用）",
)
def promote(strategy_id: int) -> Envelope:
    store = get_strategy_store()
    s = store.get(strategy_id)
    if s is None:
        raise APIError("策略不存在", code=Code.NOT_FOUND)
    try:
        dsl = validate_dsl_payload(s.dsl)
        klass = compile_dsl(dsl)
    except (ValueError, DSLCompileError) as exc:
        raise APIError(f"DSL 编译失败：{exc}", code=Code.UNPROCESSABLE) from exc
    promote_dsl(s.runtime_id(), klass)
    store.mark_promoted(s.id, True)
    return success({"id": s.id, "strategy_id": s.runtime_id(), "promoted": True})


@router.delete("/{strategy_id}", response_model=Envelope, summary="软删除（archive）")
def delete_strategy(strategy_id: int) -> Envelope:
    store = get_strategy_store()
    s = store.get(strategy_id)
    if s is None:
        raise APIError("策略不存在", code=Code.NOT_FOUND)
    store.archive(strategy_id)
    if s.promoted:
        unregister_dsl(s.runtime_id())
        store.mark_promoted(strategy_id, False)
    return success({"id": strategy_id, "archived": True})
