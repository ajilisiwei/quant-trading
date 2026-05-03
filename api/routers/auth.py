"""``/api/auth`` —— 鉴权辅助端点.

目前只有 ``GET /api/auth/verify``：用来在 web 登录界面提交 token 时**先校验再持久化**，
避免无效 token 被存进 ``localStorage`` 后用户每次访问都被 401 卡住。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from api.auth import require_token
from api.envelope import Envelope, success

router = APIRouter(prefix="/api/auth", tags=["system"])


@router.get("/verify", response_model=Envelope, summary="校验 Bearer Token")
def verify_token(_: str = Depends(require_token)) -> Envelope:
    """token 合法 → 200 + ``{"ok": true}``；非法 → 401."""

    return success({"ok": True})
