"""``/api/backtest`` —— 单股 / 组合 / 网格.

- 单股 / 组合：同步运行（< 5s）。
- 网格搜索：异步任务（``api.tasks``）+ SSE 进度推送。
"""

from __future__ import annotations

import json
import logging
from typing import Any

import backtrader as bt
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from api.tasks import REGISTRY
from backtest import (
    StockSpec,
    analyze_performance,
    attach_analyzers,
    format_portfolio_report,
    load_backtrader_data,
    run_portfolio_backtest,
)
from backtest.optimizer import grid_search, walk_forward
from strategies.donchian import DonchianBreakout
from strategies.macd import Macd
from strategies.mean_reversion import MeanReversion
from strategies.rsi import RsiReversal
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
    "rsi_reversal": RsiReversal,
    "macd": Macd,
    "donchian": DonchianBreakout,
}


def _filter_strategy_kwargs(
    cls: type[bt.Strategy], raw: dict[str, Any]
) -> dict[str, Any]:
    """只保留 ``cls`` 声明过的 params，过滤掉未知 kwargs.

    必要性：前端切换策略时如果残留上一个策略的参数（如 sma_cross 的 ``fast`` /
    ``slow`` 没清掉就传给 DSL 策略），backtrader Strategy ``__init__`` 会抛
    ``unexpected keyword argument 'fast'``. 在这里统一过滤更稳。``log_enabled``
    是项目所有 Strategy 基类都接受的，单独保留.
    """
    try:
        declared = set(cls.params._getkeys())  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return dict(raw)
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k in declared or k == "log_enabled":
            out[k] = v
    return out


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
    slippage_pct: float = Field(0.0, ge=0, le=0.05)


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
    if body.slippage_pct > 0:
        cerebro.broker.set_slippage_perc(perc=body.slippage_pct)
    feed = load_backtrader_data(
        stock_code=body.code, start_date=start, end_date=end, name=body.code
    )
    cerebro.adddata(feed, name=body.code)
    safe_params = _filter_strategy_kwargs(
        cls, {**body.params, "log_enabled": False}
    )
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

    # 还原逐日 equity 曲线（与 portfolio backtest 共用同一 helper）
    from backtest.metrics import build_equity_series
    equity = build_equity_series(strat, initial_value)

    # 基准对比：同区间"买入并持有"的资金曲线
    baseline_equity, baseline_return_pct = _build_buy_and_hold_baseline(
        body.code, start, end, initial_value, commission=body.commission
    )
    # 沪深 300 大盘基准
    index_equity, index_return_pct = _build_index_baseline(
        start, end, initial_value
    )

    return success(
        {
            "code": body.code,
            "strategy_id": body.strategy_id,
            "params": body.params,
            "report": report.as_dict(),
            "trades": trades,
            "trades_count": len(trades),
            "equity": equity,
            "baseline_equity": baseline_equity,
            "baseline_return_pct": baseline_return_pct,
            "index_equity": index_equity,
            "index_return_pct": index_return_pct,
            "index_symbol": "000300",
        }
    )


