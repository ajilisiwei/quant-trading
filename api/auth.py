"""Bearer Token 鉴权.

单用户本地部署，仅做"防误访问"：

1. 启动时优先级：``QT_API_TOKEN`` env > ``data/.api_token`` 缓存文件 > 自动生成。
2. 自动生成的 token 会**自动写入** ``data/.api_token``（``.gitignore`` 已忽略
   ``*.api_token`` 模式），下次重启不再变化。
3. 所有 ``/api/*`` 请求必须带 ``Authorization: Bearer <token>`` 或 ``?token=`` 查询。
4. ``/api/health`` 与 ``/docs`` ``/redoc`` ``/openapi.json`` 不需要 token。
"""

from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path

from fastapi import Header, HTTPException, Query, status

from api.envelope import failure
from api.errors import Code

logger = logging.getLogger(__name__)


ENV_TOKEN = "QT_API_TOKEN"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TOKEN_FILE = PROJECT_ROOT / "data" / ".api_token"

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


def _read_token_file() -> str | None:
    """从 ``data/.api_token`` 读取已持久化的 token；不存在 / 损坏时返回 None."""
    try:
        if not TOKEN_FILE.exists():
            return None
        content = TOKEN_FILE.read_text(encoding="utf-8").strip()
        # 简单校验：64 hex 字符（与 _generate_token 一致）
        if len(content) >= 32 and all(c in "0123456789abcdefABCDEF" for c in content):
            return content
        logger.warning("token 文件 %s 内容不合法，忽略", TOKEN_FILE)
        return None
    except OSError as exc:
        logger.warning("读取 token 文件失败 %s: %s", TOKEN_FILE, exc)
        return None


def _write_token_file(token: str) -> None:
    """把 token 写入 ``data/.api_token``（仅 owner 可读）.

    失败仅记日志，不抛 — 持久化只是"省事"，不是必须项。
    """
    try:
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(token, encoding="utf-8")
        # 0600：仅 owner 读写
        try:
            os.chmod(TOKEN_FILE, 0o600)
        except OSError:
            pass  # Windows 等不支持
    except OSError as exc:
        logger.warning("写入 token 文件失败 %s: %s", TOKEN_FILE, exc)


def get_or_create_token() -> str:
    """读取 / 生成全局 API token.

    优先级：
    1. ``QT_API_TOKEN`` env 已设置 → 直接使用（不落盘）
    2. ``data/.api_token`` 已存在 → 复用（升级到 env 供进程内子模块共享）
    3. 都没有 → 随机生成 + 落盘 + 打印
    """
    existing = os.environ.get(ENV_TOKEN, "").strip()
    if existing:
        return existing

    persisted = _read_token_file()
    if persisted:
        os.environ[ENV_TOKEN] = persisted
        logger.info(
            "复用持久化 token（来自 %s）。如需轮转，删除该文件或导出 %s.",
            TOKEN_FILE,
            ENV_TOKEN,
        )
        return persisted

    new_token = _generate_token()
    os.environ[ENV_TOKEN] = new_token
    _write_token_file(new_token)
    logger.warning(
        "已自动生成 API token 并落到 %s：\n"
        "    %s\n"
        "前端 / curl 请求需要带 Authorization: Bearer <token>。"
        "若希望固定 token，可在 .env 中显式配置 %s。",
        TOKEN_FILE,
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
