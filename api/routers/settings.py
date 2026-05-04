"""``/api/settings`` —— 配置 / 环境变量 / 飞书 / 系统健康 / 危险操作."""

from __future__ import annotations

import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.auth import require_token
from api.deps import get_broker
from api.envelope import Envelope, success
from api.errors import APIError, Code
from broker import PaperBroker

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_YAML = PROJECT_ROOT / "config" / "config.yaml"

router = APIRouter(
    prefix="/api/settings",
    tags=["settings"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# Config
# ---------------------------------------------------------------------- #
@router.get("/config", response_model=Envelope, summary="解析后的全部配置（脱敏）")
def get_config() -> Envelope:
    import yaml

    if not CONFIG_YAML.exists():
        return success({"config": {}, "path": str(CONFIG_YAML), "exists": False})
    raw = yaml.safe_load(CONFIG_YAML.read_text(encoding="utf-8")) or {}
    # 脱敏：feishu webhook
    feishu = raw.get("feishu") if isinstance(raw, dict) else None
    if isinstance(feishu, dict) and feishu.get("webhook_url"):
        feishu["webhook_url"] = _mask_url(str(feishu["webhook_url"]))
    return success(
        {
            "config": raw,
            "path": str(CONFIG_YAML),
            "exists": True,
            "size_bytes": CONFIG_YAML.stat().st_size,
        }
    )


@router.get("/config/raw", response_model=Envelope, summary="YAML 原文（脱敏）")
def get_config_raw() -> Envelope:
    if not CONFIG_YAML.exists():
        return success({"text": "", "path": str(CONFIG_YAML)})
    text = CONFIG_YAML.read_text(encoding="utf-8")
    text = re.sub(
        r'(webhook_url\s*:\s*["\']?)(https?://\S+)',
        lambda m: f"{m.group(1)}{_mask_url(m.group(2))}",
        text,
    )
    return success({"text": text, "path": str(CONFIG_YAML)})


# ---------------------------------------------------------------------- #
# Env
# ---------------------------------------------------------------------- #
# 含这些子串的 env key 视为敏感（API key / 飞书 webhook / 鉴权 token / 密码 / dsn 等）
_SENSITIVE_KEYWORDS = (
    "KEY",
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "WEBHOOK",
    "DSN",
    "CREDENTIAL",
)


def _is_sensitive_key(key: str) -> bool:
    return any(kw in key.upper() for kw in _SENSITIVE_KEYWORDS)


def _mask_secret(value: str) -> str:
    """敏感值仅露最前 4 位 + 总长度，便于 audit 但不回显原文."""
    if not value:
        return ""
    if len(value) <= 6:
        return "***"
    return f"{value[:4]}*** ({len(value)} chars)"


@router.get("/env", response_model=Envelope, summary="QT_* 环境变量（脱敏）")
def list_env() -> Envelope:
    env: list[dict[str, Any]] = []
    for key, value in sorted(os.environ.items()):
        if not key.startswith("QT_"):
            continue
        sensitive = _is_sensitive_key(key)
        if sensitive:
            display = _mask_secret(value) if value else ""
        else:
            display = value
        env.append(
            {
                "key": key,
                "value": display,
                "configured": bool(value),
                "sensitive": sensitive,
            }
        )
    return success({"items": env, "total": len(env)})


# ---------------------------------------------------------------------- #
# Feishu
# ---------------------------------------------------------------------- #
@router.get("/feishu", response_model=Envelope, summary="飞书 Webhook 配置状态")
def feishu_status() -> Envelope:
    from signals.feishu import get_webhook_url

    url = get_webhook_url()
    return success(
        {
            "configured": bool(url),
            "masked_url": _mask_url(url) if url else "",
            "source": "QT_FEISHU_WEBHOOK"
            if os.environ.get("QT_FEISHU_WEBHOOK")
            else ("config.yaml" if url else "none"),
        }
    )


class FeishuTestRequest(BaseModel):
    message: str | None = None


@router.post(
    "/feishu/test", response_model=Envelope, summary="测试推送一条飞书消息"
)
def feishu_test(body: FeishuTestRequest | None = None) -> Envelope:
    from signals.feishu import get_webhook_url, send_feishu_signal

    if not get_webhook_url():
        return success(
            {"sent": False, "reason": "Webhook 未配置（QT_FEISHU_WEBHOOK 或 config.yaml）"}
        )
    msg = (body.message if body else None) or "Web 测试推送 · 来自 Quant Terminal"
    ok = send_feishu_signal(
        signal_type="HOLD",
        stock_code="000000",
        stock_name="测试",
        price=0.0,
        reason=msg,
        strategy="manual_test",
    )
    return success({"sent": ok, "reason": "" if ok else "推送失败，详见后端日志"})


# ---------------------------------------------------------------------- #
# System health
# ---------------------------------------------------------------------- #
@router.get("/system", response_model=Envelope, summary="系统健康综合")
def system_health(broker: PaperBroker = Depends(get_broker)) -> Envelope:
    from signals.feishu import get_webhook_url
    from api.auth import TOKEN_FILE, ENV_TOKEN

    db_path = Path(broker.db_path)
    db_size = db_path.stat().st_size if db_path.exists() else 0
    snapshots = broker.list_snapshots(limit=1)
    last_snapshot = snapshots[0].date if snapshots else None

    # 数据缓存目录
    daily_dir = PROJECT_ROOT / "data" / "daily"
    daily_count = (
        len(list(daily_dir.glob("*.parquet"))) if daily_dir.exists() else 0
    )
    daily_size = sum(
        f.stat().st_size for f in daily_dir.glob("*.parquet")
    ) if daily_dir.exists() else 0

    return success(
        {
            "data": {
                "status": "ok",
                "cached_stocks": daily_count,
                "cache_size_bytes": daily_size,
                "last_snapshot": last_snapshot,
            },
            "broker": {
                "status": "ok",
                "db_path": str(db_path),
                "db_size_bytes": db_size,
                "trades_count": len(broker.list_trades(limit=10_000)),
                "positions_count": len(broker.get_positions({})),
                "snapshots_count": len(broker.list_snapshots(limit=10_000)),
            },
            "feishu": {
                "status": "ok" if get_webhook_url() else "warn",
                "configured": bool(get_webhook_url()),
            },
            "tasks": {
                "status": "ok",
                "last_run": None,
            },
            "auth": {
                # 当前生效 token 的来源：env / file / 进程内（runtime fallback）
                "token_source": (
                    "env" if os.environ.get(ENV_TOKEN, "").strip()
                    else "file" if TOKEN_FILE.exists()
                    else "runtime"
                ),
                "token_file_path": str(TOKEN_FILE),
                "token_file_exists": TOKEN_FILE.exists(),
            },
        }
    )


# ---------------------------------------------------------------------- #
# Dangerous operations
# ---------------------------------------------------------------------- #
class ConfirmRequest(BaseModel):
    """所有破坏性操作必须显式带上预期的 ``confirm`` 字符串.

    服务端校验 ``confirm == kind``（broker_reset / signals_clear / cache_clear）。
    防止误调用。
    """

    confirm: str = Field(
        ...,
        description="必须等于操作类型字符串，与 URL 路径同义",
    )


def _require_confirm(body: ConfirmRequest, expected: str) -> None:
    if body.confirm != expected:
        raise APIError(
            f'危险操作需要 confirm="{expected}"，但收到 "{body.confirm}"',
            code=Code.BAD_REQUEST,
        )


@router.post(
    "/broker/reset",
    response_model=Envelope,
    summary="清空模拟券商账户（trades / positions / snapshots）",
)
def broker_reset(
    body: ConfirmRequest,
    broker: PaperBroker = Depends(get_broker),
) -> Envelope:
    _require_confirm(body, "broker_reset")
    broker.reset()
    return success(
        {
            "ok": True,
            "cash": broker.get_cash(),
            "initial_cash": broker.get_initial_cash(),
            "kind": "broker_reset",
        }
    )


@router.post(
    "/signals/clear",
    response_model=Envelope,
    summary="清空 signals 历史表（data/signals.db）",
)
def signals_clear(body: ConfirmRequest) -> Envelope:
    _require_confirm(body, "signals_clear")
    from signals.store import get_default_store

    deleted = get_default_store().clear()
    return success({"ok": True, "deleted": deleted, "kind": "signals_clear"})


@router.post(
    "/cache/clear",
    response_model=Envelope,
    summary="清空本地缓存目录（data/cache/）",
)
def cache_clear(body: ConfirmRequest) -> Envelope:
    _require_confirm(body, "cache_clear")
    cache_dir = PROJECT_ROOT / "data" / "cache"
    bytes_freed = 0
    files_removed = 0
    if cache_dir.exists():
        for entry in cache_dir.iterdir():
            try:
                if entry.is_file() or entry.is_symlink():
                    bytes_freed += entry.stat().st_size
                    entry.unlink()
                    files_removed += 1
                elif entry.is_dir():
                    bytes_freed += sum(
                        f.stat().st_size for f in entry.rglob("*") if f.is_file()
                    )
                    shutil.rmtree(entry)
                    files_removed += 1
            except OSError as exc:  # noqa: BLE001
                logger.warning("清缓存失败 %s: %s", entry, exc)
    cache_dir.mkdir(parents=True, exist_ok=True)
    return success(
        {
            "ok": True,
            "files_removed": files_removed,
            "bytes_freed": bytes_freed,
            "path": str(cache_dir),
            "kind": "cache_clear",
        }
    )


# ---------------------------------------------------------------------- #
# Helpers
# ---------------------------------------------------------------------- #
def _mask_url(url: str) -> str:
    if not url:
        return ""
    # 保留 protocol + host + 前 N 字符 + ****
    m = re.match(r"^(https?://[^/]+/[^/]*?/[^/]+/[^/]+/)([^?#]+)", url)
    if m:
        prefix = m.group(1)
        token = m.group(2)
        if len(token) > 12:
            return f"{prefix}{token[:6]}****{token[-4:]}"
        return f"{prefix}****"
    if len(url) > 24:
        return f"{url[:24]}****"
    return "****"
