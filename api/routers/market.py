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
INTRADAY_5MIN_DIR = PROJECT_ROOT / "data" / "intraday" / "5min"


def _intraday_today_close(code: str) -> tuple[float | None, str]:
    """读 ``data/intraday/5min/{code}.parquet`` 今日最后一根 close.

    返回 ``(close, date_str)``；无今日数据返回 ``(None, "")``.
    用于 ticker 在盘中（daily EOD 还没出）展示当前价而不是上交易日的旧价。
    """
    from utils.clock import today as clock_today

    path = INTRADAY_5MIN_DIR / f"{code}.parquet"
    if not path.exists():
        return None, ""
    try:
        df = pd.read_parquet(path, columns=["date", "close"])
        if df.empty:
            return None, ""
        df["_d"] = pd.to_datetime(df["date"], errors="coerce")
        today = pd.Timestamp(clock_today())
        today_df = df[df["_d"].dt.date == today.date()]
        if today_df.empty:
            return None, ""
        last = today_df.iloc[-1]
        return float(last["close"]), today.strftime("%Y-%m-%d")
    except Exception as exc:  # noqa: BLE001
        logger.debug("ticker intraday read %s 跳过: %s", code, exc)
        return None, ""

router = APIRouter(
    prefix="/api/market",
    tags=["market"],
    dependencies=[Depends(require_token)],
)


# ---------------------------------------------------------------------- #
# 日线缓存按需 fetch / 增量更新
# ---------------------------------------------------------------------- #
_DAILY_DEFAULT_DAYS = 730  # 首次拉取覆盖 2 年（≈ 480 个交易日，给指标足够回看）

# A 股个股代码前缀白名单（沪深主板 60/00、创业板 30、科创板 68）。
# 指数代码（如 000300 沪深 300、399001 深证成指）虽然也是 6 位数字，
# 但走的是另一套接口，扔给 ``fetch_daily`` 会因为返回 DataFrame 列结构
# 不同而抛 ``KeyError: 'date'``。这里用前缀白名单过滤掉。
_INDIVIDUAL_STOCK_PREFIXES: tuple[str, ...] = ("60", "00", "30", "68")
# 例外：``000300`` / ``000016`` / ``000905`` 等 ``000xxx`` 实为指数代码，
# 落入 "00" 前缀但不是个股；用一个显式白名单的反向匹配过滤。
#
# **不要**把 000001 / 000002 加进来 —— 它们是平安银行 / 万科 A 等
# A 股深圳主板个股；上证综指虽然带号 000001 但 akshare 的个股接口走
# 深圳侧（sz000001 = 平安银行），指数侧另有专用接口。
_KNOWN_INDEX_CODES: frozenset[str] = frozenset({
    "000016", "000300", "000688", "000852", "000903", "000905",
    "399001", "399005", "399006", "399300", "399905",
})


def _is_individual_stock_code(code: str) -> bool:
    """判断是否为个股代码（可走 ``fetch_daily``）.

    指数代码（沪深 300 等）虽然形似个股，但接口不同；
    返回 False 让上游直接 skip，避免 ``KeyError`` 噪音日志。
    """
    if not (code.isdigit() and len(code) == 6):
        return False
    if code in _KNOWN_INDEX_CODES:
        return False
    return code[:2] in _INDIVIDUAL_STOCK_PREFIXES


def _is_after_market_close() -> bool:
    """判断当前时刻是否已进入"盘后/非交易"时段.

    A 股 15:00 收盘，新浪/akshare 一般 16:00 后才稳定吐出全天 K 线（含
    最终成交量、复权价）。在此之前若把当日 ``last_ts.date() == today`` 当作
    "已最新"直接 cached，会出现 11:00 fetch 的盘中不完整 bar 永远不被
    刷新的 bug。所以仅当 ``hour >= 16`` 才认为"今日数据已稳定"。
    """
    from utils.clock import now as clock_now

    return clock_now().hour >= 16


# 短期方案：用 filelock 防止同 code 并发重复拉取（多进程 / 多线程都能挡）；
# 若环境未安装 filelock（``pip install filelock``），降级为 no-op，保持
# 兼容现状。
# TODO(perf): 长期应迁移到 FastAPI ``BackgroundTasks`` + 异步队列，避免
# 同步 fetch 阻塞 event loop。
try:  # pragma: no cover - import guard
    from filelock import FileLock as _FileLock  # type: ignore
    _HAS_FILELOCK = True
