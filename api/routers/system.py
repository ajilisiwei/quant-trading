"""``/api/system`` —— 系统级调试 / 测试控制端点.

包括：

- ``GET /api/system/clock`` —— 当前全局时钟状态（墙钟 / 虚拟）
- ``PUT /api/system/clock`` —— 切换为虚拟时钟（指定日期 / 时分）或还原墙钟
- ``GET /api/system/feishu/sandbox`` —— 沙盒模式开关 + 最近拦截下来的飞书消息
- ``POST /api/system/feishu/sandbox/clear`` —— 清空沙盒消息缓冲

这些端点主要服务于：

1. **休市日 / 非交易时间的系统联调** —— 用 VirtualClock 把"今天"指向最近一个
   交易日，整个 EOD pipeline / 信号 / 通知 都按那一天跑.
2. **回放可视化** —— 前端 TopBar 显示当前时钟状态，避免混淆"墙钟今天"
   与"虚拟今天".
"""

from __future__ import annotations

import logging
import os
from datetime import date as date_cls, datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from signals import feishu as feishu_mod
from utils.clock import (
    VirtualClock,
    WallClock,
    get_clock,
    reset_clock,
    set_clock,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/system",
    tags=["system"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# Clock
# ---------------------------------------------------------------------- #
class SetClockBody(BaseModel):
    """``PUT /api/system/clock`` —— 切换全局时钟.

    - ``mode == "wall"`` → 还原 :class:`WallClock`（``date`` 字段被忽略）
    - ``mode == "virtual"`` → 切换 :class:`VirtualClock`，指向 ``date``
    """

    mode: str = Field(..., pattern="^(wall|virtual)$")
    date: date_cls | None = None
    hour: int = Field(15, ge=0, le=23)
    minute: int = Field(0, ge=0, le=59)
    second: int = Field(0, ge=0, le=59)


def _clock_payload() -> dict[str, Any]:
    clock = get_clock()
    nowt = clock.now()
    return {
        "mode": "virtual" if clock.is_virtual() else "wall",
        "now": nowt.isoformat(timespec="seconds"),
        "today": clock.today().isoformat(),
        "is_virtual": clock.is_virtual(),
        "wallclock_now": datetime.now().isoformat(timespec="seconds"),
    }


@router.get("/clock", response_model=Envelope, summary="读取全局时钟状态")
def get_clock_state() -> Envelope:
    return success(_clock_payload())


@router.put("/clock", response_model=Envelope, summary="切换全局时钟（墙钟 / 虚拟）")
def set_clock_state(body: SetClockBody) -> Envelope:
    if body.mode == "wall":
        reset_clock()
        logger.info("API 触发：时钟还原为 WallClock")
        return success(_clock_payload())

    target = body.date or date_cls.today()
    clock = VirtualClock(
        target,
        intra_day_hour=body.hour,
        intra_day_minute=body.minute,
        intra_day_second=body.second,
    )
    set_clock(clock)
    logger.info("API 触发：时钟切换到 %r", clock)
    return success(_clock_payload())


# ---------------------------------------------------------------------- #
# Feishu sandbox
# ---------------------------------------------------------------------- #
class SetSandboxBody(BaseModel):
    """``PUT /api/system/feishu/sandbox`` —— 切换飞书沙盒开关."""

    enabled: bool


def _sandbox_payload(limit: int = 50) -> dict[str, Any]:
    return {
        "enabled": feishu_mod.is_sandbox(),
        "buffer_size": len(feishu_mod._SANDBOX_BUFFER),  # noqa: SLF001
        "messages": feishu_mod.sandbox_messages(limit=limit),
        "webhook_configured": bool(feishu_mod.get_webhook_url()),
    }


@router.get(
    "/feishu/sandbox",
    response_model=Envelope,
    summary="读取飞书沙盒状态 + 最近拦截消息",
)
def get_feishu_sandbox(limit: int = 50) -> Envelope:
    return success(_sandbox_payload(limit=limit))


@router.put(
    "/feishu/sandbox",
    response_model=Envelope,
    summary="切换飞书沙盒开关",
)
def set_feishu_sandbox(body: SetSandboxBody) -> Envelope:
    if body.enabled:
        os.environ[feishu_mod.ENV_FEISHU_SANDBOX] = "1"
    else:
        os.environ.pop(feishu_mod.ENV_FEISHU_SANDBOX, None)
    logger.info("飞书沙盒模式 → %s", "ON" if body.enabled else "OFF")
    return success(_sandbox_payload())


@router.post(
    "/feishu/sandbox/clear",
    response_model=Envelope,
    summary="清空飞书沙盒消息缓冲",
)
def clear_feishu_sandbox() -> Envelope:
    n = feishu_mod.sandbox_clear()
    return success({"cleared": n})
