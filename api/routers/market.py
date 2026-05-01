"""``/api/market`` —— Watchlist 管理 + 股票数据查询."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_YAML = PROJECT_ROOT / "config" / "config.yaml"
DAILY_DIR = PROJECT_ROOT / "data" / "daily"

router = APIRouter(
    prefix="/api/market",
    tags=["market"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# Watchlist
# ---------------------------------------------------------------------- #
class WatchlistItem(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    name: str = Field("", max_length=64)
    market: str = Field("ASHARE", min_length=1, max_length=32)


@router.get("/watchlist", response_model=Envelope, summary="当前 watchlist")
def get_watchlist() -> Envelope:
    items = _read_watchlist()
    return success({"items": items, "total": len(items)})


@router.post("/watchlist", response_model=Envelope, summary="添加 watchlist")
def add_watchlist(body: WatchlistItem) -> Envelope:
    raw = _read_yaml()
    portfolio = raw.setdefault("portfolio", {})
    wl = portfolio.setdefault("watchlist", [])
    if not isinstance(wl, list):
        wl = []
        portfolio["watchlist"] = wl
    if any(
        isinstance(it, dict) and str(it.get("code")) == body.code
        for it in wl
    ):
        raise APIError(f"代码 {body.code} 已在 watchlist", code=Code.CONFLICT)
    wl.append(
        {"code": body.code, "name": body.name, "market": body.market.upper()}
    )
    _write_yaml(raw)
    return get_watchlist()


@router.delete(
    "/watchlist/{code}", response_model=Envelope, summary="移除 watchlist"
)
def remove_watchlist(code: str) -> Envelope:
    raw = _read_yaml()
    portfolio = raw.get("portfolio") or {}
    wl = portfolio.get("watchlist") if isinstance(portfolio, dict) else None
    if not isinstance(wl, list):
        raise APIError(f"代码 {code} 不在 watchlist", code=Code.NOT_FOUND)
    new_wl = [
        it for it in wl
        if not (isinstance(it, dict) and str(it.get("code")) == code)
    ]
    if len(new_wl) == len(wl):
        raise APIError(f"代码 {code} 不在 watchlist", code=Code.NOT_FOUND)
    portfolio["watchlist"] = new_wl
    _write_yaml(raw)
    return get_watchlist()


# ---------------------------------------------------------------------- #
# Stocks (本地缓存)
# ---------------------------------------------------------------------- #
@router.get(
    "/stocks/{code}/daily",
    response_model=Envelope,
    summary="单股日线（仅本地缓存）",
)
def stock_daily(
    code: str,
    limit: int = Query(120, ge=1, le=2000),
) -> Envelope:
    path = DAILY_DIR / f"{code}.parquet"
    if not path.exists():
        raise APIError(
            f"本地未缓存 {code} 的日线数据；请先用 examples.demo_data 拉取",
            code=Code.NOT_FOUND,
        )
    df = pd.read_parquet(path)
    df = df.sort_values("date").reset_index(drop=True)
    if limit and len(df) > limit:
        df = df.tail(limit).reset_index(drop=True)

    rows = []
    for _, r in df.iterrows():
        rows.append(
            {
                "date": pd.Timestamp(r["date"]).strftime("%Y-%m-%d"),
                "open": float(r["open"]),
                "high": float(r["high"]),
                "low": float(r["low"]),
                "close": float(r["close"]),
                "volume": float(r.get("volume", 0)),
                "amount": float(r.get("amount", 0)),
                "change_pct": float(r.get("change_pct", 0)),
            }
        )

    first = df["date"].min()
    last = df["date"].max()
    return success(
        {
            "code": code,
            "rows": rows,
            "meta": {
                "first_date": pd.Timestamp(first).strftime("%Y-%m-%d"),
                "last_date": pd.Timestamp(last).strftime("%Y-%m-%d"),
                "row_count": len(rows),
            },
        }
    )


@router.get(
    "/ticker",
    response_model=Envelope,
    summary="watchlist 滚动报价（最新收盘 + 当日涨跌幅）",
)
def get_ticker() -> Envelope:
    """供顶部 TickerTape 使用：watchlist 每只 + 最近 2 根 K 线算 change_pct。

    若本地缺数据，change_pct 返回 None；前端用 "—" 显示。
    """
    items: list[dict[str, Any]] = []
    for w in _read_watchlist():
        code = w["code"]
        last_close: float | None = None
        prev_close: float | None = None
        last_date = ""
        f = DAILY_DIR / f"{code}.parquet"
        if f.exists():
            try:
                df = pd.read_parquet(f, columns=["date", "close"])
                if len(df) >= 1:
                    last_close = float(df["close"].iloc[-1])
                    last_date = pd.Timestamp(df["date"].iloc[-1]).strftime(
                        "%Y-%m-%d"
                    )
                if len(df) >= 2:
                    prev_close = float(df["close"].iloc[-2])
            except Exception as exc:  # noqa: BLE001
                logger.warning("ticker 读取 %s 失败: %s", f, exc)
        change_pct: float | None = None
        if last_close is not None and prev_close not in (None, 0):
            change_pct = (last_close - prev_close) / prev_close * 100
        items.append(
            {
                "code": code,
                "name": w.get("name") or "",
                "market": w.get("market", "ASHARE"),
                "last_close": last_close,
                "change_pct": change_pct,
                "last_date": last_date,
            }
        )
    return success({"items": items, "total": len(items)})


@router.get(
    "/stocks/cached", response_model=Envelope, summary="本地已缓存股票列表"
)
def list_cached_stocks() -> Envelope:
    if not DAILY_DIR.exists():
        return success({"items": [], "total": 0})
    items: list[dict[str, Any]] = []
    for f in sorted(DAILY_DIR.glob("*.parquet")):
        code = f.stem
        try:
            df = pd.read_parquet(f, columns=["date", "close"])
            last_close = float(df["close"].iloc[-1]) if len(df) else 0.0
            last_date = (
                pd.Timestamp(df["date"].iloc[-1]).strftime("%Y-%m-%d")
                if len(df)
                else ""
            )
            row_count = len(df)
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取 %s 失败: %s", f, exc)
            last_close, last_date, row_count = 0.0, "", 0
        items.append(
            {
                "code": code,
                "rows": row_count,
                "last_close": last_close,
                "last_date": last_date,
                "size_bytes": f.stat().st_size,
            }
        )
    return success({"items": items, "total": len(items)})


# ---------------------------------------------------------------------- #
# Helpers
# ---------------------------------------------------------------------- #
def _read_yaml() -> dict[str, Any]:
    import yaml

    if not CONFIG_YAML.exists():
        return {}
    raw = yaml.safe_load(CONFIG_YAML.read_text(encoding="utf-8")) or {}
    return raw if isinstance(raw, dict) else {}


def _write_yaml(data: dict[str, Any]) -> None:
    import yaml

    CONFIG_YAML.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_YAML.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def _read_watchlist() -> list[dict[str, Any]]:
    raw = _read_yaml()
    portfolio = raw.get("portfolio") or {}
    if not isinstance(portfolio, dict):
        return []
    wl = portfolio.get("watchlist") or []
    if not isinstance(wl, list):
        return []
    out: list[dict[str, Any]] = []
    for it in wl:
        if isinstance(it, dict) and it.get("code"):
            out.append(
                {
                    "code": str(it["code"]),
                    "name": str(it.get("name", "")),
                    "market": str(it.get("market", "ASHARE")).upper(),
                }
            )
    return out
