"""``/api/data`` —— 行情数据健康度 + 手动补全 (P1-8 / P1-9).

主要能力:

- ``GET /api/data/health``: 列出 watchlist 每只股票的本地数据状态
  （首末日、行数、距今天数、是否过期），并汇总 stale / missing 计数。
- ``POST /api/data/refresh``: 对指定（或全部 watchlist）代码触发
  ``fetch_daily``，把缺失 / 过期的数据补齐。

复权说明 (P1-8):
    项目内所有日线数据均通过 ``data.fetcher.fetch_daily(adjust="qfq")``
    拉取，落地为 Parquet —— 即"前复权"价格序列，自动反映分红与拆分。
    同一份缓存被回测 / 信号扫描 / 账户估值复用，**不会出现"前复权 vs
    不复权"口径混用**导致的策略误判；本端点同时返回 ``adjust`` 标识
    供前端展示。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.routers.market import _read_watchlist
from data.fetcher import fetch_daily
from data.storage import (
    get_data_date_range,
    get_stock_path,
    save_dataframe,
    stock_data_exists,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/data",
    tags=["data"],
    dependencies=[Depends(require_token)],
)

# 默认前复权（与 fetcher 一致）
DEFAULT_ADJUST = "qfq"
# 超过该天数未更新视为 stale（节假日 / 周末容差）
STALE_AFTER_DAYS = 5


def _status_for(code: str) -> dict[str, Any]:
    """生成单只股票的本地数据快照."""
    if not stock_data_exists(code):
        return {
            "code": code,
            "exists": False,
            "first_date": None,
            "last_date": None,
            "rows": 0,
            "days_behind": None,
            "stale": True,
        }
    path = get_stock_path(code)
    rows = 0
    try:
        df = pd.read_parquet(path, columns=["date"])
        rows = len(df)
    except Exception:  # noqa: BLE001
        rows = 0
    rng = get_data_date_range(code)
    first_date = rng[0].strftime("%Y-%m-%d") if rng else None
    last_date = rng[1].strftime("%Y-%m-%d") if rng else None
    today = pd.Timestamp.today().normalize()
    days_behind = (
        int((today - rng[1]).days) if rng else None
    )
    stale = days_behind is None or days_behind > STALE_AFTER_DAYS
    return {
        "code": code,
        "exists": True,
        "first_date": first_date,
        "last_date": last_date,
        "rows": rows,
        "days_behind": days_behind,
        "stale": stale,
    }


@router.get(
    "/health",
    response_model=Envelope,
    summary="watchlist 行情数据健康度",
)
def data_health() -> Envelope:
    watchlist = _read_watchlist()
    items: list[dict[str, Any]] = []
    for w in watchlist:
        s = _status_for(w["code"])
        s["name"] = w.get("name", "")
        items.append(s)
    missing = sum(1 for s in items if not s["exists"])
    stale = sum(1 for s in items if s["stale"] and s["exists"])
    return success(
        {
            "items": items,
            "total": len(items),
            "missing": missing,
            "stale": stale,
            "fresh": len(items) - missing - stale,
            "adjust": DEFAULT_ADJUST,
            "stale_after_days": STALE_AFTER_DAYS,
        }
    )


class RefreshRequest(BaseModel):
    """指定 codes 时仅刷新这些代码；为空时刷新整个 watchlist."""

    codes: list[str] = Field(default_factory=list)
    # 仅在过期时拉取（True）vs 强制重拉（False）
    only_if_stale: bool = True
    # 起始日期：缺省回看 365 天
    lookback_days: int = Field(365, ge=30, le=3650)


@router.post(
    "/refresh",
    response_model=Envelope,
    summary="补全 / 刷新行情数据（自动 qfq 复权）",
)
def data_refresh(body: RefreshRequest) -> Envelope:
    targets: list[str]
    if body.codes:
        targets = list(body.codes)
    else:
        targets = [w["code"] for w in _read_watchlist()]

    today = pd.Timestamp.today().normalize()
    start = (today - pd.Timedelta(days=body.lookback_days)).strftime("%Y%m%d")
    end = today.strftime("%Y%m%d")

    refreshed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for code in targets:
        before = _status_for(code)
        if body.only_if_stale and before["exists"] and not before["stale"]:
            skipped.append(before)
            continue
        try:
            df = fetch_daily(
                code, start_date=start, end_date=end, adjust=DEFAULT_ADJUST
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("刷新 %s 失败: %s", code, exc)
            failed.append(
                {**before, "error": str(exc)[:200]}
            )
            continue
        if df is None or df.empty:
            failed.append({**before, "error": "no rows returned"})
            continue
        try:
            # 与现有缓存合并
            path = get_stock_path(code)
            if path.exists():
                old = pd.read_parquet(path)
                merged = (
                    pd.concat([old, df], ignore_index=True)
                    .drop_duplicates(subset=["date"], keep="last")
                    .sort_values("date")
                    .reset_index(drop=True)
                )
            else:
                merged = df
            save_dataframe(merged, path)
        except Exception as exc:  # noqa: BLE001
            logger.exception("写入 %s 失败", code)
            failed.append({**before, "error": str(exc)[:200]})
            continue
        refreshed.append(_status_for(code))

    return success(
        {
            "refreshed": refreshed,
            "skipped": skipped,
            "failed": failed,
            "adjust": DEFAULT_ADJUST,
            "lookback_days": body.lookback_days,
        }
    )


class RefreshIntradayRequest(BaseModel):
    """指定 codes 时仅刷新这些代码；为空时刷新整个 watchlist."""

    codes: list[str] = Field(default_factory=list)
    period: str = Field("5min", description="粒度：1min/5min/15min/30min/60min")
    lookback_days: int = Field(30, ge=1, le=180)


@router.post(
    "/refresh-intraday",
    response_model=Envelope,
    summary="补全 / 刷新分钟级行情数据（Sprint 16 Task 88）",
)
def data_refresh_intraday(body: RefreshIntradayRequest) -> Envelope:
    """同步调用 ``scripts.intraday_data_pipeline.run`` 拉取分钟级数据.

    分钟级回看推荐 30 天（约 1500 根 5min bar）。AKShare 1min 数据仅回溯
    近 5 个交易日，调用方应自己控制 ``lookback_days``。
    """
    from api.errors import APIError, Code
    from data.granularity import Granularity
    from scripts.intraday_data_pipeline import run as run_pipeline

    try:
        gran = Granularity.from_str(body.period)
    except (ValueError, KeyError) as exc:
        raise APIError(f"非法 period: {body.period}", code=Code.INVALID_INPUT) from exc
    if gran == Granularity.DAILY:
        raise APIError("此端点仅用于分钟级；日线请走 /api/data/refresh", code=Code.INVALID_INPUT)

    codes = list(body.codes) if body.codes else None
    try:
        stats = run_pipeline(
            granularity=gran,
            codes=codes,
            lookback_days=body.lookback_days,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("intraday refresh 失败")
        raise APIError(f"intraday refresh failed: {exc!s}", code=Code.INTERNAL_ERROR) from exc

    payload = stats.as_dict()
    payload["success"] = stats.failed == 0
    return success(payload)


__all__ = ["router"]