def _build_portfolio_baseline(
    specs: list[StockSpec],
    initial_cash: float,
    commission: float,
) -> tuple[list[dict[str, Any]], float]:
    """组合层级 buy-and-hold 基准.

    每只股票按权重分到一桶资金，每桶各自起始日全仓买入持有；按日合并加和。
    """
    if not specs:
        return [], 0.0
    weights = [max(0.0, s.weight) for s in specs]
    total_w = sum(weights)
    if total_w <= 0:
        weights = [1.0] * len(specs)
        total_w = float(len(specs))
    cash_alloc = [initial_cash * (w / total_w) for w in weights]
    # 每只算 buy-and-hold equity
    per_stock_equity: list[list[dict[str, Any]]] = []
    for spec, cash in zip(specs, cash_alloc):
        eq, _ = _build_buy_and_hold_baseline(
            spec.code, spec.start_date, spec.end_date, cash, commission=commission
        )
        if not eq:
            # 数据缺失 → 该桶按现金不动
            eq = []
        per_stock_equity.append(eq)
    # 合并：日期 union + forward fill
    date_set: set[str] = set()
    for lst in per_stock_equity:
        for p in lst:
            date_set.add(p["date"])
    if not date_set:
        return [], 0.0
    sorted_dates = sorted(date_set)
    last_value = list(cash_alloc)
    indexes = [0] * len(per_stock_equity)
    out: list[dict[str, Any]] = []
    for d in sorted_dates:
        for i, lst in enumerate(per_stock_equity):
            j = indexes[i]
            while j < len(lst) and lst[j]["date"] <= d:
                last_value[i] = float(lst[j]["value"])
                j += 1
            indexes[i] = j
        out.append({"date": d, "value": round(sum(last_value), 2)})
    if not out:
        return [], 0.0
    ret = (out[-1]["value"] - initial_cash) / initial_cash * 100.0
    return out, round(ret, 4)


