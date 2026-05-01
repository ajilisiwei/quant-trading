"""``/api/account`` —— PaperBroker 账户综合接口.

第一个真实业务端点，验证完整链路：依赖注入 + Pydantic 序列化 + 信封封装。
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.auth import require_token
from api.deps import get_broker
from api.envelope import Envelope, success
from api.errors import APIError, Code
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
def list_positions(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    broker: PaperBroker = Depends(get_broker),
) -> Envelope:
    """返回当前所有持仓（cost 估值；name 缺失时用全市场名册兜底）."""
    from data.stock_names import get_name_map

    name_map = get_name_map()
    positions = broker.get_positions({})
    all_items = [
        {
            "code": p.code,
            "name": p.name or name_map.get(p.code) or "",
            "qty": p.qty,
            "available_qty": getattr(p, "available_qty", p.qty),
            "cost": p.cost,
            "market_value": p.market_value,
            "market": p.market,
            "currency": p.currency,
        }
        for p in positions.values()
    ]
    total = len(all_items)
    page = all_items[offset : offset + limit]
    return success({"items": page, "total": total, "limit": limit, "offset": offset})


@router.get("/trades", response_model=Envelope, summary="成交流水")
def list_trades(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    broker: PaperBroker = Depends(get_broker),
) -> Envelope:
    """成交流水分页（按 id 倒序）。``total`` 来自全表 count."""
    trades = broker.list_trades(limit=limit, offset=offset)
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
    total = broker.count_trades()
    return success({"items": items, "total": total, "limit": limit, "offset": offset})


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


# ---------------------------------------------------------------------- #
# POST /api/account/manual_order
# ---------------------------------------------------------------------- #
class ManualOrderRequest(BaseModel):
    """手动模拟下单请求体."""

    code: str = Field(..., min_length=1, max_length=32, description="股票代码 / 加密交易对")
    name: str = Field("", max_length=64, description="标的名称（仅展示）")
    side: Literal["BUY", "SELL"]
    price: float = Field(..., gt=0, description="成交价")
    qty: float = Field(..., gt=0, description="数量；A 股整股 / 加密浮点")
    note: str = Field("", max_length=128, description="备注")
    market: str = Field("ASHARE", min_length=1, max_length=32)
    currency: str = Field("RMB", min_length=1, max_length=8)


def _try_lookup_prev_close(code: str, market: str) -> float | None:
    """从本地 daily 缓存找最近一根 close 作为 prev_close.

    用于 A 股涨跌停校验。失败 / 非 A 股 / 缺数据时返回 None（不强制校验）。
    """
    if market.upper() != "ASHARE":
        return None
    from pathlib import Path
    PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
    daily = PROJECT_ROOT / "data" / "daily" / f"{code}.parquet"
    if not daily.exists():
        return None
    try:
        import pandas as pd
        df = pd.read_parquet(daily, columns=["date", "close"])
        if df.empty:
            return None
        return float(df["close"].iloc[-1])
    except Exception:  # noqa: BLE001
        return None


@router.post(
    "/manual_order",
    response_model=Envelope,
    summary="手动模拟下单（走风控）",
    description=(
        "在 PaperBroker 上立即按 ``price`` 成交。\n\n"
        "**风控**：与扫描信号同样走 ``risk.filter_signals`` —— 黑名单 / 日亏损"
        "熔断 / 单股仓位上限命中时返回 422 + 风控原因。\n\n"
        "现金不足 / 持仓不足 / 参数非法同样返回 422。"
    ),
)
def manual_order(
    body: ManualOrderRequest,
    broker: PaperBroker = Depends(get_broker),
) -> Envelope:
    # 1) 先走风控（与扫描信号同一套规则）
    from risk import filter_signals, load_risk_rules

    rules = load_risk_rules()
    # 把订单包装成 signal 形态以复用 filter_signals
    fake_signal = {
        "type": body.side,
        "code": body.code,
        "name": body.name,
        "price": body.price,
    }
    # 用当前价作为 prices 上下文；如果 broker 没该 code 的持仓，prices 不影响估值
    prices = {body.code: body.price}
    risk_ctx = broker.get_risk_context(prices)
    passed, blocked = filter_signals([fake_signal], context=risk_ctx, rules=rules)
    if blocked:
        b = blocked[0]
        raise APIError(
            f"风控拦截：{b.get('risk_reason')}",
            code=Code.RISK_BLOCKED,
            details={
                "risk_rule": b.get("risk_rule"),
                "risk_reason": b.get("risk_reason"),
                "side": body.side,
                "code": body.code,
            },
        )

    # 2) 自动检测 prev_close（用于涨跌停校验）
    prev_close = _try_lookup_prev_close(body.code, body.market.upper())

    # 3) 风控通过 → 真正下单（A 股市场默认启用 T+1 / 涨跌停 / 100 股粒度）
    trade = broker.submit_order(
        code=body.code,
        name=body.name,
        side=body.side,
        price=body.price,
        qty=body.qty,
        note=body.note,
        market=body.market.upper(),
        currency=body.currency.upper(),
        prev_close=prev_close,
    )
    return success(
        {
            "id": trade.id,
            "code": trade.code,
            "name": trade.name,
            "side": trade.side,
            "price": trade.price,
            "qty": trade.qty,
            "commission": trade.commission,
            "cash_delta": trade.cash_delta,
            "note": trade.note,
            "submitted_at": trade.submitted_at.isoformat(),
            "market": trade.market,
            "currency": trade.currency,
        }
    )


# ---------------------------------------------------------------------- #
# POST /api/account/snapshot
# ---------------------------------------------------------------------- #
class TakeSnapshotRequest(BaseModel):
    """主动写入一份快照."""

    date: str | None = Field(None, description="YYYY-MM-DD；缺省则用今天")
    prices: dict[str, float] = Field(
        default_factory=dict,
        description="{code: last_close}；缺失时持仓估值用成本兜底",
    )


@router.post(
    "/snapshot",
    response_model=Envelope,
    summary="立即写入净值快照",
)
def take_snapshot(
    body: TakeSnapshotRequest | None = None,
    broker: PaperBroker = Depends(get_broker),
) -> Envelope:
    payload = body or TakeSnapshotRequest()
    snap = broker.take_snapshot(prices=payload.prices, date=payload.date)
    return success(
        {
            "date": snap.date,
            "portfolio_value": snap.portfolio_value,
            "cash": snap.cash,
            "positions_value": snap.positions_value,
            "currency": snap.currency,
        }
    )
