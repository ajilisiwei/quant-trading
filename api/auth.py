"""Bearer Token 鉴权.

单用户本地部署，仅做"防误访问"：

1. 启动时如未配置 ``QT_API_TOKEN`` 环境变量，自动生成一个并打印到 stdout。
2. 所有 ``/api/*`` 请求必须带 ``Authorization: Bearer <token>`` header。
3. ``/api/health`` 与 ``/docs`` ``/redoc`` ``/openapi.json`` 不需要 token。
"""

from __future__ import annotations

import logging
import os
import secrets

from fastapi import Header, HTTPException, Query, status

from api.envelope import failure
from api.errors import Code

logger = logging.getLogger(__name__)


ENV_TOKEN = "QT_API_TOKEN"

# 不需要鉴权的前缀（用于 main.py 中的中间件）
PUBLIC_PREFIXES: tuple[str, ...] = (
    "/api/health",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon.ico",
)


def _generate_token() -> str:
    """生成一个 256-bit 的安全随机 token，以 hex 表示."""
    return secrets.token_hex(32)


def get_or_create_token() -> str:
    """读取 / 生成全局 API token.

    - 如果 ``QT_API_TOKEN`` 已设置，直接使用
    - 否则随机生成一个，**写入进程内存**（不写到磁盘 / 日志文件）
      并打印到 stdout 一次，方便用户复制
    """
    existing = os.environ.get(ENV_TOKEN, "").strip()
    if existing:
        return existing
    new_token = _generate_token()
    os.environ[ENV_TOKEN] = new_token
    logger.warning(
        "QT_API_TOKEN 未配置，已生成临时 token（仅本次进程有效）：\n"
        "    %s\n"
        "前端 / curl 请求需要带 Authorization: Bearer <token>。"
        "若希望固定 token，请在 .env 中配置 %s。",
        new_token,
        ENV_TOKEN,
    )
    return new_token


def is_public_path(path: str) -> bool:
    return any(path.startswith(prefix) for prefix in PUBLIC_PREFIXES)


# ---------------------------------------------------------------------- #
# Dependency
# ---------------------------------------------------------------------- #
def require_token(
    authorization: str | None = Header(default=None),
    token_query: str | None = Query(default=None, alias="token"),
) -> str:
    """FastAPI 依赖：检查 Bearer token；通过则返回 token，否则抛 401.

    优先级：``Authorization: Bearer xxx`` > ``?token=xxx`` 查询参数。
    SSE / EventSource 接口使用 query 形式（浏览器原生 EventSource 不支持自定义 header）。
    """
    expected = get_or_create_token()

    # 1) 解析 Bearer header
    bearer_token: str | None = None
    if authorization:
        parts = authorization.split(maxsplit=1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=failure(
                    Code.UNAUTHORIZED,
                    "Authorization 格式必须为 Bearer <token>",
                ).model_dump(mode="json"),
                headers={"WWW-Authenticate": "Bearer"},
            )
        bearer_token = parts[1]

    presented = bearer_token or token_query
    if not presented:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=failure(
                Code.UNAUTHORIZED, "缺少 Authorization 头或 ?token= 查询参数"
            ).model_dump(mode="json"),
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not secrets.compare_digest(presented, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=failure(Code.UNAUTHORIZED, "Token 无效").model_dump(mode="json"),
            headers={"WWW-Authenticate": "Bearer"},
        )

    return presented


__all__ = [
    "ENV_TOKEN",
    "PUBLIC_PREFIXES",
    "get_or_create_token",
    "is_public_path",
    "require_token",
]
