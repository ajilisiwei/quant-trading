"""``/api/health`` —— 不需要 token 的存活检查 + 子系统健康状态."""

from __future__ import annotations

import os
from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from api.envelope import Envelope, success
from api.deps import get_broker
from broker import PaperBroker

router = APIRouter(prefix="/api/health", tags=["system"])


@router.get("", response_model=Envelope, summary="存活检查")
def health() -> Envelope:
    """简单的存活检查；不查任何子系统，只回 ``ok``."""
    return success(
        {
            "status": "ok",
            "service": "quant-trading-api",
            "version": os.environ.get("QT_VERSION", "0.1.0"),
            "ts": datetime.now(tz=timezone.utc).astimezone().isoformat(timespec="seconds"),
        }
    )


@router.get("/broker", response_model=Envelope, summary="Broker 子系统健康")
def health_broker(broker: PaperBroker = Depends(get_broker)) -> Envelope:
    """读 broker 现金 / 流水数，确认 SQLite 可读."""
    cash = broker.get_cash()
    trades_count = len(broker.list_trades(limit=10_000))
    snapshots = broker.list_snapshots(limit=1)
    last_snapshot = snapshots[0].date if snapshots else None
    return success(
        {
            "status": "ok",
            "cash": cash,
            "trades_count": trades_count,
            "last_snapshot": last_snapshot,
            "currency": broker.currency,
        }
    )