except Exception:  # noqa: BLE001
    _HAS_FILELOCK = False

    class _FileLock:  # type: ignore[no-redef]
        """No-op 兜底 —— 没装 filelock 时不加锁，行为与改动前一致。"""

        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        def __enter__(self) -> "_FileLock":
            return self

        def __exit__(self, *_a: Any) -> None:
            return None


def _ensure_daily_cache(code: str) -> dict[str, Any]:
    """日线 parquet 不存在则全量拉，存在但需要刷新则增量拉.

    刷新策略（today = clock today）：

    - ``last_ts.date() > today``：未来日期，理论不应出现 → cached（兜底）。
    - ``last_ts.date() == today and not _is_after_market_close()``：盘中
      已存在的当日 bar 是不完整的，重新增量拉一次（``fetch_daily`` 起始日
      ``= last_ts``，concat + drop_duplicates(keep="last") 自然覆盖当日）。
    - ``last_ts.date() == today and _is_after_market_close()``：盘后数据
      已稳定 → cached。
    - ``last_ts.date() < today``：常规增量拉。

    A 股 6 位代码外（如港股 5 位）以及指数代码（``000300`` 等）原样跳过：
    当前 ``data.fetcher.fetch_daily`` 仅支持 A 股个股；港股走另一套缓存
    策略（issue #629/#691），指数另有专用 fetcher。

    返回 ``{"action": "fetched|refreshed|cached|skipped|fetch_error|...",
    "rows_added": int, "last_date": "YYYY-MM-DD"}``，**不抛异常** —— 拉取
    失败仅写日志，让上游决定是返回旧缓存还是 NOT_FOUND。
    """
    from data.fetcher import fetch_daily
    from data.storage import (
        get_data_last_date,
        get_stock_path,
        load_dataframe,
        save_dataframe,
    )
    from utils.clock import today as clock_today

    if not _is_individual_stock_code(code):
        return {"action": "skipped", "rows_added": 0, "last_date": ""}

    path = get_stock_path(code, data_type="daily")
    today = clock_today()
    today_yyyymmdd = today.strftime("%Y%m%d")
    lock_path = path.with_suffix(path.suffix + ".lock")

    with _FileLock(str(lock_path), timeout=30):
        if not path.exists():
            # 首次拉取：覆盖 2 年
            start = (pd.Timestamp(today) - pd.Timedelta(days=_DAILY_DEFAULT_DAYS)).strftime("%Y%m%d")
            try:
                df = fetch_daily(code, start_date=start, end_date=today_yyyymmdd)
            except KeyError as exc:
                # 指数等"伪个股"代码会触发列结构不一致 → KeyError('date')
                logger.warning(
                    "ensure_daily_cache(%s) 首次拉取列缺失（疑似指数代码）: %s",
                    code, exc,
                )
                return {"action": "fetch_error", "rows_added": 0, "last_date": "",
                        "error": f"unsupported code (KeyError: {exc})"[:200]}
            except Exception as exc:  # noqa: BLE001
                logger.warning("ensure_daily_cache(%s) 首次拉取失败: %s", code, exc)
                return {"action": "fetch_error", "rows_added": 0, "last_date": "", "error": str(exc)[:200]}
            if df.empty:
                return {"action": "empty", "rows_added": 0, "last_date": ""}
            save_dataframe(df, path)
            last = pd.to_datetime(df["date"]).max().strftime("%Y-%m-%d")
            return {"action": "fetched", "rows_added": len(df), "last_date": last}

        last_ts = get_data_last_date(code)
        if last_ts is None:
            return {"action": "cached", "rows_added": 0, "last_date": ""}

        last_date = last_ts.date()
        if last_date > today:
            # 未来日期，理论不应出现 → cached 兜底
            return {
                "action": "cached", "rows_added": 0,
                "last_date": last_ts.strftime("%Y-%m-%d"),
            }
        if last_date == today and _is_after_market_close():
            return {
                "action": "cached", "rows_added": 0,
                "last_date": last_ts.strftime("%Y-%m-%d"),
            }

        # 增量：当日盘中需重写当日 bar → start = last_ts；
        # last_date < today 时仍从 last_ts + 1 起步避免重复请求。
        if last_date == today:
            start = last_ts.strftime("%Y%m%d")
        else:
            start = (last_ts + pd.Timedelta(days=1)).strftime("%Y%m%d")

        try:
            df_new = fetch_daily(code, start_date=start, end_date=today_yyyymmdd)
        except KeyError as exc:
            logger.warning(
                "ensure_daily_cache(%s) 增量拉取列缺失（疑似指数代码）: %s",
                code, exc,
            )
            return {
                "action": "refresh_error", "rows_added": 0,
                "last_date": last_ts.strftime("%Y-%m-%d"),
                "error": f"unsupported code (KeyError: {exc})"[:200],
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "ensure_daily_cache(%s) 增量拉取 %s~%s 失败: %s",
                code, start, today_yyyymmdd, exc,
            )
            return {
                "action": "refresh_error",
                "rows_added": 0,
                "last_date": last_ts.strftime("%Y-%m-%d"),
                "error": str(exc)[:200],
            }
        if df_new.empty:
            return {"action": "cached", "rows_added": 0, "last_date": last_ts.strftime("%Y-%m-%d")}

        df_old = load_dataframe(path)
        merged = (
            pd.concat([df_old, df_new], ignore_index=True)
            .drop_duplicates(subset=["date"], keep="last")
            .sort_values("date")
            .reset_index(drop=True)
        )
        save_dataframe(merged, path)
        last = pd.to_datetime(merged["date"]).max().strftime("%Y-%m-%d")
        return {"action": "refreshed", "rows_added": len(df_new), "last_date": last}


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
    from data.watchlist_store import (
        ConflictError,
        get_default_store,
    )

    try:
        get_default_store().add(
            code=body.code,
            name=body.name,
            market=body.market.upper(),
        )
    except ConflictError as exc:
        raise APIError(str(exc), code=Code.CONFLICT) from exc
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
    from data.watchlist_store import WatchlistError, get_default_store

    store = get_default_store()
    if store.count() == 0:
        raise APIError("watchlist 为空", code=Code.NOT_FOUND)
    try:
        store.reorder(list(body.codes))
    except WatchlistError as exc:
        raise APIError(str(exc), code=Code.BAD_REQUEST) from exc
    return get_watchlist()