def _build_buy_and_hold_baseline(
    code: str,
    start: str,
    end: str,
    initial_value: float,
    commission: float = 0.00025,
) -> tuple[list[dict[str, Any]], float]:
    """构造"同区间买入并持有"的对比 equity 曲线.

    口径：起始日开盘按当日 close 用 ``initial_value × (1 - commission)`` 全仓买入
    （A 股 100 股粒度近似），剩余现金按 0 计息持有。每日 mark-to-market = 现金 +
    持仓 × 当日 close。终止日终值 → ``baseline_return_pct``。

    数据缺失（本地无 parquet）→ 返回空列表 + 0%。
    """
    from pathlib import Path
    import pandas as pd

    PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
    daily = PROJECT_ROOT / "data" / "daily" / f"{code}.parquet"
    if not daily.exists():
        return [], 0.0
    try:
        df = pd.read_parquet(daily, columns=["date", "close"]).sort_values("date")
        # 区间过滤
        ts_start = pd.to_datetime(start)
        ts_end = pd.to_datetime(end)
        df = df[(df["date"] >= ts_start) & (df["date"] <= ts_end)].reset_index(drop=True)
        if df.empty:
            return [], 0.0
        first_close = float(df["close"].iloc[0])
        if first_close <= 0:
            return [], 0.0
        # 100 股粒度全仓买入
        usable_cash = initial_value * (1 - commission)
        qty = int(usable_cash // (first_close * 100)) * 100
        if qty <= 0:
            return [], 0.0
        cost = qty * first_close * (1 + commission)
        cash_left = initial_value - cost
        out: list[dict[str, Any]] = []
        for _, r in df.iterrows():
            mark_value = cash_left + qty * float(r["close"])
            out.append(
                {
                    "date": pd.Timestamp(r["date"]).strftime("%Y-%m-%d"),
                    "value": round(mark_value, 2),
                }
            )
        if not out:
            return [], 0.0
        ret_pct = (out[-1]["value"] - initial_value) / initial_value * 100.0
        return out, round(ret_pct, 4)
    except Exception:  # noqa: BLE001
        logger.exception("baseline 计算失败 %s", code)
        return [], 0.0


def _strategy_id_for(spec: "StockSpec", default_id: str) -> str:
    """反查 StockSpec 实际使用的策略类对应的 strategy_id；缺省返回 default_id."""
    if spec.strategy_cls is None:
        return default_id
    for sid, cls in _STRATEGY_REGISTRY.items():
        if cls is spec.strategy_cls:
            return sid
    return default_id


def _build_index_baseline(
    start: str,
    end: str,
    initial_value: float,
    symbol: str = "000300",
) -> tuple[list[dict[str, Any]], float | None]:
    """构造沪深 300（或自定义指数）同区间 buy-and-hold 基准。

    远程拉取失败 / 数据缺失 → ``([], None)``，前端用 "—" 显示。
    """
    try:
        from data.index_fetcher import build_index_baseline as _bib

        return _bib(
            initial_value=initial_value,
            start_date=start,
            end_date=end,
            symbol=symbol,
        )
    except Exception:  # noqa: BLE001
        logger.exception("index baseline 计算失败 %s", symbol)
        return [], None


# ---------------------------------------------------------------------- #
# Portfolio
# ---------------------------------------------------------------------- #
class PortfolioStock(BaseModel):
    code: str
    name: str = ""
    start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    weight: float = 1.0
    # 多策略组合：单桶可指定专属策略与参数（缺省 = 沿用顶层 strategy_id/params）
    strategy_id: str | None = None
    params: dict[str, Any] | None = None


class PortfolioRequest(BaseModel):
    strategy_id: str
    params: dict[str, Any] = Field(default_factory=dict)
    stocks: list[PortfolioStock]
    initial_cash: float = Field(300_000.0, gt=0)
    commission: float = Field(0.00025, ge=0, le=1)
    slippage_pct: float = Field(0.0, ge=0, le=0.05)


@router.post(
    "/portfolio",
    response_model=Envelope,
    summary="组合回测（多只标的，可逐桶指定策略 / 参数）",
)
def backtest_portfolio(body: PortfolioRequest) -> Envelope:
    cls = _STRATEGY_REGISTRY.get(body.strategy_id)
    if cls is None:
        raise APIError(
            f"未知策略 {body.strategy_id}",
            code=Code.BAD_REQUEST,
        )

    specs: list[StockSpec] = []
    for s in body.stocks:
        per_stock_cls: type[bt.Strategy] | None = None
        if s.strategy_id:
            per_stock_cls = _STRATEGY_REGISTRY.get(s.strategy_id)
            if per_stock_cls is None:
                raise APIError(
                    f"未知策略 {s.strategy_id}（{s.code}）",
                    code=Code.BAD_REQUEST,
                )
        per_stock_params = (
            _filter_strategy_kwargs(
                per_stock_cls or cls,
                {**s.params, "log_enabled": False},
            )
            if s.params is not None
            else None
        )
        specs.append(
            StockSpec(
                code=s.code,
                name=s.name,
                start_date=s.start_date.replace("-", ""),
                end_date=s.end_date.replace("-", ""),
                weight=s.weight,
                strategy_cls=per_stock_cls,
                strategy_params=per_stock_params,
            )
        )
    safe_params = _filter_strategy_kwargs(
        cls, {**body.params, "log_enabled": False}
    )
    report = run_portfolio_backtest(
        strategy_cls=cls,
        stocks=specs,
        initial_cash=body.initial_cash,
        commission=body.commission,
        strategy_params=safe_params,
        slippage_pct=body.slippage_pct,
    )
    # 组合 buy-and-hold 基准：每只股票分配资金各自 buy-and-hold，再合并
    baseline_equity, baseline_return = _build_portfolio_baseline(
        specs, body.initial_cash, body.commission
    )
    # 沪深 300 大盘基准（取所有股票区间的并集近似）
    pf_start = min(s.start_date for s in specs) if specs else ""
    pf_end = max(s.end_date for s in specs) if specs else ""
    index_equity, index_return = _build_index_baseline(
        pf_start, pf_end, body.initial_cash
    )

    return success(
        {
            "initial_cash": report.initial_cash,
            "final_value": report.final_value,
            "total_return_pct": report.total_return_pct,
            # 新版"真"组合指标（基于组合 daily 净值序列）
            "portfolio_max_drawdown_pct": report.portfolio_max_drawdown_pct,
            "portfolio_sharpe": report.portfolio_sharpe,
            "portfolio_sortino": report.portfolio_sortino,
            "portfolio_volatility_pct": report.portfolio_volatility_pct,
            # 旧字段保留为别名（前端迁移期间双读）
            "weighted_max_drawdown_pct": report.portfolio_max_drawdown_pct,
            "weighted_sharpe": report.portfolio_sharpe,
            "total_trades": report.total_trades,
            "baseline_equity": baseline_equity,
            "baseline_return_pct": baseline_return,
            "index_equity": index_equity,
            "index_return_pct": index_return,
            "index_symbol": "000300",
            "stocks": [
                {
                    "code": r.spec.code,
                    "name": r.spec.name,
                    "weight": r.spec.weight,
                    "allocated_cash": r.allocated_cash,
                    "final_value": r.final_value,
                    "return_pct": r.return_pct,
                    "report": r.report.as_dict(),
                    # 实际生效的策略 id（多策略组合时各桶可能不同）
                    "strategy_id": _strategy_id_for(r.spec, body.strategy_id),
                }
                for r in report.stocks
            ],
            "skipped": [
                {
                    "code": s.code,
                    "name": s.name,
                    "allocated_cash": s.allocated_cash,
                    "min_required": s.min_required,
                    "reason": s.reason,
                }
                for s in report.skipped
            ],
            "equity": list(report.equity),
            "rendered": format_portfolio_report(report),
        }
    )


# ---------------------------------------------------------------------- #
# Optimize（网格搜索 · 异步）
# ---------------------------------------------------------------------- #
class OptimizeRequest(BaseModel):
    code: str = Field(..., min_length=1)
    start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    strategy_id: str = Field(..., min_length=1)
    param_grid: dict[str, list[Any]] = Field(
        ..., description="例如 {\"fast\":[3,5,8],\"slow\":[15,20,30]}"
    )
    metric: str = Field("sharpe_ratio")
    initial_cash: float = Field(100_000.0, gt=0)
    commission: float = Field(0.00025, ge=0, le=1)
    slippage_pct: float = Field(0.0, ge=0, le=0.05)


@router.post(
    "/optimize",
    response_model=Envelope,
    summary="异步触发网格搜索；返回 task_id，监听 SSE 拿进度",
)
def optimize_async(body: OptimizeRequest) -> Envelope:
    cls = _STRATEGY_REGISTRY.get(body.strategy_id)
    if cls is None:
        raise APIError(
            f"未知策略 {body.strategy_id}", code=Code.BAD_REQUEST
        )
    if not body.param_grid:
        raise APIError("参数网格为空", code=Code.BAD_REQUEST)
    # 估算组合数（前端可读，限保护防爆）
    total = 1
    for vs in body.param_grid.values():
        total *= max(1, len(vs))
    if total > 500:
        raise APIError(
            f"组合数 {total} 超过 500 上限，请缩小网格", code=Code.BAD_REQUEST
        )

    start = body.start_date.replace("-", "")
    end = body.end_date.replace("-", "")

    def target(update):
        update("progress", {"current": 0, "total": total, "phase": "init"})

        def progress_cb(
            current: int,
            grand_total: int,
            params: dict[str, Any],
            trial: Any,
        ) -> None:
            payload = {
                "current": current,
                "total": grand_total,
                "phase": "running",
                "params": params,
            }
            if trial is not None:
                payload["trial"] = {
                    "params": trial.params,
                    "report": trial.report.as_dict(),
                }
            update("progress", payload)

        result = grid_search(
            strategy_cls=cls,
            stock_code=body.code,
            start_date=start,
            end_date=end,
            param_grid=body.param_grid,
            metric=body.metric,
            initial_cash=body.initial_cash,
            commission=body.commission,
            progress_cb=progress_cb,
            slippage_pct=body.slippage_pct,
        )
        # 序列化输出
        return {
            "metric": result.metric,
            "stock_code": result.stock_code,
            "start_date": result.start_date,
            "end_date": result.end_date,
            "best": {
                "params": result.best.params,
                "report": result.best.report.as_dict(),
            },
            "trials": [
                {"params": t.params, "report": t.report.as_dict()}
                for t in result.trials
            ],
        }

    task_id = REGISTRY.submit(kind="backtest.optimize", target=target)
    return success({"task_id": task_id, "kind": "backtest.optimize", "total": total})


@router.get(
    "/optimize/{task_id}/events",
    summary="SSE：订阅网格搜索进度",
)
def optimize_events(task_id: str):
    def stream():
        for ev in REGISTRY.subscribe(task_id):
            yield f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/optimize/{task_id}",
    response_model=Envelope,
    summary="网格搜索任务状态快照",
)
def optimize_status(task_id: str) -> Envelope:
    task = REGISTRY.get(task_id)
    if task is None:
        return success({"status": "not_found"})
    return success(task.as_dict())


