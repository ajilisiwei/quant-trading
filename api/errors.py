"""集中定义 API 错误码 + 自定义异常 + 全局异常处理器.

错误码字符串与 ``docs/web/api-spec.md`` 中的列表保持一致；新增错误码必须同步文档。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from api.envelope import failure

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 错误码常量（必须与 docs/web/api-spec.md 同步）
# ---------------------------------------------------------------------- #
class Code:
    BAD_REQUEST = "BAD_REQUEST"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    UNPROCESSABLE = "UNPROCESSABLE"
    INSUFFICIENT_CASH = "INSUFFICIENT_CASH"
    INSUFFICIENT_POSITION = "INSUFFICIENT_POSITION"
    INVALID_ORDER = "INVALID_ORDER"
    RISK_BLOCKED = "RISK_BLOCKED"
    TASK_FAILED = "TASK_FAILED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


# 错误码 → HTTP 状态码
_HTTP_STATUS: dict[str, int] = {
    Code.BAD_REQUEST: 400,
    Code.UNAUTHORIZED: 401,
    Code.FORBIDDEN: 403,
    Code.NOT_FOUND: 404,
    Code.CONFLICT: 409,
    Code.UNPROCESSABLE: 422,
    Code.INSUFFICIENT_CASH: 422,
    Code.INSUFFICIENT_POSITION: 422,
    Code.INVALID_ORDER: 422,
    Code.RISK_BLOCKED: 422,
    Code.TASK_FAILED: 500,
    Code.INTERNAL_ERROR: 500,
}


def http_status_for(code: str) -> int:
    return _HTTP_STATUS.get(code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ---------------------------------------------------------------------- #
# 自定义异常基类
# ---------------------------------------------------------------------- #
class APIError(Exception):
    """所有可被 API 安全暴露的异常基类."""

    code: str = Code.INTERNAL_ERROR

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details
        if code is not None:
            self.code = code


class NotFoundError(APIError):
    code = Code.NOT_FOUND


class ConflictError(APIError):
    code = Code.CONFLICT


class UnprocessableError(APIError):
    code = Code.UNPROCESSABLE


# ---------------------------------------------------------------------- #
# Broker 异常 → API 错误码 映射
# ---------------------------------------------------------------------- #
def map_broker_error(exc: Exception) -> tuple[str, str]:
    """把 broker / risk 等业务层异常翻译为 (code, message)."""
    from broker.paper import (
        InsufficientCash,
        InsufficientPosition,
        InvalidOrder,
    )

    if isinstance(exc, InsufficientCash):
        return Code.INSUFFICIENT_CASH, str(exc)
    if isinstance(exc, InsufficientPosition):
        return Code.INSUFFICIENT_POSITION, str(exc)
    if isinstance(exc, InvalidOrder):
        return Code.INVALID_ORDER, str(exc)
    if isinstance(exc, ValueError):
        return Code.BAD_REQUEST, str(exc)
    return Code.INTERNAL_ERROR, str(exc) or "未捕获的内部错误"


# ---------------------------------------------------------------------- #
# 全局异常处理器
# ---------------------------------------------------------------------- #
async def api_error_handler(_request: Request, exc: APIError) -> JSONResponse:
    """处理 :class:`APIError` 子类异常."""
    return JSONResponse(
        status_code=http_status_for(exc.code),
        content=failure(exc.code, exc.message, exc.details).model_dump(mode="json"),
    )


async def validation_error_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    """处理 Pydantic 校验失败."""
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content=failure(
            Code.BAD_REQUEST,
            "请求参数校验失败",
            details={"errors": exc.errors()},
        ).model_dump(mode="json"),
    )


async def broker_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    """处理 broker / risk / 业务层抛出的可恢复异常."""
    code, message = map_broker_error(exc)
    return JSONResponse(
        status_code=http_status_for(code),
        content=failure(code, message).model_dump(mode="json"),
    )


async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    """兜底：所有未明确处理的异常都翻译为统一信封 + 记日志."""
    code, message = map_broker_error(exc)
    if code == Code.INTERNAL_ERROR:
        logger.exception("Unhandled API exception")
    return JSONResponse(
        status_code=http_status_for(code),
        content=failure(code, message).model_dump(mode="json"),
    )


__all__ = [
    "Code",
    "APIError",
    "NotFoundError",
    "ConflictError",
    "UnprocessableError",
    "http_status_for",
    "map_broker_error",
    "api_error_handler",
    "broker_error_handler",
    "validation_error_handler",
    "unhandled_error_handler",
]
