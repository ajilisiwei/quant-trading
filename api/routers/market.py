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


class WatchlistOrderRequest(BaseModel):
    """新顺序：``codes`` 数组按目标顺序排列。

    必须包含且只包含当前 watchlist 中的全部 code（不能新增 / 删除）。
    """

    codes: list[str] = Field(..., min_length=0)


@router.put(
    "/watchlist/order",
    response_model=Envelope,
    summary="重排 watchlist 顺序（保留全部条目）",
)
def reorder_watchlist(body: WatchlistOrderRequest) -> Envelope:
    raw = _read_yaml()
    portfolio = raw.get("portfolio") or {}
    wl = portfolio.get("watchlist") if isinstance(portfolio, dict) else None
    if not isinstance(wl, list) or not wl:
        raise APIError("watchlist 为空", code=Code.NOT_FOUND)

    by_code: dict[str, Any] = {}
    for it in wl:
        if isinstance(it, dict) and it.get("code"):
            by_code[str(it["code"])] = it

    incoming = list(body.codes)
    if set(incoming) != set(by_code.keys()):
        missing = set(by_code.keys()) - set(incoming)
        extra = set(incoming) - set(by_code.keys())
        raise APIError(
            f"重排数组与现有 watchlist 不一致 · missing={sorted(missing)} extra={sorted(extra)}",
            code=Code.BAD_REQUEST,
        )

    portfolio["watchlist"] = [by_code[c] for c in incoming]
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


_INDEX_CACHE: dict[str, Any] = {"ts": 0.0, "items": []}
_INDEX_TTL = 60.0  # 秒


@router.get(
    "/indexes",
    response_model=Envelope,
    summary="大盘指数（SH/SZ/CSI300）实时点位 + 涨跌幅",
)
def get_indexes() -> Envelope:
    """从 AKShare 拉沪深主要指数实时数据；60s 内存缓存，失败回空数组.

    前端 TickerTape 右侧固定区使用。
    """
    import time

    now = time.time()
    if now - float(_INDEX_CACHE["ts"]) < _INDEX_TTL and _INDEX_CACHE["items"]:
        return success({"items": _INDEX_CACHE["items"], "cached": True})

    items: list[dict[str, Any]] = []
    note: str | None = None
    try:
        import akshare as ak  # 延迟 import，启动时不付出代价

        # AKShare 实时指数：返回带涨跌幅的 spot 数据
        df = ak.stock_zh_index_spot_em(symbol="沪深重要指数")
        if df is not None and not df.empty:
            target = {
                "000001": "SH",
                "399001": "SZ",
                "000300": "CSI300",
            }
            for _, row in df.iterrows():
                code = str(row.get("代码") or "").zfill(6)
                if code in target:
                    items.append(
                        {
                            "code": code,
                            "label": target[code],
                            "name": str(row.get("名称") or ""),
                            "last": _to_float(row.get("最新价")),
                            "change_pct": _to_float(row.get("涨跌幅")),
                        }
                    )
    except Exception as exc:  # noqa: BLE001
        logger.warning("AKShare 指数拉取失败: %s", exc)
        note = "akshare unavailable"

    _INDEX_CACHE["ts"] = now
    _INDEX_CACHE["items"] = items
    return success(
        {"items": items, "cached": False, **({"note": note} if note else {})}
    )


def _to_float(v: Any) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return f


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
def _read_yaml() -> Any:
    """Round-trip 读，结果可直接 mutate 后传给 ``_write_yaml``。

    返回 ruamel.yaml.CommentedMap（行为兼容 dict）；不存在时返回空映射。
    """
    from config.yaml_io import load_round_trip

    return load_round_trip(CONFIG_YAML)


def _write_yaml(data: Any) -> None:
    """Round-trip 写回，保留注释与原结构。"""
    from config.yaml_io import dump_round_trip

    dump_round_trip(CONFIG_YAML, data)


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