@router.delete(
    "/watchlist/{code}", response_model=Envelope, summary="移除 watchlist"
)
def remove_watchlist(code: str) -> Envelope:
    from data.watchlist_store import (
        NotFoundError,
        get_default_store,
    )

    try:
        get_default_store().remove(code)
    except NotFoundError as exc:
        raise APIError(str(exc), code=Code.NOT_FOUND) from exc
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
    offset: int = Query(0, ge=0, description="跳过 N 行后取下一页"),
    order: str = Query(
        "asc",
        pattern="^(asc|desc)$",
        description="asc=按日期升序（默认，给 chart 用） / desc=最新在前（给分页表用）",
    ),
    refresh: bool = Query(
        True,
        description="True=自动同步缓存（无则全量拉，落后则增量拉）；False=纯查本地",
    ),
) -> Envelope:
    """单股日线 OHLCV.

    两种使用方式：
    1. **chart 用**（默认）：``limit=120, offset=0, order=asc`` —— 取最近 120 根
       并按日期升序返回（``df.tail(limit)``）。
    2. **分页表用**：``order=desc, offset=N, limit=PAGE_SIZE`` —— 按日期倒序，
       从第 ``offset`` 行起取 ``limit`` 行。
    返回 ``meta.total`` = 全表总行数（用于前端分页器）。
    """
    path = DAILY_DIR / f"{code}.parquet"
    cache_meta: dict[str, Any] = {"action": "skipped", "rows_added": 0}
    if refresh:
        cache_meta = _ensure_daily_cache(code)
    if not path.exists():
        # ensure 失败或 fetch 返回空 / 港股等不支持 → 报 NOT_FOUND，附 reason
        reason = cache_meta.get("error") or cache_meta.get("action")
        raise APIError(
            f"本地无 {code} 的日线数据，且按需拉取失败（{reason}）",
            code=Code.NOT_FOUND,
        )
    df_full = pd.read_parquet(path).sort_values("date").reset_index(drop=True)
    total = len(df_full)

    if order == "desc":
        # 倒序分页（最新在前）
        df = df_full.iloc[::-1].iloc[offset : offset + limit].reset_index(drop=True)
    else:
        # 默认：限定到尾部 N 根，再切片（保持原 chart 行为；offset 走"从尾部第 offset 起"的语义）
        if offset == 0:
            df = df_full.tail(limit).reset_index(drop=True)
        else:
            # asc + offset：从倒数 (offset+limit) 取到倒数 offset
            end = max(0, total - offset)
            start = max(0, end - limit)
            df = df_full.iloc[start:end].reset_index(drop=True)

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

    first = df["date"].min() if len(df) else None
    last = df["date"].max() if len(df) else None
    full_first = df_full["date"].min() if total else None
    full_last = df_full["date"].max() if total else None
    return success(
        {
            "code": code,
            "rows": rows,
            "meta": {
                "first_date": pd.Timestamp(first).strftime("%Y-%m-%d") if first is not None else "",
                "last_date": pd.Timestamp(last).strftime("%Y-%m-%d") if last is not None else "",
                "row_count": len(rows),
                "total": total,
                "offset": offset,
                "limit": limit,
                "order": order,
                "full_first_date": pd.Timestamp(full_first).strftime("%Y-%m-%d") if full_first is not None else "",
                "full_last_date": pd.Timestamp(full_last).strftime("%Y-%m-%d") if full_last is not None else "",
                "cache": cache_meta,
            },
        }
    )


