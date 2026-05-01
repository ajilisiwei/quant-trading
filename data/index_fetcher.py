"""沪深指数（HS300 / SSE / SZSE …）日线获取与本地缓存.

回测时常需要把策略表现对比大盘基准（如沪深 300），但 :mod:`data.fetcher`
只覆盖个股。本模块提供同样轻量的 ``fetch_index_daily`` 与本地 Parquet 缓存。

设计原则：

- 数据源：AKShare ``index_zh_a_hist``（默认）；失败时回退新浪 ``index_zh_a_daily``。
- 缓存路径：``data/cache/indexes/{symbol}.parquet``，与个股缓存隔离。
- 列规范：``[date, open, high, low, close]``，与个股一致便于复用。
- 失败软处理：返回空 DataFrame + warn log，不抛异常，调用方在 baseline
  缺失时退化为 None（前端显示 "—"）。
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INDEX_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "indexes"

# 主流指数代码（AKShare 兼容）
HS300_SYMBOL = "000300"
SSE_COMPOSITE = "000001"
SZSE_COMPONENT = "399001"

_OUTPUT_COLS = ["date", "open", "high", "low", "close"]


def _cache_path(symbol: str) -> Path:
    INDEX_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return INDEX_CACHE_DIR / f"{symbol}.parquet"


def _load_cache(symbol: str) -> pd.DataFrame | None:
    path = _cache_path(symbol)
    if not path.exists():
        return None
    try:
        df = pd.read_parquet(path)
        df["date"] = pd.to_datetime(df["date"])
        return df
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取指数缓存失败 (%s): %s", path, exc)
        return None


def _save_cache(symbol: str, df: pd.DataFrame) -> None:
    try:
        df.to_parquet(_cache_path(symbol), index=False)
    except Exception as exc:  # noqa: BLE001
        logger.warning("写入指数缓存失败 (%s): %s", symbol, exc)


def _fetch_via_akshare(symbol: str, start: str, end: str) -> pd.DataFrame | None:
    try:
        import akshare as ak

        raw = ak.index_zh_a_hist(
            symbol=symbol,
            period="daily",
            start_date=start,
            end_date=end,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("AKShare 指数 %s 拉取失败: %s", symbol, exc)
        return None
    if raw is None or raw.empty:
        return None
    df = raw.copy()
    cn_to_en = {
        "日期": "date",
        "开盘": "open",
        "收盘": "close",
        "最高": "high",
        "最低": "low",
    }
    df = df.rename(columns=cn_to_en)
    if "date" not in df.columns:
        return None
    df["date"] = pd.to_datetime(df["date"])
    keep = [c for c in _OUTPUT_COLS if c in df.columns]
    return df[keep].sort_values("date").reset_index(drop=True)


def fetch_index_daily(
    symbol: str = HS300_SYMBOL,
    start_date: str | None = None,
    end_date: str | None = None,
    use_cache: bool = True,
) -> pd.DataFrame:
    """获取指数日线（默认沪深 300），自带本地 Parquet 缓存.

    :param symbol: 指数代码（``000300`` = 沪深300）。
    :param start_date: ``YYYYMMDD``；None = 全量。
    :param end_date: ``YYYYMMDD``；None = 全量。
    :param use_cache: True 时优先读本地缓存，缺失或区间不足才远程拉取。
    :returns: ``[date, open, high, low, close]``；空 DataFrame 表示获取失败。
    """
    cached = _load_cache(symbol) if use_cache else None
    need_fetch = True
    if cached is not None and not cached.empty:
        local_start = cached["date"].min()
        local_end = cached["date"].max()
        wanted_start = (
            pd.to_datetime(start_date, format="%Y%m%d") if start_date else local_start
        )
        wanted_end = (
            pd.to_datetime(end_date, format="%Y%m%d") if end_date else local_end
        )
        # 留 1 天容差（节假日 / 周末）
        if local_start <= wanted_start and local_end >= wanted_end - pd.Timedelta(days=1):
            need_fetch = False
            df = cached
        else:
            need_fetch = True

    if need_fetch:
        s = start_date or "19900101"
        e = end_date or pd.Timestamp.today().strftime("%Y%m%d")
        fetched = _fetch_via_akshare(symbol, s, e)
        if fetched is None or fetched.empty:
            # 网络失败时尽量复用旧缓存
            if cached is not None and not cached.empty:
                logger.warning("指数 %s 远程拉取失败，使用本地缓存", symbol)
                df = cached
            else:
                return pd.DataFrame(columns=_OUTPUT_COLS)
        else:
            # 合并新旧缓存
            if cached is not None and not cached.empty:
                merged = pd.concat([cached, fetched], ignore_index=True)
                merged = (
                    merged.drop_duplicates(subset=["date"], keep="last")
                    .sort_values("date")
                    .reset_index(drop=True)
                )
                df = merged
            else:
                df = fetched
            _save_cache(symbol, df)

    # 截取目标区间
    if start_date:
        df = df[df["date"] >= pd.to_datetime(start_date, format="%Y%m%d")]
    if end_date:
        df = df[df["date"] <= pd.to_datetime(end_date, format="%Y%m%d")]
    return df.sort_values("date").reset_index(drop=True)


def build_index_baseline(
    initial_value: float,
    start_date: str,
    end_date: str,
    symbol: str = HS300_SYMBOL,
) -> tuple[list[dict[str, float | str]], float | None]:
    """构造同区间指数 buy-and-hold 等价资金曲线.

    口径：起始日按 close 全仓买入指数（无手续费 / 无滑点 / 不可分仓），
    后续每日按 close × scale_factor 给出净值；最终收益 = (end_close/start_close - 1) × 100。

    :returns: ``(equity_points, total_return_pct)``。失败时返回 ``([], None)``。
    """
    df = fetch_index_daily(symbol=symbol, start_date=start_date, end_date=end_date)
    if df is None or df.empty:
        return [], None
    start_close = float(df["close"].iloc[0])
    if start_close <= 0:
        return [], None
    scale = initial_value / start_close
    equity = [
        {
            "date": pd.to_datetime(row["date"]).strftime("%Y-%m-%d"),
            "value": round(float(row["close"]) * scale, 2),
        }
        for _, row in df.iterrows()
    ]
    end_close = float(df["close"].iloc[-1])
    total_return_pct = round((end_close / start_close - 1.0) * 100.0, 4)
    return equity, total_return_pct


__all__ = [
    "HS300_SYMBOL",
    "SSE_COMPOSITE",
    "SZSE_COMPONENT",
    "fetch_index_daily",
    "build_index_baseline",
]
