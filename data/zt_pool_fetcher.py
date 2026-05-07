"""Sprint 18 Phase B M1 · 涨停 / 跌停 / 炸板 / 强势 池数据 fetcher.

包装 AKShare 4 个 ``stock_zt_pool_*_em`` 接口：

- ``fetch_zt_pool(date)``   → 当日涨停股（含连板数 / 封板资金 / 炸板次数 / 行业）
- ``fetch_dt_pool(date)``   → 当日跌停股（含连续跌停 / 开板次数）
- ``fetch_zb_pool(date)``   → 当日炸板股（曾涨停后破板）
- ``fetch_strong_pool(date)`` → 强势股（涨幅靠前但未涨停）

每个返回 :class:`ZTPoolDay` / :class:`DTPoolDay` / :class:`ZBPoolDay` /
:class:`StrongPoolDay`，``items`` 是 dict[str, Any] 列表（pandas DataFrame
转 dict orient='records'，方便 JSON 序列化）。

落地：``data/zt_pool/{YYYY-MM-DD}.parquet``（单个 parquet 文件含 4 个
表，按 ``kind`` 列区分；首次以 zt 写入，其它 kind 走 append 合并）。
失败 fail-open：单源失败不抛异常，items=[] + error=str。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from data.cache import JSONCache

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 数据结构
# ---------------------------------------------------------------------- #
@dataclass
class ZTPoolDay:
    """单日涨停 / 跌停 / 炸板 / 强势 池."""

    date: str           # ISO YYYY-MM-DD
    kind: str           # zt / dt / zb / strong
    items: list[dict[str, Any]] = field(default_factory=list)
    source: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "kind": self.kind,
            "total": len(self.items),
            "items": self.items,
            "source": self.source,
            "error": self.error,
        }


# ---------------------------------------------------------------------- #
# 内部 helper
# ---------------------------------------------------------------------- #
def _normalize_date(d: date | str | None) -> str:
    """统一日期 → YYYYMMDD 字符串（akshare 风格）."""
    if d is None:
        return datetime.now().strftime("%Y%m%d")
    if isinstance(d, str):
        # 接受 YYYY-MM-DD 或 YYYYMMDD
        return d.replace("-", "")
    return d.strftime("%Y%m%d")


def _iso_date(d: date | str | None) -> str:
    s = _normalize_date(d)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def _df_to_records(
    df: pd.DataFrame | None, columns: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """DataFrame → list[dict]，NaN/Inf 安全清洗，限定列（可选）."""
    if df is None or df.empty:
        return []
    if columns:
        keep = [c for c in columns if c in df.columns]
        df = df[keep]
    # 把 NaN / Inf 转 None；datetime 转 ISO；其他保持原样
    out = []
    for _, row in df.iterrows():
        d: dict[str, Any] = {}
        for col, v in row.items():
            if v is None:
                d[col] = None
            elif isinstance(v, float):
                if pd.isna(v) or v in (float("inf"), float("-inf")):
                    d[col] = None
                else:
                    d[col] = float(v)
            elif isinstance(v, (int, bool)):
                d[col] = v
            elif isinstance(v, pd.Timestamp):
                d[col] = v.isoformat(timespec="seconds")
            else:
                d[col] = str(v)
        out.append(d)
    return out


# ---------------------------------------------------------------------- #
# Fetcher
# ---------------------------------------------------------------------- #
def fetch_zt_pool(d: date | str | None = None) -> ZTPoolDay:
    """涨停池 stock_zt_pool_em.

    返回字段（已确认 akshare 1.18.59）::
        序号 / 代码 / 名称 / 涨跌幅 / 最新价 / 成交额 / 流通市值 / 总市值 /
        换手率 / 封板资金 / 首次封板时间 / 最后封板时间 / 炸板次数 /
        涨停统计 / 连板数 / 所属行业
    """
    iso = _iso_date(d)
    yyyymmdd = _normalize_date(d)
    out = ZTPoolDay(date=iso, kind="zt", source="akshare/stock_zt_pool_em")
    try:
        import akshare as ak

        df = ak.stock_zt_pool_em(date=yyyymmdd)
        out.items = _df_to_records(df)
    except Exception as exc:  # noqa: BLE001
        out.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        logger.warning("fetch_zt_pool(%s) 失败: %s", yyyymmdd, exc)
    return out


def fetch_dt_pool(d: date | str | None = None) -> ZTPoolDay:
    """跌停池 stock_zt_pool_dtgc_em."""
    iso = _iso_date(d)
    yyyymmdd = _normalize_date(d)
    out = ZTPoolDay(date=iso, kind="dt", source="akshare/stock_zt_pool_dtgc_em")
    try:
        import akshare as ak

        df = ak.stock_zt_pool_dtgc_em(date=yyyymmdd)
        out.items = _df_to_records(df)
    except Exception as exc:  # noqa: BLE001
        out.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        logger.warning("fetch_dt_pool(%s) 失败: %s", yyyymmdd, exc)
    return out


def fetch_zb_pool(d: date | str | None = None) -> ZTPoolDay:
    """炸板池 stock_zt_pool_zbgc_em（曾涨停后破板）."""
    iso = _iso_date(d)
    yyyymmdd = _normalize_date(d)
    out = ZTPoolDay(date=iso, kind="zb", source="akshare/stock_zt_pool_zbgc_em")
    try:
        import akshare as ak

        df = ak.stock_zt_pool_zbgc_em(date=yyyymmdd)
        out.items = _df_to_records(df)
    except Exception as exc:  # noqa: BLE001
        out.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        logger.warning("fetch_zb_pool(%s) 失败: %s", yyyymmdd, exc)
    return out


def fetch_strong_pool(d: date | str | None = None) -> ZTPoolDay:
    """强势股 stock_zt_pool_strong_em（涨幅靠前但未涨停）."""
    iso = _iso_date(d)
    yyyymmdd = _normalize_date(d)
    out = ZTPoolDay(date=iso, kind="strong", source="akshare/stock_zt_pool_strong_em")
    try:
        import akshare as ak

        df = ak.stock_zt_pool_strong_em(date=yyyymmdd)
        out.items = _df_to_records(df)
    except Exception as exc:  # noqa: BLE001
        out.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        logger.warning("fetch_strong_pool(%s) 失败: %s", yyyymmdd, exc)
    return out


# ---------------------------------------------------------------------- #
# 衍生指标
# ---------------------------------------------------------------------- #
def lianban_ladder(zt: ZTPoolDay) -> dict[str, list[dict[str, Any]]]:
    """把涨停池按『连板数』分组，返回 {1板, 2板, 3板, 4板+} → 股票列表.

    用于 Web 连板梯队图 + 飞书推送『连板高度』视图。
    """
    ladder: dict[str, list[dict[str, Any]]] = {
        "1板": [], "2板": [], "3板": [], "4板+": [],
    }
    for it in zt.items:
        n = it.get("连板数")
        try:
            n = int(n) if n is not None else 1
        except (TypeError, ValueError):
            n = 1
        if n >= 4:
            ladder["4板+"].append(it)
        elif n == 3:
            ladder["3板"].append(it)
        elif n == 2:
            ladder["2板"].append(it)
        else:
            ladder["1板"].append(it)
    return ladder


def zb_rate(zt: ZTPoolDay, zb: ZTPoolDay) -> float | None:
    """炸板率 = 炸板数 / (涨停数 + 炸板数)，0~1.

    炸板率高 = 接力意愿低 / 板块情绪转弱。返回 None 表示数据不足。
    """
    n_zt = len(zt.items)
    n_zb = len(zb.items)
    total = n_zt + n_zb
    if total == 0:
        return None
    return n_zb / total


def industry_distribution(zt: ZTPoolDay) -> list[dict[str, Any]]:
    """涨停股按所属行业分组 → [{行业, 数量, 龙头股代码列表}]，按数量降序."""
    bucket: dict[str, list[dict[str, Any]]] = {}
    for it in zt.items:
        ind = str(it.get("所属行业") or "未分类")
        bucket.setdefault(ind, []).append(it)
    out = []
    for ind, stocks in bucket.items():
        # 按连板数降序，取前 3 作为龙头
        stocks_sorted = sorted(
            stocks,
            key=lambda s: (s.get("连板数") or 1, s.get("封板资金") or 0),
            reverse=True,
        )
        leaders = [
            {"code": s.get("代码"), "name": s.get("名称"), "lianban": s.get("连板数")}
            for s in stocks_sorted[:3]
        ]
        out.append({"industry": ind, "count": len(stocks), "leaders": leaders})
    out.sort(key=lambda x: x["count"], reverse=True)
    return out


# ---------------------------------------------------------------------- #
# Parquet 落地
# ---------------------------------------------------------------------- #
PROJECT_ROOT = Path(__file__).resolve().parent.parent
ZT_POOL_DIR = PROJECT_ROOT / "data" / "zt_pool"


def save_zt_pool_day(
    zt: ZTPoolDay, dt: ZTPoolDay, zb: ZTPoolDay, strong: ZTPoolDay,
) -> Path:
    """把当日 4 池合并落 parquet（kind 列区分）.

    返回写入的 parquet 路径。
    """
    ZT_POOL_DIR.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for pool in (zt, dt, zb, strong):
        for it in pool.items:
            row = dict(it)
            row["_date"] = pool.date
            row["_kind"] = pool.kind
            rows.append(row)
    if not rows:
        # 空也写一个空文件，标记『跑过 但没数据』
        path = ZT_POOL_DIR / f"{zt.date}.parquet"
        pd.DataFrame(columns=["_date", "_kind"]).to_parquet(path, index=False)
        logger.info("zt_pool 空数据落盘: %s", path)
        return path
    df = pd.DataFrame(rows)
    path = ZT_POOL_DIR / f"{zt.date}.parquet"
    df.to_parquet(path, index=False)
    logger.info(
        "zt_pool 已落盘: %s (zt=%d dt=%d zb=%d strong=%d)",
        path, len(zt.items), len(dt.items), len(zb.items), len(strong.items),
    )
    return path


def load_zt_pool_day(d: date | str) -> dict[str, ZTPoolDay]:
    """读已落盘的当日 parquet，返回 {kind: ZTPoolDay}."""
    iso = _iso_date(d)
    path = ZT_POOL_DIR / f"{iso}.parquet"
    if not path.exists():
        return {}
    df = pd.read_parquet(path)
    out: dict[str, ZTPoolDay] = {}
    for kind in ("zt", "dt", "zb", "strong"):
        sub = df[df["_kind"] == kind] if "_kind" in df.columns else df.iloc[0:0]
        items = []
        for _, row in sub.iterrows():
            d_dict = {k: v for k, v in row.items() if k not in ("_date", "_kind")}
            # NaN 安全清洗
            d_dict = {
                k: (None if isinstance(v, float) and pd.isna(v) else v)
                for k, v in d_dict.items()
            }
            items.append(d_dict)
        out[kind] = ZTPoolDay(
            date=iso, kind=kind, items=items,
            source=f"data/zt_pool/{iso}.parquet",
        )
    return out


__all__ = [
    "ZTPoolDay",
    "fetch_zt_pool",
    "fetch_dt_pool",
    "fetch_zb_pool",
    "fetch_strong_pool",
    "lianban_ladder",
    "zb_rate",
    "industry_distribution",
    "save_zt_pool_day",
    "load_zt_pool_day",
    "ZT_POOL_DIR",
]