@router.get(
    "/stocks/{code}/intraday",
    response_model=Envelope,
    summary="单股分钟级 K 线（5min/15min/30min/60min/1min）",
)
def stock_intraday(
    code: str,
    period: str = Query("5min", description="粒度：1min/5min/15min/30min/60min"),
    days: int = Query(10, ge=1, le=90, description="取最近 N 天"),
) -> Envelope:
    """读 ``data/intraday/<period>/<code>.parquet``，返回最近 ``days`` 天的全部 bar.

    数据不存在时返回空 ``items``，不抛 404（与 daily 端点的"必须存在"语义不同：
    intraday 是按需扩展的，前端可以发现"该股没有该粒度数据"再触发 refresh）。
    """
    from data.feed import get_default_feed
    from data.granularity import Granularity
    from utils.clock import now as clock_now

    if not code.isdigit() or len(code) != 6:
        raise APIError("code 需为 6 位数字", code=Code.INVALID_INPUT)
    try:
        gran = Granularity.from_str(period)
    except (ValueError, KeyError) as exc:
        raise APIError(f"非法 period: {period}", code=Code.INVALID_INPUT) from exc
    if gran == Granularity.DAILY:
        raise APIError("此端点仅用于分钟级；日线请走 /stocks/{code}/daily", code=Code.INVALID_INPUT)

    feed = get_default_feed()
    # 取一个足够大的 count 上限，由 days * bars_per_day 推导
    count = days * gran.bars_per_day + 16  # 余量防止首尾不齐
    df = feed.get_recent_bars(code, gran, count=count, end_time=clock_now())

    items: list[dict[str, Any]] = []
    if not df.empty:
        # 二次按 days 截断（按真实日期窗口）
        cutoff = pd.Timestamp(clock_now()).normalize() - pd.Timedelta(days=days)
        df = df[df["date"] >= cutoff].reset_index(drop=True)
        for _, r in df.iterrows():
            items.append(
                {
                    "date": pd.Timestamp(r["date"]).isoformat(),
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "volume": float(r.get("volume", 0)),
                    "amount": float(r.get("amount", 0)) if "amount" in df.columns else 0.0,
                    "change_pct": float(r.get("change_pct", 0)) if "change_pct" in df.columns else 0.0,
                }
            )
    return success(
        {
            "code": code,
            "period": gran.value,
            "items": items,
            "total": len(items),
            "source": "parquet",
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

    from data.fallback import with_sina_fallback

    target = {
        "000001": "SH",
        "399001": "SZ",
        "000300": "CSI300",
    }

    def _east() -> tuple[Any, str]:
        import akshare as ak  # 延迟 import，启动时不付出代价

        df = ak.stock_zh_index_spot_em(symbol="沪深重要指数")
        return df, "east_money"

    def _sina() -> tuple[Any, str]:
        import akshare as ak

        df = ak.stock_zh_index_spot_sina()
        return df, "sina"

    items: list[dict[str, Any]] = []
    note: str | None = None
    try:
        df, source = with_sina_fallback(
            primary=_east, fallback=_sina, label="market.indexes",
        )
        if df is not None and not df.empty:
            for _, row in df.iterrows():
                raw_code = str(row.get("代码") or "")
                # 新浪 code 形如 "sh000001" → 剥前缀
                code = (
                    raw_code.replace("sh", "").replace("sz", "").replace("bj", "")
                    if source == "sina" else raw_code
                ).zfill(6)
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
        if source != "east_money":
            note = "sina_fallback"
    except Exception as exc:  # noqa: BLE001
        logger.warning("AKShare 指数拉取失败（含 sina fallback）: %s", exc)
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
    summary="watchlist 滚动报价（最新价 + 当日涨跌幅）",
)
def get_ticker() -> Envelope:
    """供顶部 TickerTape 使用：watchlist 每只 + 当日涨跌幅。

    数据优先级（解决盘中 daily 未更新就返回上交易日旧价的 bug）：
    1. ``data/intraday/5min/{code}.parquet`` 今日最后一根 close → "现价"
    2. ``data/daily/{code}.parquet`` 最后一根 close → fallback "现价"
    用 daily 倒数第二根 close 作为 prev_close 算 change_pct。

    若本地缺数据，change_pct 返回 None；前端用 "—" 显示。
    多吐 ``intraday: bool`` 标记当前价是否取自 intraday。
    """
    items: list[dict[str, Any]] = []
    for w in _read_watchlist():
        code = w["code"]
        # daily：取 prev_close（上交易日 close）+ 兜底 last_close + last_date
        daily_last: float | None = None
        prev_close: float | None = None
        daily_last_date = ""
        f = DAILY_DIR / f"{code}.parquet"
        if f.exists():
            try:
                df = pd.read_parquet(f, columns=["date", "close"])
                if len(df) >= 1:
                    daily_last = float(df["close"].iloc[-1])
                    daily_last_date = pd.Timestamp(df["date"].iloc[-1]).strftime(
                        "%Y-%m-%d"
                    )
                if len(df) >= 2:
                    prev_close = float(df["close"].iloc[-2])
            except Exception as exc:  # noqa: BLE001
                logger.warning("ticker 读取 %s 失败: %s", f, exc)

        # intraday：盘中实时价（如有）
        intra_close, intra_date = _intraday_today_close(code)
        is_intraday = intra_close is not None and intra_date > daily_last_date

        if is_intraday:
            last_close = intra_close
            last_date = intra_date
            # change_pct vs daily 最后一根 close（即上交易日收盘）
            base_for_pct = daily_last
        else:
            last_close = daily_last
            last_date = daily_last_date
            # change_pct vs daily 倒数第二根（标准 daily 涨跌幅口径）
            base_for_pct = prev_close

        change_pct: float | None = None
        if last_close is not None and base_for_pct not in (None, 0):
            change_pct = (last_close - base_for_pct) / base_for_pct * 100

        items.append(
            {
                "code": code,
                "name": w.get("name") or "",
                "market": w.get("market", "ASHARE"),
                "last_close": last_close,
                "change_pct": change_pct,
                "last_date": last_date,
                "intraday": is_intraday,
            }
        )
    return success({"items": items, "total": len(items)})


@router.get(
    "/stocks/search",
    response_model=Envelope,
    summary="股票模糊搜索（自动补全用）",
)
def search_stocks(
    q: str = Query(..., min_length=1, max_length=32, description="代码 6 位前缀或名称片段"),
    limit: int = Query(20, ge=1, le=100),
) -> Envelope:
    """按 ``code`` 前缀 或 ``name`` 子串匹配，返回建议列表.

    数据源：``data/stock_names.py`` 的全 A 名册（24h 缓存 + AKShare 远端）。
    返回顺序：code 前缀匹配优先 → name 包含匹配。
    """

    from data.stock_names import get_name_map

    raw = q.strip()
    if not raw:
        return success({"items": [], "total": 0})

    name_map = get_name_map() or {}
    is_digit = raw.isdigit()

    code_hits: list[dict[str, str]] = []
    name_hits: list[dict[str, str]] = []
    for code, name in name_map.items():
        if is_digit:
            if code.startswith(raw):
                code_hits.append({"code": code, "name": name or ""})
        else:
            if raw in (name or ""):
                name_hits.append({"code": code, "name": name or ""})
        if len(code_hits) + len(name_hits) >= limit * 4:
            break

    code_hits.sort(key=lambda x: x["code"])
    name_hits.sort(key=lambda x: x["name"])
    merged = (code_hits + name_hits)[:limit]
    return success({"items": merged, "total": len(merged)})


@router.get(
    "/stocks/lookup",
    response_model=Envelope,
    summary="按 code 精确查名称（添加自选自动补全用）",
)
def lookup_stock(
    code: str = Query(..., min_length=1, max_length=10),
) -> Envelope:
    """精确匹配 ``code`` 返回 ``{code, name}``；找不到时 ``name`` 为空."""

    from data.stock_names import get_name, get_name_map

    code = code.strip()
    if not code.isdigit() or len(code) != 6:
        raise APIError("code 需为 6 位数字", code=Code.INVALID_INPUT)

    name = get_name(code) or get_name_map().get(code) or ""
    return success({"code": code, "name": name})


@router.get(
    "/stocks/cached", response_model=Envelope, summary="本地已缓存股票列表"
)
def list_cached_stocks(
    limit: int = Query(100, ge=1, le=2000),
    offset: int = Query(0, ge=0),
) -> Envelope:
    """分页返回 ``data/daily/*.parquet`` 的元信息.

    每文件需读 parquet 头取 last_close/last_date，5500+ 全量扫描代价较大；
    本端点对**当前 limit/offset 切片** 内的文件才解析，避免无谓 IO。
    ``total`` 来自目录内 .parquet 文件总数。
    """
    if not DAILY_DIR.exists():
        return success({"items": [], "total": 0, "limit": limit, "offset": offset})

    # 名称解析：先 AKShare 全 A 股名册（24h 缓存，失败容忍）；再 watchlist；
    # 都没有就空字符串 — 前端用代码兜底显示。
    from data.stock_names import get_name_map

    name_map = get_name_map()
    # _read_watchlist() 已 lazy 回填 sector；这里直接拿 (code → name, sector) 双映射
    wl_items = _read_watchlist()
    watchlist_names = {
        it["code"]: it.get("name") or "" for it in wl_items
    }
    watchlist_sectors = {
        it["code"]: it.get("sector") or "" for it in wl_items
    }

    all_files = sorted(DAILY_DIR.glob("*.parquet"))
    total = len(all_files)
    page_files = all_files[offset : offset + limit]

    # 仅对**当前页面 + 不在 watchlist sector**的代码同步拉一次行业，
    # 利用 fetch_stock_industry 内置 24h TTL；空串也被缓存，不会反复请求。
    from data.fetcher import fetch_stock_industry

    items: list[dict[str, Any]] = []
    for f in page_files:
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
        # 名称优先级：AKShare 全市场 > watchlist 配置 > 空
        name = name_map.get(code) or watchlist_names.get(code, "") or ""
        # 板块优先级：watchlist 已知 > AKShare 拉取（24h 缓存） > 空
        sector = watchlist_sectors.get(code, "") or fetch_stock_industry(code)
        items.append(
            {
                "code": code,
                "name": name,
                "sector": sector,
                "rows": row_count,
                "last_close": last_close,
                "last_date": last_date,
                "size_bytes": f.stat().st_size,
            }
        )
    return success(
        {"items": items, "total": total, "limit": limit, "offset": offset}
    )


@router.delete(
    "/stocks/cached/{code}",
    response_model=Envelope,
    summary="删除单只本地缓存（``data/daily/<code>.parquet``）",
)
def delete_cached_stock(code: str) -> Envelope:
    """删除 ``data/daily/<code>.parquet``；不存在时返回 404.

    仅删除本地缓存文件，不影响 watchlist；下次需要数据时通过 ``/api/data/refresh``
    重新拉取即可。
    """

    if not code.isdigit() or len(code) != 6:
        raise APIError("code 需为 6 位数字", code=Code.INVALID_INPUT)
    target = DAILY_DIR / f"{code}.parquet"
    if not target.exists():
        raise APIError(f"未找到本地缓存 {code}", code=Code.NOT_FOUND)
    try:
        target.unlink()
    except OSError as exc:
        logger.warning("删除缓存文件失败 %s: %s", target, exc)
        raise APIError(f"删除失败: {exc!s}", code=Code.INTERNAL_ERROR) from exc
    logger.info("已删除本地缓存 %s", target)
    return success({"code": code, "deleted": True})


# ---------------------------------------------------------------------- #
# 个股资讯 / 公告 / 财报（前端 AI 个股分析详情用；与 LLM 工具共享 JSONCache）
# ---------------------------------------------------------------------- #
@router.get(
    "/stocks/{code}/news",
    response_model=Envelope,
    summary="个股资讯 + 公告（合并）",
)
def stock_news(
    code: str,
    days: int = Query(14, ge=1, le=30, description="回溯天数"),
) -> Envelope:
    """近 ``days`` 天的资讯与公告（来源 stock_news_em + 巨潮）.

    与 LLM tool ``get_stock_news`` 共用 ``JSONCache("stock_news", ttl=1h)``，
    所以 LLM 调用过的代码再走 HTTP 是直接命中缓存。
    """
    if not code.isdigit() or len(code) != 6:
        raise APIError("code 需为 6 位数字", code=Code.INVALID_INPUT)

    from data import news_fetcher
    from data.cache import JSONCache

    cache = JSONCache("stock_news", ttl_seconds=60 * 60)
    cache_key = f"{code}__{days}"
    try:
        data = cache.get_or_fetch(
            cache_key,
            lambda: news_fetcher.fetch_stock_news(code, days=days),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("stock_news(%s) 失败", code)
        raise APIError(f"AKShare 调用失败: {exc!s}", code=Code.TASK_FAILED) from exc
    return success(data)


@router.get(
    "/stocks/{code}/financials",
    response_model=Envelope,
    summary="最近 4 期核心财报指标（收入 / 利润 / ROE / 毛利率…）",
)
def stock_financials(code: str) -> Envelope:
    """与 LLM tool ``get_company_financials`` 共用 ``JSONCache("financials", ttl=4h)``."""
    if not code.isdigit() or len(code) != 6:
        raise APIError("code 需为 6 位数字", code=Code.INVALID_INPUT)

    from data import news_fetcher
    from data.cache import JSONCache

    cache = JSONCache("financials", ttl_seconds=4 * 3600)
    try:
        data = cache.get_or_fetch(
            code,
            lambda: news_fetcher.fetch_company_financials(code),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("stock_financials(%s) 失败", code)
        raise APIError(f"AKShare 调用失败: {exc!s}", code=Code.TASK_FAILED) from exc
    return success(data)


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
    """统一从 SQLite 读 watchlist；首次启动会自动从 ``config.yaml`` seed.

    Side effect: 对 sector 为空且 market=ASHARE 的条目，**惰性**从 AKShare
    拉行业并 update DB（只回填一次；下次直接读，不再请求）。失败/拿不到 → 留空。
    """
    from data.watchlist_store import get_default_store

    store = get_default_store()
    raw = store.list_all()
    items: list[dict[str, Any]] = []
    for it in raw:
        sector = it["sector"] or ""
        if not sector and (it["market"] or "ASHARE").upper() == "ASHARE":
            sector = _resolve_and_persist_sector(store, it["code"])
        items.append(
            {
                "code": it["code"],
                "name": it["name"],
                "market": it["market"],
                "sector": sector,
            }
        )
    return items


def _resolve_and_persist_sector(store: Any, code: str) -> str:
    """为 ``code`` 从 AKShare 拉行业并写回 DB；失败容忍返回空串.

    用进程级 TTL 缓存 (data.fetcher._INDUSTRY_CACHE) 避免重复请求；DB 持久化
    保证 lazy 回填只发生一次。
    """
    try:
        from data.fetcher import fetch_stock_industry

        industry = fetch_stock_industry(code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("fetch_stock_industry(%s) 异常: %s", code, exc)
        return ""
    if not industry:
        return ""
    try:
        store.update(code, sector=industry)
    except Exception as exc:  # noqa: BLE001
        logger.warning("回填 sector 到 watchlist 失败 (%s): %s", code, exc)
    return industry