# ---------------------------------------------------------------------- #
# Walk-Forward 验证
# ---------------------------------------------------------------------- #
class WalkForwardRequest(BaseModel):
    code: str = Field(..., min_length=1)
    start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    strategy_id: str = Field(..., min_length=1)
    param_grid: dict[str, list[Any]]
    train_days: int = Field(180, ge=20, le=720)
    test_days: int = Field(60, ge=10, le=360)
    step_days: int | None = Field(None, ge=10, le=360)
    metric: str = Field("sharpe_ratio")
    initial_cash: float = Field(100_000.0, gt=0)
    commission: float = Field(0.00025, ge=0, le=1)
    slippage_pct: float = Field(0.0, ge=0, le=0.05)
    # Sprint 18 P0-6
    embargo_days: int = Field(
        0, ge=0, le=60,
        description="训练结束日 + embargo_days 才开始测试，避免 lookback 泄漏",
    )
    mode: str = Field(
        "rolling",
        pattern=r"^(rolling|anchored)$",
        description="rolling=训练窗口固定大小往前滚；anchored=训练起点固定、终点往后推",
    )


@router.post(
    "/walk_forward",
    response_model=Envelope,
    summary="Walk-Forward 验证：滚动训练期选参，OOS 测试期前向回测",
)
def walk_forward_endpoint(body: WalkForwardRequest) -> Envelope:
    cls = _STRATEGY_REGISTRY.get(body.strategy_id)
    if cls is None:
        raise APIError(f"未知策略 {body.strategy_id}", code=Code.BAD_REQUEST)
    if not body.param_grid:
        raise APIError("参数网格为空", code=Code.BAD_REQUEST)
    # 简单防爆：组合数 × 滑动窗口估算
    combo_n = 1
    for vs in body.param_grid.values():
        combo_n *= max(1, len(vs))
    if combo_n > 200:
        raise APIError(
            f"参数组合 {combo_n} 超过 200 上限（walk-forward 跑多次会很慢），"
            "请缩小网格",
            code=Code.BAD_REQUEST,
        )

    start = body.start_date.replace("-", "")
    end = body.end_date.replace("-", "")

    try:
        result = walk_forward(
            strategy_cls=cls,
            stock_code=body.code,
            start_date=start,
            end_date=end,
            param_grid=body.param_grid,
            train_days=body.train_days,
            test_days=body.test_days,
            step_days=body.step_days,
            metric=body.metric,
            initial_cash=body.initial_cash,
            commission=body.commission,
            slippage_pct=body.slippage_pct,
            embargo_days=body.embargo_days,
            mode=body.mode,
        )
    except ValueError as exc:
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc

    return success(
        {
            "stock_code": result.stock_code,
            "metric": result.metric,
            "mode": result.mode,
            "embargo_days": result.embargo_days,
            "avg_test_metric": result.avg_test_metric,
            "avg_test_return_pct": result.avg_test_return_pct,
            "avg_test_max_drawdown_pct": result.avg_test_max_drawdown_pct,
            "stable": result.stable,
            # Sprint 18 P0-6 IS vs OOS 衰减分析
            "in_sample_avg_metric": result.in_sample_avg_metric,
            "out_sample_avg_metric": result.out_sample_avg_metric,
            "consistency": result.consistency,  # OOS 正收益窗口比例 (0~1)
            "decay": result.decay,              # OOS - IS 差距（负值=过拟合迹象）
            "windows": [
                {
                    "train_start": w.train_start,
                    "train_end": w.train_end,
                    "test_start": w.test_start,
                    "test_end": w.test_end,
                    "best_params": w.best_params,
                    "train_metric": w.train_metric,
                    "test_metric": w.test_metric(result.metric),
                    "test_return_pct": w.test_report.total_return_pct,
                    "test_max_drawdown_pct": w.test_report.max_drawdown_pct,
                    "test_total_trades": w.test_report.total_trades,
                }
                for w in result.windows
            ],
        }
    )


