"""行情数据获取.

封装 AKShare 接口，提供统一的重试、列名规范化以及
macOS Clash TUN 模式下的 curl 子进程回退。
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from datetime import datetime
from functools import wraps
from typing import Any, TypeVar

import akshare as ak
import pandas as pd

from config.settings import get_settings
from data.granularity import Granularity

logger = logging.getLogger(__name__)

T = TypeVar("T")

# AKShare 中 stock_zh_a_hist 返回的中文列 → 英文规范列名
_DAILY_COLUMN_MAP: dict[str, str] = {
    "日期": "date",
    "股票代码": "code",
    "开盘": "open",
    "收盘": "close",
    "最高": "high",
    "最低": "low",
    "成交量": "volume",
    "成交额": "amount",
    "振幅": "amplitude",
    "涨跌幅": "change_pct",
    "涨跌额": "change_amount",
    "换手率": "turnover",
}

# 日线最终输出列
_DAILY_OUTPUT_COLUMNS: list[str] = [
    "date",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "change_pct",
]

# 复权方式映射
_ADJUST_MAP = {
    "qfq": 1,   # 前复权
    "hfq": 2,   # 后复权
    "": 0,      # 不复权
}


def _retry(func: Callable[..., T]) -> Callable[..., T]:
    """指数退避重试装饰器，配置由 :class:`Settings` 提供."""

    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> T:
        settings = get_settings()
        last_exc: Exception | None = None
        for attempt in range(settings.akshare_max_retries):
            try:
                return func(*args, **kwargs)
            except Exception as exc:
                last_exc = exc
                wait = settings.akshare_retry_backoff * (2**attempt)
                logger.warning(
                    "调用 %s 失败 (第 %d/%d 次)，%.1fs 后重试: %s",
                    func.__name__,
                    attempt + 1,
                    settings.akshare_max_retries,
                    wait,
                    exc,
                )
                time.sleep(wait)
        assert last_exc is not None
        raise last_exc

    return wrapper


# ---------------------------------------------------------------------- #
# 股票列表
# ---------------------------------------------------------------------- #
@_retry
def _fetch_code_name() -> pd.DataFrame:
    """拉取全部 A 股代码和名称."""
    df = ak.stock_info_a_code_name()
    rename = {"代码": "code", "名称": "name"}
    df = df.rename(columns=rename)
    if "code" not in df.columns or "name" not in df.columns:
        raise RuntimeError(f"stock_info_a_code_name 返回的列不符合预期: {list(df.columns)}")
    return df[["code", "name"]].astype({"code": str, "name": str})


@_retry
def _fetch_industry_list() -> pd.DataFrame:
    """获取东财行业板块列表."""
    return ak.stock_board_industry_name_em()


@_retry
def _fetch_industry_constituents(industry_name: str) -> pd.DataFrame:
    """获取单个行业板块的成分股."""
    return ak.stock_board_industry_cons_em(symbol=industry_name)


def _build_industry_mapping() -> dict[str, str]:
    """构建 股票代码 → 行业名称 的映射表."""
    mapping: dict[str, str] = {}
    try:
        industries = _fetch_industry_list()
    except Exception as exc:
        logger.warning("获取行业列表失败，跳过行业映射: %s", exc)
        return mapping

    if "板块名称" not in industries.columns:
        logger.warning("行业列表返回字段异常: %s", list(industries.columns))
        return mapping

    for industry_name in industries["板块名称"]:
        try:
            cons = _fetch_industry_constituents(industry_name)
            if "代码" not in cons.columns:
                continue
            for code in cons["代码"].astype(str):
                mapping.setdefault(code, industry_name)
        except Exception as exc:
            logger.warning("获取行业 [%s] 成分股失败: %s", industry_name, exc)
    return mapping


def fetch_stock_list(with_industry: bool = True) -> pd.DataFrame:
    """获取全部 A 股列表.

    :param with_industry: 是否附带行业信息（耗时较长，默认开启）。
    :returns: DataFrame，列为 ``[code, name, industry, list_date]``。
    """
    logger.info("拉取 A 股代码与名称…")
    df = _fetch_code_name()

    if with_industry:
        logger.info("构建行业映射（遍历东财行业板块）…")
        mapping = _build_industry_mapping()
        df["industry"] = df["code"].map(mapping)
    else:
        df["industry"] = pd.NA

    df["list_date"] = pd.NaT
    df = df[["code", "name", "industry", "list_date"]].reset_index(drop=True)
    logger.info("A 股列表共 %d 条", len(df))
    return df


# ---------------------------------------------------------------------- #
# 日线行情
# ---------------------------------------------------------------------- #
def _get_market_prefix(stock_code: str) -> str:
    """根据股票代码返回新浪市场前缀.

    - 60xxxx → sh (上海主板)
    - 68xxxx → sh (科创板)
    - 00xxxx → sz (深圳主板)
    - 30xxxx → sz (创业板)
    - 4xxxxx → bj (北交所)
    """
    if stock_code.startswith(("6",)):
        return "sh"
    elif stock_code.startswith(("0", "3")):
        return "sz"
    else:
        return "bj"


def _sina_symbol(stock_code: str) -> str:
    """返回带市场前缀的股票代码，供新浪 API 使用."""
    return f"{_get_market_prefix(stock_code)}{stock_code}"


@_retry
def fetch_daily(
    stock_code: str,
    start_date: str,
    end_date: str,
    adjust: str = "qfq",
) -> pd.DataFrame:
    """获取单只股票的日线行情（默认前复权）.

    数据源：新浪财经（经 AKShare 封装），在 macOS Clash TUN 环境下也可用。

    :param stock_code: 6 位 A 股代码，例如 ``"600519"``、``"000001"``。
    :param start_date: 起始日期，格式 ``"YYYYMMDD"``。
    :param end_date: 结束日期，格式 ``"YYYYMMDD"``。
    :param adjust: 复权方式，``"qfq"`` / ``"hfq"`` / ``""``。
    :returns: DataFrame，列为
        ``[date, open, high, low, close, volume, amount, change_pct]``，
        按日期升序排列。
    """
    if not stock_code or not stock_code.isdigit() or len(stock_code) != 6:
        raise ValueError(f"非法的 A 股代码: {stock_code!r}")

    symbol = _sina_symbol(stock_code)
    raw = ak.stock_zh_a_daily(
        symbol=symbol,
        adjust=adjust,
        start_date=start_date,
        end_date=end_date,
    )

    if raw is None or raw.empty:
        logger.warning("股票 %s 在 %s ~ %s 区间无数据", stock_code, start_date, end_date)
        return pd.DataFrame(columns=_DAILY_OUTPUT_COLUMNS)

    # 新浪接口返回英文列名，直接可用
    # 列: [date, open, high, low, close, volume, amount, outstanding_share, turnover]
    df = raw.copy()
    df["date"] = pd.to_datetime(df["date"])
    df["change_pct"] = df["close"].pct_change() * 100.0
    # 首行 change_pct 为 NaN，填充 0
    df["change_pct"] = df["change_pct"].fillna(0.0).round(2)

    df = df[_DAILY_OUTPUT_COLUMNS].sort_values("date").reset_index(drop=True)
    return df


# ---------------------------------------------------------------------- #
# 多粒度（含分钟级）拉取 —— Sprint 16
# ---------------------------------------------------------------------- #
_INTRADAY_OUTPUT_COLUMNS: list[str] = [
    "date",      # 时间戳（bar 起始时刻）
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "change_pct",
]

_INTRADAY_COLUMN_MAP: dict[str, str] = {
    "时间": "date",
    "开盘": "open",
    "收盘": "close",
    "最高": "high",
    "最低": "low",
    "涨跌幅": "change_pct",
    "成交量": "volume",
    "成交额": "amount",
}


@_retry
def _fetch_intraday(
    stock_code: str,
    granularity: Granularity,
    start_datetime: str,
    end_datetime: str,
    adjust: str = "qfq",
) -> pd.DataFrame:
    """拉单只股票的分钟级 K 线（AKShare ``stock_zh_a_hist_min_em``）.

    :param granularity: 必须是分钟级（``MIN_*``）
    :param start_datetime / end_datetime: ``YYYY-MM-DD HH:MM:SS`` 格式
    :returns: 标准化 DataFrame，列见 :data:`_INTRADAY_OUTPUT_COLUMNS`
    """
    if granularity == Granularity.DAILY:
        raise ValueError("DAILY 请走 fetch_daily / fetch_kline(...,DAILY)")

    raw = ak.stock_zh_a_hist_min_em(
        symbol=stock_code,
        period=granularity.akshare_period,
        start_date=start_datetime,
        end_date=end_datetime,
        adjust=adjust,
    )

    if raw is None or raw.empty:
        logger.warning(
            "%s %s 在 %s ~ %s 区间无数据",
            stock_code, granularity.value, start_datetime, end_datetime,
        )
        return pd.DataFrame(columns=_INTRADAY_OUTPUT_COLUMNS)

    df = raw.rename(columns=_INTRADAY_COLUMN_MAP).copy()
    df["date"] = pd.to_datetime(df["date"])
    # 兜底：极少数情况 change_pct 为 NaN（首条 bar），填 0
    if "change_pct" in df.columns:
        df["change_pct"] = pd.to_numeric(
            df["change_pct"], errors="coerce"
        ).fillna(0.0).round(3)
    else:
        df["change_pct"] = 0.0

    # 部分粒度 amount 字段可能缺失（极少见）—— 兜底
    if "amount" not in df.columns:
        df["amount"] = 0.0

    df = (
        df[_INTRADAY_OUTPUT_COLUMNS]
        .sort_values("date")
        .reset_index(drop=True)
    )
    return df


def fetch_kline(
    stock_code: str,
    *,
    granularity: Granularity = Granularity.DAILY,
    start_date: str,
    end_date: str,
    adjust: str = "qfq",
) -> pd.DataFrame:
    """统一行情拉取入口（日线 + 分钟级），Sprint 16 替代旧 :func:`fetch_daily`.

    :param stock_code: 6 位代码
    :param granularity: ``Granularity.DAILY`` / ``MIN_5`` 等
    :param start_date / end_date:
        - DAILY: ``YYYYMMDD`` 格式
        - 分钟级: ``YYYY-MM-DD`` 或 ``YYYY-MM-DD HH:MM:SS``（自动补 09:30:00 / 15:00:00）
    :param adjust: ``qfq`` / ``hfq`` / ``""``
    :returns: 标准化 DataFrame，列至少包含
        ``[date, open, high, low, close, volume, amount, change_pct]``，按时间升序
    """
    if not stock_code or not stock_code.isdigit() or len(stock_code) != 6:
        raise ValueError(f"非法的 A 股代码: {stock_code!r}")

    if granularity == Granularity.DAILY:
        return fetch_daily(
            stock_code,
            start_date=start_date,
            end_date=end_date,
            adjust=adjust,
        )

    # 分钟级：补全时分秒
    def _ensure_dt(s: str, default_time: str) -> str:
        if " " in s:
            return s
        # 用户传 "2026-05-04" → 补 09:30:00 / 15:00:00
        if "-" not in s and len(s) == 8:
            # YYYYMMDD → YYYY-MM-DD
            s = f"{s[:4]}-{s[4:6]}-{s[6:]}"
        return f"{s} {default_time}"

    start_dt = _ensure_dt(start_date, "09:30:00")
    end_dt = _ensure_dt(end_date, "15:00:00")
    return _fetch_intraday(
        stock_code,
        granularity=granularity,
        start_datetime=start_dt,
        end_datetime=end_dt,
        adjust=adjust,
    )


# ---------------------------------------------------------------------- #
# 个股『所属行业』(stock_individual_info_em) — 进程级 TTL 缓存
# ---------------------------------------------------------------------- #
# AKShare stock_individual_info_em(symbol=code) 返回的 DataFrame
# 含 [item, value] 双列，item 含『行业』『所属行业』等字段。
# 该接口在 macOS 多线程下不安全（mini_racer 死锁），调用方须同步调用。
_INDUSTRY_CACHE: dict[str, tuple[str, float]] = {}
_INDUSTRY_TTL_SEC: float = 24 * 3600  # 24h


def fetch_stock_industry(code: str) -> str:
    """从 akshare stock_individual_info_em 取『所属行业』.

    Args:
        code: 6 位 A 股代码（如 "600519"）；不合法则返回空串。

    Returns:
        行业名（如 "酿酒行业"）；任何失败 / 解析不到都返回 ""。

    Note:
        - 进程级 TTL=24h 内存缓存，避免对同一 code 反复请求。
        - 永不抛异常 — 调用方可放心在循环中调用。
    """
    if not isinstance(code, str) or not code.isdigit() or len(code) != 6:
        return ""
    now = time.time()
    hit = _INDUSTRY_CACHE.get(code)
    if hit is not None and (now - hit[1]) < _INDUSTRY_TTL_SEC:
        return hit[0]
    industry = ""
    try:
        df = ak.stock_individual_info_em(symbol=code)
        if df is not None and not df.empty:
            cols = list(df.columns)
            if "item" in cols and "value" in cols:
                kv = df[["item", "value"]]
            else:
                kv = df.iloc[:, :2]
                kv.columns = ["item", "value"]
            kv_map = {str(r["item"]): r["value"] for _, r in kv.iterrows()}
            raw = kv_map.get("行业") or kv_map.get("所属行业") or ""
            if raw is not None and not (
                isinstance(raw, float) and pd.isna(raw)
            ):
                industry = str(raw).strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning("fetch_stock_industry(%s) 失败: %s", code, exc)
        industry = ""
    # 哪怕拉到空串也缓存，避免坏码反复打 AKShare
    _INDUSTRY_CACHE[code] = (industry, now)
    return industry


def reset_industry_cache() -> None:
    """测试 fixture 用 — 清空 industry 缓存."""
    _INDUSTRY_CACHE.clear()


# ---------------------------------------------------------------------- #
# 实时最新价（盘中近实时 / 盘后定格收盘价）
# ---------------------------------------------------------------------- #
# 数据源：``ak.stock_zh_a_minute(symbol="sh600506", period="1")`` —— 新浪 1min
# 接口，**包含 15:00 集合竞价收盘价**（intraday 5min parquet 只到 14:55，
# 拿不到最终收盘）。普通日内任意时刻调用都返回到当前分钟。
#
# 30s 内存缓存：刷新页面 / 多账户拉同股不会反复打 sina。
_REALTIME_CACHE: dict[str, tuple[float | None, float]] = {}
_REALTIME_TTL_SEC: float = 30.0


def _fetch_realtime_hq_sina_full(code: str) -> dict[str, float] | None:
    """主源完整 quote：返回 ``{"current": ..., "prev_close": ..., "open": ...}``.

    hq_str 字段 (sina 标准, 0-indexed)::

        0=名称, 1=今开, 2=昨收, 3=当前价, 4=最高, 5=最低, ...

    全部字段必须 finite + > 0 才返回；任何字段坏 → None.
    """
    try:
        import httpx
        symbol = _sina_symbol(code)
        url = f"https://hq.sinajs.cn/list={symbol}"
        r = httpx.get(
            url,
            headers={"Referer": "https://finance.sina.com.cn"},
            timeout=3,
        )
        if r.status_code != 200:
            return None
        text = r.text
        eq = text.find('="')
        if eq < 0:
            return None
        body = text[eq + 2 :].rstrip(';\n').rstrip('"')
        fields = body.split(",")
        if len(fields) < 4:
            return None
        try:
            current = float(fields[3])
            prev_close = float(fields[2])
            open_px = float(fields[1])
        except ValueError:
            return None
        if not (math.isfinite(current) and current > 0):
            return None
        if not (math.isfinite(prev_close) and prev_close > 0):
            return None
        return {
            "current": current,
            "prev_close": prev_close,
            "open": open_px if math.isfinite(open_px) and open_px > 0 else current,
        }
    except Exception as exc:  # noqa: BLE001
        logger.debug("fetch_realtime_hq_sina_full(%s) 失败: %s", code, exc)
        return None


def _fetch_realtime_hq_sina(code: str) -> float | None:
    """主源：sina ``hq.sinajs.cn/list=`` —— 仅返回当前价；详 :func:`_fetch_realtime_hq_sina_full`."""
    quote = _fetch_realtime_hq_sina_full(code)
    return quote["current"] if quote else None


def fetch_realtime_quote(code: str) -> dict[str, float] | None:
    """返回 ``{current, prev_close, open}``；30s 缓存；失败返回 None.

    供「当日盈亏」按持仓 (current - prev_close) × qty 精确计算用，
    不再依赖滞后的 daily snapshot.
    """
    if not isinstance(code, str) or not code.isdigit() or len(code) != 6:
        return None
    now = time.time()
    hit = _QUOTE_CACHE.get(code)
    if hit is not None and (now - hit[1]) < _REALTIME_TTL_SEC:
        return hit[0]
    quote = _fetch_realtime_hq_sina_full(code)
    _QUOTE_CACHE[code] = (quote, now)
    return quote


_QUOTE_CACHE: dict[str, tuple[dict[str, float] | None, float]] = {}


def _fetch_realtime_akshare(code: str) -> float | None:
    """Fallback：akshare ``stock_zh_a_minute``，部分股票主源失败时备用."""
    try:
        symbol = _sina_symbol(code)
        df = ak.stock_zh_a_minute(symbol=symbol, period="1", adjust="qfq")
        if df is None or df.empty or "close" not in df.columns:
            return None
        raw = float(df["close"].iloc[-1])
        if math.isfinite(raw) and raw > 0:
            return raw
        return None
    except Exception as exc:  # noqa: BLE001
        logger.debug("fetch_realtime_akshare(%s) 失败: %s", code, exc)
        return None


def fetch_realtime_close(code: str) -> float | None:
    """返回 ``code`` 当前最新成交价（盘中实时 / 盘后定格收盘）；失败返回 ``None``.

    Args:
        code: 6 位 A 股代码（不合法返回 None）。

    Note:
        - 30s 内存缓存
        - **主源**: sina ``hq.sinajs.cn``（最稳）
        - **Fallback**: akshare ``stock_zh_a_minute``（某些股票主源失败兜底）
        - 永不抛异常
    """
    if not isinstance(code, str) or not code.isdigit() or len(code) != 6:
        return None
    now = time.time()
    hit = _REALTIME_CACHE.get(code)
    if hit is not None and (now - hit[1]) < _REALTIME_TTL_SEC:
        return hit[0]

    price = _fetch_realtime_hq_sina(code)
    if price is None:
        price = _fetch_realtime_akshare(code)
        if price is None:
            logger.debug("fetch_realtime_close(%s) 两路全失败", code)

    _REALTIME_CACHE[code] = (price, now)
    return price


def reset_realtime_cache() -> None:
    """测试 fixture 用 — 清空 realtime 缓存."""
    _REALTIME_CACHE.clear()
    _QUOTE_CACHE.clear()
