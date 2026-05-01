"""``/api/account`` —— PaperBroker 账户综合接口.

第一个真实业务端点，验证完整链路：依赖注入 + Pydantic 序列化 + 信封封装。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.auth import require_token
from api.deps import get_broker
from api.envelope import Envelope, success
from broker import PaperBroker

router = APIRouter(
    prefix="/api/account",
    tags=["account"],
    dependencies=[Depends(require_token)],
)


def _broker_summary(broker: PaperBroker, prices: dict[str, float] | None = None) -> dict:
    prices = prices or {}
    cash = broker.get_cash()
    portfolio_value = broker.get_portfolio_value(prices)
    daily_pnl_pct = broker.get_daily_pnl_pct(prices)
    daily_pnl = portfolio_value * daily_pnl_pct / 100.0
    positions = broker.get_positions(prices)
    return {
        "type": "paper",
        "currency": broker.currency,
        "cash": cash,
        "portfolio_value": portfolio_value,
        "positions_value": portfolio_value - cash,
        "daily_pnl": daily_pnl,
        "daily_pnl_pct": daily_pnl_pct,
        "positions_count": len(positions),
        "initial_cash": broker.get_initial_cash(),
    }


@router.get("", response_model=Envelope, summary="账户综合信息")
def get_account(broker: PaperBroker = Depends(get_broker)) -> Envelope:
    """返回净值 / 现金 / 当日盈亏 / 持仓数 等综合信息."""
    return success(_broker_summary(broker))


@router.get("/positions", response_model=Envelope, summary="持仓列表")
def list_positions(broker: PaperBroker = Depends(get_broker)) -> Envelope:
    """返回当前所有持仓（按 cost 估值，prices 暂不接入行情）."""
    positions = broker.get_positions({})
    items = [
        {
            "code": p.code,
            "name": p.name,
            "qty": p.qty,
            "cost": p.cost,
            "market_value": p.market_value,
            "market": p.market,
            "currency": p.currency,
        }
        for p in positions.values()
    ]
    return success({"items": items, "total": len(items)})


@router.get("/trades", response_model=Envelope, summary="成交流水")
def list_trades(
    limit: int = Query(50, ge=1, le=500),
    broker: PaperBroker = Depends(get_broker),
) -> Envelope:
    """返回最近 ``limit`` 条成交，按 id 倒序."""
    trades = broker.list_trades(limit=limit)
    items = [
        {
            "id": t.id,
            "code": t.code,
            "name": t.name,
            "side": t.side,
            "price": t.price,
            "qty": t.qty,
            "commission": t.commission,
            "cash_delta": t.cash_delta,
            "note": t.note,
            "submitted_at": t.submitted_at.isoformat(),
            "market": t.market,
            "currency": t.currency,
        }
        for t in trades
    ]
    return success({"items": items, "total": len(items)})


@router.get("/snapshots", response_model=Envelope, summary="净值快照")
def list_snapshots(
    limit: int = Query(60, ge=1, le=365),
    broker: PaperBroker = Depends(get_broker),
) -> Envelope:
    """返回最近 ``limit`` 个交易日的账户净值快照（按日期倒序）."""
    snapshots = broker.list_snapshots(limit=limit)
    items = [
        {
            "date": s.date,
            "portfolio_value": s.portfolio_value,
            "cash": s.cash,
            "positions_value": s.positions_value,
            "currency": s.currency,
        }
        for s in snapshots
    ]
    return success({"items": items, "total": len(items)})
