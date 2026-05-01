"""``/api/dashboard/summary`` —— 首页一次拉齐所有 KPI 数据.

避免前端开 4-5 个并行请求；后续轮询也只刷一个端点。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends

from api.auth import require_token
from api.deps import get_broker
from api.envelope import Envelope, success
from broker import PaperBroker

router = APIRouter(
    prefix="/api/dashboard",
    tags=["dashboard"],
    dependencies=[Depends(require_token)],
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _local_last_closes(broker: PaperBroker) -> dict[str, float]:
    """从本地 daily 缓存为当前持仓拉最近 close.

    覆盖到任何持仓代码；缺数据则不放进 dict，broker 自动 cost 兜底。
    """
    out: dict[str, float] = {}
    try:
        positions = broker.get_positions({})
    except Exception:  # noqa: BLE001
        return out
    for code in positions:
        f = PROJECT_ROOT / "data" / "daily" / f"{code}.parquet"
        if not f.exists():
            continue
        try:
            import pandas as pd
            df = pd.read_parquet(f, columns=["date", "close"])
            if not df.empty:
                out[code] = float(df["close"].iloc[-1])
        except Exception:  # noqa: BLE001
            continue
    return out


@router.get("/summary", response_model=Envelope, summary="首页综合数据")
def dashboard_summary(broker: PaperBroker = Depends(get_broker)) -> Envelope:
    """一次返回:

    - account: cash / portfolio_value / daily_pnl / positions_count
    - watchlist_count: 当前 watchlist 标的数（未来用真实数据）
    - last_data_update: 最近一条快照日期
    - system_health: 4 个子系统健康状态
    """
    # 持仓估值用本地最近 close 兜底（避免 cost 兜底导致日盈亏永远为 0）
    prices = _local_last_closes(broker)
    cash = broker.get_cash()
    portfolio_value = broker.get_portfolio_value(prices)
    daily_pnl_pct = broker.get_daily_pnl_pct(prices)
    daily_pnl = portfolio_value * daily_pnl_pct / 100.0
    positions = broker.get_positions(prices)
    snapshots = broker.list_snapshots(limit=1)
    last_snapshot = snapshots[0].date if snapshots else None

    # 简单系统健康判定（Sprint 2 加上真实检测）
    feishu_configured = False
    try:
        from signals.feishu import get_webhook_url

        feishu_configured = bool(get_webhook_url())
    except Exception:  # noqa: BLE001
        pass

    db_path = Path(broker.db_path)
    broker_size_kb = (
        round(db_path.stat().st_size / 1024, 1) if db_path.exists() else 0
    )

    return success(
        {
            "account": {
                "type": "paper",
                "currency": broker.currency,
                "cash": cash,
                "portfolio_value": portfolio_value,
                "positions_value": portfolio_value - cash,
                "daily_pnl": daily_pnl,
                "daily_pnl_pct": daily_pnl_pct,
                "positions_count": len(positions),
                "initial_cash": broker.get_initial_cash(),
            },
            "trades_count": len(broker.list_trades(limit=10_000)),
            "snapshots_count": len(broker.list_snapshots(limit=10_000)),
            "last_snapshot": last_snapshot,
            "system_health": {
                "data": {"status": "ok", "last_update": last_snapshot},
                "broker": {
                    "status": "ok",
                    "db_size_kb": broker_size_kb,
                    "trades_count": len(broker.list_trades(limit=10_000)),
                },
                "feishu": {
                    "status": "ok" if feishu_configured else "warn",
                    "configured": feishu_configured,
                },
                "tasks": {"status": "ok", "last_run": None},
            },
            "ts": datetime.now(tz=timezone.utc).astimezone().isoformat(timespec="seconds"),
        }
    )
