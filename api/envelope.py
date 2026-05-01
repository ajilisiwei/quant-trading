"""统一响应信封.

所有 API 返回都经过 :func:`success` / :func:`failure` 包装，前端只需检查
``ok`` 字段就能知道是否需要走错误处理分支。
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from pydantic import BaseModel, Field


def _now_iso() -> str:
    # 使用 ISO 8601 + 毫秒，便于前端排查
    from datetime import datetime, timezone
    return datetime.now(tz=timezone.utc).astimezone().isoformat(timespec="milliseconds")


def _request_id() -> str:
    return uuid.uuid4().hex[:16]


class Meta(BaseModel):
    """每条响应都带的元数据，便于排查."""

    request_id: str = Field(default_factory=_request_id)
    ts: str = Field(default_factory=_now_iso)
    duration_ms: int | None = None


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | None = None


class Envelope(BaseModel):
    """统一响应格式."""

    ok: bool
    data: Any | None = None
    error: ErrorBody | None = None
    meta: Meta = Field(default_factory=Meta)


# ---------------------------------------------------------------------- #
# 工厂
# ---------------------------------------------------------------------- #
def success(data: Any = None, meta: Meta | None = None) -> Envelope:
    return Envelope(ok=True, data=data, meta=meta or Meta())


def failure(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    meta: Meta | None = None,
) -> Envelope:
    return Envelope(
        ok=False,
        error=ErrorBody(code=code, message=message, details=details),
        meta=meta or Meta(),
    )


# ---------------------------------------------------------------------- #
# 计时上下文管理器（在路由处理函数中使用）
# ---------------------------------------------------------------------- #
class Timer:
    """简单的耗时统计，写入 Meta.duration_ms."""

    def __init__(self) -> None:
        self.meta = Meta()
        self._start: float | None = None

    def __enter__(self) -> Meta:
        self._start = time.perf_counter()
        return self.meta

    def __exit__(self, *_exc) -> None:
        if self._start is not None:
            self.meta.duration_ms = int((time.perf_counter() - self._start) * 1000)


__all__ = [
    "Envelope",
    "ErrorBody",
    "Meta",
    "Timer",
    "success",
    "failure",
]
