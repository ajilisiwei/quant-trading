"""``/api/backtest`` —— 单股 / 组合回测（同步）.

Sprint 1 简化：单股 / 组合都同步运行（< 5s 内可返回）。
Sprint 2 计划：网格搜索异步任务 + SSE 进度。
"""

from __future__ import annotations

import logging
from typing import Any

import backtrader as bt
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from backtest import (
    StockSpec,
    analyze_performance,
    attach_analyzers,
    format_portfolio_report,
    load_backtrader_data,
    run_portfolio_backtest,
)
from strategies.mean_reversion import MeanReversion
from strategies.sma_cross import SmaCross

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/backtest",
    tags=["backtest"],
    dependencies=[Depends(require_token)],
)


_STRATEGY_REGISTRY: dict[str, type[bt.Strategy]] = {
    "sma_cross": SmaCross,
    "mean_reversion": MeanReversion,
}


# ---------------------------------------------------------------------- #
# Single
# ---------------------------------------------------------------------- #
class SingleBacktestRequest(BaseModel):
    code: str = Field(..., min_length=1)
    start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    strategy_id: str = Field(..., min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    initial_cash: float = Field(100_000.0, gt=0)
    commission: float = Field(0.00025, ge=0, le=1)


class _TradeRecorder(bt.Analyzer):
    def __init__(self) -> None:
        self.trades: list[dict[str, Any]] = []

    def notify_order(self, order: bt.Order) -> None:
        if order.status != order.Completed:
            return
        side = "BUY" if order.isbuy() else "SELL"
        dt = bt.num2date(order.executed.dt).strftime("%Y-%m-%d")
        self.trades.append(
            {
                "date": dt,
                "side": side,
                "price": float(order.executed.price),
                "size": int(abs(order.executed.size)),
                "commission": float(order.executed.comm),
            }
        )

    def get_analysis(self) -> list[dict[str, Any]]:
        return list(self.trades)


@router.post("/single", response_model=Envelope, summary="单股回测")
def backtest_single(body: SingleBacktestRequest) -> Envelope:
    cls = _STRATEGY_REGISTRY.get(body.strategy_id)
    if cls is None:
        raise APIError(
            f"未知策略 {body.strategy_id}",
            code=Code.BAD_REQUEST,
        )

    start = body.start_date.replace("-", "")
    end = body.end_date.replace("-", "")

    cerebro = bt.Cerebro()
    cerebro.broker.setcash(body.initial_cash)
    cerebro.broker.setcommission(commission=body.commission)
    feed = load_backtrader_data(
        stock_code=body.code, start_date=start, end_date=end, name=body.code
    )
    cerebro.adddata(feed, name=body.code)
    safe_params = {**body.params, "log_enabled": False}
    cerebro.addstrategy(cls, **safe_params)
    attach_analyzers(cerebro)
    cerebro.addanalyzer(_TradeRecorder, _name="trade_recorder")

    initial_value = cerebro.broker.getvalue()
    results = cerebro.run()
    final_value = cerebro.broker.getvalue()

    strat = results[0]
    report = analyze_performance(
        strategy=strat,
        initial_cash=initial_value,
        final_value=final_value,
    )
    trades = strat.analyzers.trade_recorder.get_analysis()

    # 还原逐日 equity 曲线（基于 TimeReturn analyzer 的逐日 returns 累乘）
    equity = _build_equity_series(strat, initial_value)

    return success(
        {
            "code": body.code,
            "strategy_id": body.strategy_id,
            "params": body.params,
            "report": report.as_dict(),
            "trades": trades,
            "trades_count": len(trades),
            "equity": equity,
        }
    )


def _build_equity_series(
    strategy: bt.Strategy, initial_value: float
) -> list[dict[str, Any]]:
    """从 TimeReturn analyzer 还原逐日净值序列。

    返回 ``[{date, value}, ...]``。失败时返回空列表，前端按缺失处理。
    """
    try:
        analysis = strategy.analyzers.time_return.get_analysis()
    except (AttributeError, KeyError):
        return []
    out: list[dict[str, Any]] = []
    value = float(initial_value)
    for dt_key in sorted(analysis.keys()):
        ret = float(analysis[dt_key])
        value = value * (1.0 + ret)
        out.append(
            {
                "date": dt_key.strftime("%Y-%m-%d") if hasattr(dt_key, "strftime") else str(dt_key),
                "value": round(value, 2),
            }
        )
    return out


# ---------------------------------------------------------------------- #
# Portfolio
# ---------------------------------------------------------------------- #
class PortfolioStock(BaseModel):
    code: str
    name: str = ""
    start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    weight: float = 1.0


class PortfolioRequest(BaseModel):
    strategy_id: str
    params: dict[str, Any] = Field(default_factory=dict)
    stocks: list[PortfolioStock]
    initial_cash: float = Field(300_000.0, gt=0)
    commission: float = Field(0.00025, ge=0, le=1)


@router.post(
    "/portfolio", response_model=Envelope, summary="组合回测（多只标的同策略）"
)
def backtest_portfolio(body: PortfolioRequest) -> Envelope:
    cls = _STRATEGY_REGISTRY.get(body.strategy_id)
    if cls is None:
        raise APIError(
            f"未知策略 {body.strategy_id}",
            code=Code.BAD_REQUEST,
        )

    specs = [
        StockSpec(
            code=s.code,
            name=s.name,
            start_date=s.start_date.replace("-", ""),
            end_date=s.end_date.replace("-", ""),
            weight=s.weight,
        )
        for s in body.stocks
    ]
    safe_params = {**body.params, "log_enabled": False}
    report = run_portfolio_backtest(
        strategy_cls=cls,
        stocks=specs,
        initial_cash=body.initial_cash,
        commission=body.commission,
        strategy_params=safe_params,
    )
    return success(
        {
            "initial_cash": report.initial_cash,
            "final_value": report.final_value,
            "total_return_pct": report.total_return_pct,
            "weighted_max_drawdown_pct": report.weighted_max_drawdown_pct,
            "weighted_sharpe": report.weighted_sharpe,
            "total_trades": report.total_trades,
            "stocks": [
                {
                    "code": r.spec.code,
                    "name": r.spec.name,
                    "weight": r.spec.weight,
                    "allocated_cash": r.allocated_cash,
                    "final_value": r.final_value,
                    "return_pct": r.return_pct,
                    "report": r.report.as_dict(),
                }
                for r in report.stocks
            ],
            "rendered": format_portfolio_report(report),
        }
    )