# ---------------------------------------------------------------------- #
# Watchlist Sweep — watchlist × 单策略一次跑完
# ---------------------------------------------------------------------- #
class SweepRequest(BaseModel):
    """Watchlist sweep 请求体."""

    start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    strategy_id: str = Field(..., min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    initial_cash: float = Field(100_000.0, gt=0)
    commission: float = Field(0.00025, ge=0, le=1)
    slippage_pct: float = Field(0.0, ge=0, le=0.05)


@router.post(
    "/sweep",
    response_model=Envelope,
    summary="Watchlist × 单策略 sweep — 每只股票各跑一次单股回测，统一返回排序表",
)
def watchlist_sweep(body: SweepRequest) -> Envelope:
    """对当前 watchlist 全量逐只跑单股回测，返回每只的关键指标 + buy-and-hold 基准.

    交易员典型用法：周末选股 — 一键看 watchlist 里哪些股票跟当前策略匹配。
    """
    from api.routers.market import _read_watchlist
    cls = _STRATEGY_REGISTRY.get(body.strategy_id)
    if cls is None:
        raise APIError(f"未知策略 {body.strategy_id}", code=Code.BAD_REQUEST)
    watchlist = _read_watchlist()
    if not watchlist:
        return success({"items": [], "total": 0, "note": "watchlist 为空"})

    start = body.start_date.replace("-", "")
    end = body.end_date.replace("-", "")
    safe_params = _filter_strategy_kwargs(
        cls, {**body.params, "log_enabled": False}
    )

    items: list[dict[str, Any]] = []
    for w in watchlist:
        code = w["code"]
        name = w.get("name", "")
        try:
            cerebro = bt.Cerebro()
            cerebro.broker.setcash(body.initial_cash)
            cerebro.broker.setcommission(commission=body.commission)
            if body.slippage_pct > 0:
                cerebro.broker.set_slippage_perc(perc=body.slippage_pct)
            feed = load_backtrader_data(
                stock_code=code, start_date=start, end_date=end, name=code
            )
            cerebro.adddata(feed, name=code)
            cerebro.addstrategy(cls, **safe_params)
            attach_analyzers(cerebro)
            results = cerebro.run()
            final_value = cerebro.broker.getvalue()
            report = analyze_performance(
                strategy=results[0],
                initial_cash=body.initial_cash,
                final_value=final_value,
            )
            # buy-and-hold 基准
            _, baseline_ret = _build_buy_and_hold_baseline(
                code, start, end, body.initial_cash, commission=body.commission
            )
            items.append({
                "code": code,
                "name": name,
                "report": report.as_dict(),
                "baseline_return_pct": baseline_ret,
                "alpha_pct": report.total_return_pct - baseline_ret,
                "ok": True,
            })
        except Exception as exc:  # noqa: BLE001
            logger.warning("sweep %s 失败: %s", code, exc)
            items.append({
                "code": code,
                "name": name,
                "ok": False,
                "error": str(exc),
            })

    return success({
        "items": items,
        "total": len(items),
        "strategy_id": body.strategy_id,
        "start_date": body.start_date,
        "end_date": body.end_date,
    })
