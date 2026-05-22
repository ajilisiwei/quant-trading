"""``/api/accounts`` —— 多账户管理（在 :class:`AccountManager` 之上的 HTTP 层）.

设计要点：
- 通过 :func:`broker.accounts.get_default_manager` 拿全局单例；测试时用
  ``monkeypatch`` 替换 ``broker.accounts._DEFAULT`` 即可隔离。
- 错误统一走 :class:`APIError` + :class:`Code`；``AccountNotFound`` → 404，
  ``AccountError`` → 422。
- 所有响应通过 :func:`api.envelope.success` 包装；DELETE 也返回信封。
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Iterable

import pandas as pd
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code
from broker.accounts import (
    AccountError,
    AccountManager,
    AccountNotFound,
    AccountSpec,
    get_default_manager,
)

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DAILY_DIR = PROJECT_ROOT / "data" / "daily"
INTRADAY_5MIN_DIR = PROJECT_ROOT / "data" / "intraday" / "5min"

# 并发拉 realtime 价的线程数；持仓 10 只时 ~5 倍提速。
_REALTIME_MAX_WORKERS = 5
# 整体超时（秒）：超过则放弃未返回的代码，走 intraday/daily 兜底。
_REALTIME_TOTAL_TIMEOUT_SEC = 8.0


def _latest_prices(
    codes: Iterable[str],
) -> tuple[dict[str, float], dict[str, str]]:
    """对持仓代码逐一返回『最新可用价』+ 数据来源.

    优先级（高 → 低）：
    1. ``realtime``  —— 新浪 1min 接口（含 15:00 集合竞价，30s 缓存）
    2. ``intraday``  —— 本地 5min parquet 当日最后一根（盘中 / akshare 不通）
    3. ``daily``     —— 本地 daily parquet 最近一根（盘后或更早）

    返回 ``(prices, sources)``：
    - ``prices``: ``{code: float}``，缺失的代码不入字典 → broker 用 ``avg_cost`` 兜底
    - ``sources``: ``{code: "realtime"|"intraday"|"daily"}``，便于前端提示
    """
    from utils.clock import today as clock_today
    from data.fetcher import fetch_realtime_close

    out: dict[str, float] = {}
    src: dict[str, str] = {}
    today = clock_today()
    code_list = list(codes)
    if not code_list:
        return out, src

    # 1) 并发拉 realtime（新浪 1min 末根，30s 缓存）。
    #    每只 0.5-2s，串行下持仓 10 只就 5-20s；线程池 5 并发可压到 1-4s。
    realtime_prices: dict[str, float] = {}
    workers = min(_REALTIME_MAX_WORKERS, len(code_list))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(fetch_realtime_close, c): c for c in code_list
        }
        try:
            for fut in as_completed(future_map, timeout=_REALTIME_TOTAL_TIMEOUT_SEC):
                code = future_map[fut]
                try:
                    rt = fut.result()
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "latest_prices realtime %s 跳过: %s", code, exc
                    )
                    continue
                if rt is not None and rt > 0:
                    realtime_prices[code] = float(rt)
        except TimeoutError:
            # 整体超时：未返回的 future 取消，剩下的代码走 intraday/daily 兜底
            done_codes = {future_map[f] for f in future_map if f.done()}
            missing = [c for c in code_list if c not in done_codes]
            logger.warning(
                "latest_prices realtime 整体超时 %.1fs，%d 只走兜底: %s",
                _REALTIME_TOTAL_TIMEOUT_SEC, len(missing), missing[:5],
            )
            for f in future_map:
                if not f.done():
                    f.cancel()

    for code in code_list:
        rt = realtime_prices.get(code)
        if rt is not None and rt > 0:
            out[code] = rt
            src[code] = "realtime"
            continue

        # 2) intraday 今日最新（同步本地文件，无需并发）
        intra_path = INTRADAY_5MIN_DIR / f"{code}.parquet"
        if intra_path.exists():
            try:
                df = pd.read_parquet(intra_path, columns=["date", "close"])
                if not df.empty:
                    df["_d"] = pd.to_datetime(df["date"], errors="coerce")
                    today_df = df[df["_d"].dt.date == today]
                    if not today_df.empty:
                        out[code] = float(today_df["close"].iloc[-1])
                        src[code] = "intraday"
                        continue
            except Exception as exc:  # noqa: BLE001
                logger.debug("latest_prices intraday %s 跳过: %s", code, exc)

        # 3) daily 最近一根
        daily_path = DAILY_DIR / f"{code}.parquet"
        if daily_path.exists():
            try:
                df = pd.read_parquet(daily_path, columns=["date", "close"])
                if not df.empty:
                    df = df.sort_values("date")
                    out[code] = float(df["close"].iloc[-1])
                    src[code] = "daily"
            except Exception as exc:  # noqa: BLE001
                logger.debug("latest_prices daily %s 跳过: %s", code, exc)
    return out, src


router = APIRouter(
    prefix="/api/accounts",
    tags=["accounts"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# Pydantic 请求体
# ---------------------------------------------------------------------- #
class CreateAccountRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    initial_cash: float = Field(..., ge=0)
    commission: float | None = Field(None, ge=0.0, le=1.0)
    strategy_id: str = Field("", max_length=64)
    description: str = Field("", max_length=256)


class PatchAccountRequest(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=64)
    strategy_id: str | None = Field(None, max_length=64)
    description: str | None = Field(None, max_length=256)


# ---------------------------------------------------------------------- #
# 内部辅助
# ---------------------------------------------------------------------- #
def _spec_to_dict(spec: AccountSpec) -> dict[str, Any]:
    return {
        "id": spec.id,
        "name": spec.name,
        "initial_cash": spec.initial_cash,
        "commission": spec.commission,
        "strategy_id": spec.strategy_id,
        "description": spec.description,
        "archived": spec.archived,
        "created_at": spec.created_at,
        "updated_at": spec.updated_at,
    }


def _manager() -> AccountManager:
    """间接获取，方便测试通过 monkeypatch 注入隔离 manager."""
    return get_default_manager()


def _compute_daily_pnl_pct(
    *,
    broker,
    holding_codes: list[str],
    prices: dict[str, float],
    cash: float,
) -> float:
    """当日盈亏比例 —— 按持仓逐只用 sina 实时 quote 的 prev_close 精算.

    公式::

        daily_change = Σ (current - prev_close) × qty  （所有命中 quote 的持仓）
        baseline     = cash + Σ (prev_close × qty)     （昨日收盘净值）
        pct          = daily_change / baseline × 100

    - 一只持仓拿不到 quote → 单只跳过（不计入 change 也不计入 baseline 持仓段）
    - 全部持仓都拿不到 quote → fallback 到 broker.get_daily_pnl_pct
    - 无持仓 → 0.0
    """
    if not holding_codes:
        return 0.0

    from data.fetcher import fetch_realtime_quote

    positions_map = broker.get_positions({})
    quotes_hit = 0
    change_total = 0.0
    baseline_pos_total = 0.0
    for code in holding_codes:
        pos = positions_map.get(code)
        if pos is None or pos.qty <= 0:
            continue
        quote = fetch_realtime_quote(code)
        if quote is None:
            continue
        prev_close = quote["prev_close"]
        # 当前价：优先用 prices 字典里已有的（来自 _latest_prices 主流程），
        # 命中 quote 的当然也可以用 quote["current"]，两者通常一致.
        current = prices.get(code) or quote["current"]
        change_total += (current - prev_close) * pos.qty
        baseline_pos_total += prev_close * pos.qty
        quotes_hit += 1

    if quotes_hit == 0:
        # 全部拿不到 quote → 回退老路径
        return broker.get_daily_pnl_pct(prices)

    baseline = cash + baseline_pos_total
    if baseline <= 0:
        return 0.0
    return round(change_total / baseline * 100.0, 4)


def _compute_metrics(
    broker, *, live_value: float | None = None
) -> dict[str, float]:
    """从 daily_snapshots + 实时净值推算累计收益与最大回撤.

    Args:
        live_value: 当前实时净值（来自 detail endpoint），作为最后一个点
            参与计算。**这一步避免「snapshots 滞后于 realtime」导致累计收益
            跟当日盈亏方向相反**（用户痛点：当日 +10% 但累计仍显示 -1.59%）.

    优先级:
        - 有 live_value 且 > 0 → 用它做 final_value 算总回报，也加入 dd 计算
        - 否则退回最新 snapshot
        - 都没有且 initial<=0 → 返回 0.0
    """
    snapshots = broker.list_snapshots(limit=365)
    initial = broker.get_initial_cash()
    asc = list(reversed(snapshots))

    use_live = live_value is not None and live_value > 0
    if use_live:
        final_value = float(live_value)
        values: list[float] = [s.portfolio_value for s in asc] + [final_value]
    else:
        if not asc:
            return {"total_return_pct": 0.0, "max_drawdown_pct": 0.0}
        final_value = asc[-1].portfolio_value
        values = [s.portfolio_value for s in asc]

    total_return_pct = (
        (final_value - initial) / initial * 100.0 if initial > 0 else 0.0
    )

    peak = -float("inf")
    max_dd = 0.0
    for v in values:
        peak = max(peak, v)
        if peak > 0:
            dd = (v - peak) / peak * 100.0
            max_dd = min(max_dd, dd)
    return {
        "total_return_pct": round(total_return_pct, 4),
        "max_drawdown_pct": round(max_dd, 4),
    }


# ---------------------------------------------------------------------- #
# POST /api/accounts —— 创建
# ---------------------------------------------------------------------- #
@router.post("", response_model=Envelope, summary="创建账户")
def create_account(body: CreateAccountRequest) -> Envelope:
    mgr = _manager()
    try:
        kwargs: dict[str, Any] = {
            "name": body.name,
            "initial_cash": body.initial_cash,
            "strategy_id": body.strategy_id,
            "description": body.description,
        }
        if body.commission is not None:
            kwargs["commission"] = body.commission
        spec = mgr.create(**kwargs)
    except AccountError as exc:
        raise APIError(str(exc), code=Code.UNPROCESSABLE) from exc
    return success(_spec_to_dict(spec))


# ---------------------------------------------------------------------- #
# GET /api/accounts —— 列表
# ---------------------------------------------------------------------- #
@router.get("", response_model=Envelope, summary="账户列表")
def list_accounts(
    include_archived: bool = Query(False, description="是否包含归档账户"),
) -> Envelope:
    mgr = _manager()
    items = [_spec_to_dict(s) for s in mgr.list(include_archived=include_archived)]
    return success({"items": items, "total": len(items)})


# ---------------------------------------------------------------------- #
# GET /api/accounts/{id} —— 详情（含 snapshot / 持仓 / 指标）
# ---------------------------------------------------------------------- #
@router.get("/{account_id}", response_model=Envelope, summary="账户详情")
def get_account_detail(account_id: int) -> Envelope:
    mgr = _manager()
    try:
        spec = mgr.get(account_id)
        broker = mgr.get_broker(account_id)
    except AccountNotFound as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc

    cash = broker.get_cash()
    # 先快照空价持仓拿到代码列表，再拉真实最新价重算市值/盈亏
    holding_codes = [p.code for p in broker.get_positions({}).values()]
    prices, price_src = _latest_prices(holding_codes)
    portfolio_value = broker.get_portfolio_value(prices)

    # 当日盈亏：用 sina 实时 quote 的 prev_close (准确昨收) 算每只持仓的
    # 当日变动，避开 daily_snapshots 滞后导致方向反转的 bug.
    # Fallback：拿不到 quote 时回退老路径 broker.get_daily_pnl_pct(prices).
    daily_pnl_pct = _compute_daily_pnl_pct(
        broker=broker, holding_codes=holding_codes, prices=prices, cash=cash,
    )
    positions_map = broker.get_positions(prices)

    positions = [
        {
            "code": p.code,
            "name": p.name or "",
            "qty": p.qty,
            "available_qty": getattr(p, "available_qty", p.qty),
            "cost": p.cost,
            "market_value": p.market_value,
            "last_price": prices.get(p.code, p.cost),
            "price_source": price_src.get(p.code, "cost"),
            "pnl": p.market_value - p.cost * p.qty,
            "pnl_pct": (
                (prices.get(p.code, p.cost) - p.cost) / p.cost * 100.0
                if p.cost else 0.0
            ),
            "market": p.market,
            "currency": p.currency,
        }
        for p in positions_map.values()
    ]

    return success(
        {
            "spec": _spec_to_dict(spec),
            "snapshot": {
                "cash": cash,
                "portfolio_value": portfolio_value,
                "daily_pnl_pct": daily_pnl_pct,
                "positions_count": len(positions),
            },
            "positions": positions,
            "metrics": _compute_metrics(broker, live_value=portfolio_value),
        }
    )


# ---------------------------------------------------------------------- #
# GET /api/accounts/{id}/snapshots —— 历史净值快照（升序）
# ---------------------------------------------------------------------- #
@router.get(
    "/{account_id}/snapshots",
    response_model=Envelope,
    summary="账户历史快照",
)
def get_account_snapshots(
    account_id: int,
    since: str | None = Query(
        None,
        description="过滤 date >= since（YYYY-MM-DD）",
    ),
    limit: int = Query(365, ge=1, le=3650, description="最多返回多少条"),
    include_live: bool = Query(
        False,
        description=(
            "尾巴追加今日 live 实时净值点（item.live=true 标识）。"
            "EOD cron 没跑前曲线会缺当天数据；前端画图建议开启。"
        ),
    ),
) -> Envelope:
    """读 ``broker.list_snapshots(limit=...)`` 并按 date 升序返回.

    - 默认 limit=365 (一年).
    - 提供 ``since`` 时只保留 ``date >= since``.
    - 不存在的 account_id → 404.
    """
    mgr = _manager()
    try:
        broker = mgr.get_broker(account_id)
    except AccountNotFound as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc

    raw = broker.list_snapshots(limit=limit)
    # broker 按 date DESC 返回；这里转 ASC，方便前端直接画图
    asc = list(reversed(raw))
    if since:
        asc = [s for s in asc if s.date >= since]

    items: list[dict[str, Any]] = [
        {
            "date": s.date,
            "portfolio_value": s.portfolio_value,
            "cash": s.cash,
            "positions_value": s.positions_value,
            "live": False,
        }
        for s in asc
    ]

    # 尾巴追加「今日 live 点」—— EOD cron 没跑前曲线会缺当天数据，
    # 用实时价补一个虚拟点，标 live=True 让前端可视化区分.
    if include_live:
        from utils.clock import today as clock_today

        today_str = clock_today().isoformat()
        if not items or items[-1]["date"] < today_str:
            try:
                holding_codes = [
                    p.code for p in broker.get_positions({}).values()
                ]
                prices, _src = (
                    _latest_prices(holding_codes)
                    if holding_codes
                    else ({}, {})
                )
                live_value = broker.get_portfolio_value(prices)
                live_cash = broker.get_cash()
                items.append(
                    {
                        "date": today_str,
                        "portfolio_value": live_value,
                        "cash": live_cash,
                        "positions_value": live_value - live_cash,
                        "live": True,
                    }
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "snapshots live tail 追加失败 account_id=%s: %s",
                    account_id,
                    exc,
                )

    return success({"items": items, "total": len(items)})


# ---------------------------------------------------------------------- #
# GET /api/accounts/{id}/positions —— 当前持仓
# ---------------------------------------------------------------------- #
@router.get(
    "/{account_id}/positions",
    response_model=Envelope,
    summary="账户当前持仓",
)
def get_account_positions(
    account_id: int,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> Envelope:
    """返回指定账户的当前持仓（按 broker.get_positions({}) 估值）.

    - ``name`` 缺失时用全市场名册兜底.
    - 不存在的 account_id → 404.
    """
    mgr = _manager()
    try:
        broker = mgr.get_broker(account_id)
    except AccountNotFound as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc

    from data.stock_names import get_name_map

    name_map = get_name_map()
    # 拉每只持仓的最新价（realtime 新浪 → intraday → daily 三档兜底），
    # 用真实价重算 market_value
    holding_codes = [p.code for p in broker.get_positions({}).values()]
    prices, price_src = _latest_prices(holding_codes)
    positions = broker.get_positions(prices)
    all_items = [
        {
            "code": p.code,
            "name": p.name or name_map.get(p.code) or "",
            "qty": p.qty,
            "available_qty": getattr(p, "available_qty", p.qty),
            "cost": p.cost,
            "market_value": p.market_value,
            "last_price": prices.get(p.code, p.cost),
            "price_source": price_src.get(p.code, "cost"),
            "pnl": p.market_value - p.cost * p.qty,
            "pnl_pct": (
                (prices.get(p.code, p.cost) - p.cost) / p.cost * 100.0
                if p.cost else 0.0
            ),
            "market": p.market,
            "currency": p.currency,
        }
        for p in positions.values()
    ]
    total = len(all_items)
    page = all_items[offset : offset + limit]
    return success(
        {"items": page, "total": total, "limit": limit, "offset": offset}
    )


# ---------------------------------------------------------------------- #
# GET /api/accounts/{id}/trades —— 成交流水
# ---------------------------------------------------------------------- #
@router.get(
    "/{account_id}/trades",
    response_model=Envelope,
    summary="账户成交流水",
)
def get_account_trades(
    account_id: int,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    since: str | None = Query(
        None,
        description="过滤 submitted_at 日期 >= since（YYYY-MM-DD）",
    ),
) -> Envelope:
    """读 ``broker.list_trades(limit=..., offset=...)`` 返回成交流水.

    - 默认 limit=200; 按 id 倒序.
    - 提供 ``since`` 时只保留 ``submitted_at.date() >= since``（应用层过滤）.
    - 不存在的 account_id → 404.
    """
    mgr = _manager()
    try:
        broker = mgr.get_broker(account_id)
    except AccountNotFound as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc

    trades = broker.list_trades(limit=limit, offset=offset)
    if since:
        trades = [t for t in trades if t.submitted_at.date().isoformat() >= since]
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
    return success(
        {"items": items, "total": total, "limit": limit, "offset": offset}
    )


# ---------------------------------------------------------------------- #
# PATCH /api/accounts/{id} —— 更新元信息
# ---------------------------------------------------------------------- #
@router.patch("/{account_id}", response_model=Envelope, summary="更新账户元信息")
def patch_account(account_id: int, body: PatchAccountRequest) -> Envelope:
    mgr = _manager()
    try:
        spec = mgr.update_meta(
            account_id,
            name=body.name,
            strategy_id=body.strategy_id,
            description=body.description,
        )
    except AccountNotFound as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc
    except AccountError as exc:
        raise APIError(str(exc), code=Code.UNPROCESSABLE) from exc
    return success(_spec_to_dict(spec))


# ---------------------------------------------------------------------- #
# POST /api/accounts/{id}/reset
# ---------------------------------------------------------------------- #
@router.post("/{account_id}/reset", response_model=Envelope, summary="重置账户")
def reset_account(account_id: int) -> Envelope:
    mgr = _manager()
    try:
        spec = mgr.reset(account_id)
    except AccountNotFound as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc
    return success(_spec_to_dict(spec))


# ---------------------------------------------------------------------- #
# POST /api/accounts/{id}/archive
# ---------------------------------------------------------------------- #
@router.post("/{account_id}/archive", response_model=Envelope, summary="归档账户")
def archive_account(account_id: int) -> Envelope:
    mgr = _manager()
    try:
        spec = mgr.archive(account_id)
    except AccountNotFound as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc
    return success(_spec_to_dict(spec))


# ---------------------------------------------------------------------- #
# DELETE /api/accounts/{id}
# ---------------------------------------------------------------------- #
@router.delete("/{account_id}", response_model=Envelope, summary="删除账户")
def delete_account(account_id: int) -> Envelope:
    mgr = _manager()
    try:
        mgr.delete(account_id)
    except AccountNotFound as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc
    return success({"deleted": account_id})


# ---------------------------------------------------------------------- #
# Seed：默认 4 个账户（供 main.py 启动时调用一次）
# ---------------------------------------------------------------------- #
DEFAULT_SEED: tuple[dict[str, Any], ...] = (
    {
        "name": "保守组合",
        "initial_cash": 500_000.0,
        "strategy_id": "sma_cross",
        "description": "保守趋势跟随",
    },
    {
        "name": "进攻组合",
        "initial_cash": 500_000.0,
        "strategy_id": "macd",
        "description": "MACD 突破",
    },
    {
        "name": "HS300 基准",
        "initial_cash": 500_000.0,
        "strategy_id": "benchmark_hs300",
        "description": "持有 510300 ETF",
    },
    {
        "name": "手动账户",
        "initial_cash": 500_000.0,
        "strategy_id": "manual",
        "description": "人工决策记录",
    },
)


def seed_default_accounts(mgr: AccountManager | None = None) -> int:
    """**仅首次启动**自动种入 4 个默认账户；之后即便用户全部删除也不会再 seed.

    通过 ``<registry 同级目录>/.accounts_seeded`` 标记文件区分"首次"与"已运行过"。
    这样用户主动删除账户后，重启 uvicorn / dev server HMR 不会让账户神秘"复活"。

    Marker 跟随 ``manager.registry_path`` 同目录定位，保证 fixture / temporary
    manager 各自独立、互不污染。

    返回新建账户数；已 seed 过 / 已有账户 → 返回 0。
    """
    manager = mgr or _manager()
    seed_marker = manager.registry_path.parent / ".accounts_seeded"
    if seed_marker.exists():
        return 0
    if manager.list(include_archived=True):
        # 已经有账户（DB 由旧版本创建，没有 marker），补 marker 跳过
        seed_marker.parent.mkdir(parents=True, exist_ok=True)
        seed_marker.write_text("legacy", encoding="utf-8")
        return 0
    created = 0
    for spec in DEFAULT_SEED:
        try:
            manager.create(**spec)
            created += 1
        except AccountError as exc:
            logger.warning("seed 账户 %r 失败: %s", spec.get("name"), exc)
    if created:
        seed_marker.parent.mkdir(parents=True, exist_ok=True)
        seed_marker.write_text(f"seeded {created}", encoding="utf-8")
        logger.info("已种入 %d 个默认账户（marker: %s）", created, seed_marker)
    return created
