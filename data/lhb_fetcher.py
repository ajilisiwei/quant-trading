"""Sprint 18 Phase B M1 · 龙虎榜（LHB）数据 fetcher + 知名席位识别.

包装 AKShare 龙虎榜接口：
- ``stock_lhb_detail_em``：当日上榜股票 + 营业部明细
- ``stock_lhb_stock_detail_em``：单股龙虎榜历史
- ``stock_lhb_jgmmtj_em``：机构席位买卖统计

衍生能力：
- 加载 ``config/lhb_seats.yaml`` 知名席位白名单
- 对每条上榜记录标记 ``famous_seat`` 字段（章盟主 / 孙哥 / 机构专用 等）
- 按净买额排序输出 Top N
- 单股最近 N 次龙虎榜活动（含次日 / 5 日 / 10 日表现）
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from data.zt_pool_fetcher import _df_to_records, _iso_date, _normalize_date

logger = logging.getLogger(__name__)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
LHB_DIR = PROJECT_ROOT / "data" / "lhb"
LHB_SEATS_YAML = PROJECT_ROOT / "config" / "lhb_seats.yaml"


# ---------------------------------------------------------------------- #
# 数据结构
# ---------------------------------------------------------------------- #
@dataclass
class LHBSeat:
    """单条知名席位元数据."""

    name: str       # akshare 返回的营业部完整名称
    alias: str      # 江湖称号
    type: str       # 游资 / 机构 / 量化 / 外资
    style: str = ""
    risk: str = "mid"
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "alias": self.alias, "type": self.type,
            "style": self.style, "risk": self.risk, "note": self.note,
        }


@dataclass
class LHBDay:
    """单日龙虎榜全表."""

    date: str               # ISO YYYY-MM-DD（请求的目标日）
    items: list[dict[str, Any]] = field(default_factory=list)
    famous_seat_count: int = 0      # 含知名席位的上榜记录数
    source: str = "akshare/stock_lhb_detail_em"
    error: str | None = None
    # 实际命中的数据日期；fallback 启用且命中前一交易日时与 ``date`` 不同。
    # 上层（market_brief snapshot）用它给前端展示 "数据日期"。
    data_as_of: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "total": len(self.items),
            "famous_seat_count": self.famous_seat_count,
            "items": self.items,
            "source": self.source,
            "error": self.error,
            "data_as_of": self.data_as_of,
        }


# ---------------------------------------------------------------------- #
# 席位白名单加载（进程级单例缓存）
# ---------------------------------------------------------------------- #
_SEATS_CACHE: dict[str, LHBSeat] | None = None
_SEATS_LOADED_FROM: Path | None = None


def load_seats(yaml_path: Path | None = None) -> dict[str, LHBSeat]:
    """加载 ``config/lhb_seats.yaml`` → {seat_name_normalized: LHBSeat}.

    单例缓存；测试可传 ``yaml_path`` 强制重载。
    name 用 ``_normalize_seat_name`` 归一化做 key 便于 fuzzy 查找。
    """
    global _SEATS_CACHE, _SEATS_LOADED_FROM

    path = yaml_path or LHB_SEATS_YAML
    if _SEATS_CACHE is not None and _SEATS_LOADED_FROM == path:
        return _SEATS_CACHE

    seats: dict[str, LHBSeat] = {}
    if not path.exists():
        logger.warning("席位白名单文件不存在: %s", path)
        _SEATS_CACHE = seats
        _SEATS_LOADED_FROM = path
        return seats

    try:
        import yaml as _yaml

        raw = _yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("席位 yaml 解析失败 %s: %s", path, exc)
        _SEATS_CACHE = seats
        _SEATS_LOADED_FROM = path
        return seats

    for category in ("knowledge_money", "institutions", "quantitative"):
        for entry in raw.get(category) or []:
            try:
                seat = LHBSeat(
                    name=str(entry["name"]).strip(),
                    alias=str(entry.get("alias") or entry["name"]).strip(),
                    type=str(entry.get("type") or category).strip(),
                    style=str(entry.get("style") or "").strip(),
                    risk=str(entry.get("risk") or "mid").strip(),
                    note=str(entry.get("note") or "").strip(),
                )
                seats[_normalize_seat_name(seat.name)] = seat
            except Exception as exc:  # noqa: BLE001
                logger.warning("席位条目跳过（字段缺失）: %s -> %s", entry, exc)

    logger.info("加载席位白名单 %d 条 from %s", len(seats), path)
    _SEATS_CACHE = seats
    _SEATS_LOADED_FROM = path
    return seats


def reset_seats_cache() -> None:
    """测试用：清缓存让下次 load_seats 重读."""
    global _SEATS_CACHE, _SEATS_LOADED_FROM
    _SEATS_CACHE = None
    _SEATS_LOADED_FROM = None


def _normalize_seat_name(name: str) -> str:
    """归一化席位名（去空格 / 大写）便于 fuzzy match."""
    return "".join(name.upper().split())


def match_seat(text: str, seats: dict[str, LHBSeat] | None = None) -> LHBSeat | None:
    """在 text 里查任一已知席位（fuzzy contains），返回 LHBSeat 或 None.

    akshare 龙虎榜每条 record 的『上榜原因』有时会拼接多个营业部，
    用 contains 而非 exact match。优先匹配最长名称避免短前缀误命中。
    """
    if not text:
        return None
    seats = seats if seats is not None else load_seats()
    norm_text = _normalize_seat_name(text)
    # 按 name 长度倒序匹配（更长更具体）
    candidates = sorted(seats.values(), key=lambda s: -len(s.name))
    for seat in candidates:
        if _normalize_seat_name(seat.name) in norm_text:
            return seat
    return None


def _enrich_seats_from_stock_detail(
    code: str, yyyymmdd: str, seats: dict[str, LHBSeat],
) -> tuple[LHBSeat | None, list[dict[str, Any]]]:
    """单股调 stock_lhb_stock_detail_em 拿营业部明细 → fuzzy 匹配白名单.

    返回 ``(matched_seat, seat_rows)``：
    - matched_seat：当日命中白名单的第一个席位（按出现顺序，None=无）
    - seat_rows：所有营业部行 [{name, side, buy, sell, net, matched_alias}]，
      便于前端展开看席位级明细

    单股调用 ~1-2s + akshare 限流，pipeline 只对 Top N 调用控制总耗时.
    """
    seat_rows: list[dict[str, Any]] = []
    matched: LHBSeat | None = None
    try:
        import akshare as ak

        for flag in ("买入", "卖出"):
            try:
                df = ak.stock_lhb_stock_detail_em(
                    symbol=code, date=yyyymmdd, flag=flag,
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("lhb_stock_detail %s/%s/%s: %s", code, yyyymmdd, flag, exc)
                continue
            if df is None or df.empty:
                continue
            for _, row in df.iterrows():
                seat_name = str(row.get("交易营业部名称") or "")
                seat = match_seat(seat_name, seats)
                buy = row.get("买入金额")
                sell = row.get("卖出金额")
                net = row.get("净额")
                seat_rows.append({
                    "name": seat_name,
                    "side": flag,
                    "buy": float(buy) if buy is not None and not pd.isna(buy) else 0.0,
                    "sell": float(sell) if sell is not None and not pd.isna(sell) else 0.0,
                    "net": float(net) if net is not None and not pd.isna(net) else 0.0,
                    "matched_alias": seat.alias if seat else None,
                })
                if seat is not None and matched is None:
                    matched = seat
    except Exception as exc:  # noqa: BLE001
        logger.debug("enrich %s 整体失败: %s", code, exc)
    return matched, seat_rows


# ---------------------------------------------------------------------- #
# Fetcher
# ---------------------------------------------------------------------- #
def fetch_lhb_day(
    d: date | str | None = None,
    *,
    enrich_top_n: int = 0,
    fallback_to_last_trading: bool = False,
    fallback_max_days: int = 5,
) -> LHBDay:
    """当日龙虎榜.

    返回字段（已确认 akshare 1.18.59）::
        序号 / 代码 / 名称 / 上榜日 / 解读 / 收盘价 / 涨跌幅 /
        龙虎榜净买额 / 龙虎榜买入额 / 龙虎榜卖出额 / 龙虎榜成交额 /
        市场总成交额 / 净买额占总成交比 / 成交额占总成交比 / 换手率 /
        流通市值 / 上榜原因 / 上榜后1日 / 上榜后2日 / 上榜后5日 / 上榜后10日

    :param fallback_to_last_trading: 若目标日非交易日 / 当日 17:30 前 lhb
        尚未发布 → 自动向前回退最多 ``fallback_max_days`` 天找最近一个非
        空交易日。命中后 ``out.date`` 保留原请求日，``out.data_as_of`` 标
        实际数据日期。
    """
    iso = _iso_date(d)
    out = _fetch_lhb_for_iso(iso, enrich_top_n=enrich_top_n)
    out.date = iso  # 保留请求日

    # 启用 fallback 且当前结果为空（非交易日 / 盘前 / 真错误均回退）
    if fallback_to_last_trading and not out.items and not out.error:
        from datetime import date as _date_cls, datetime as _dt, timedelta

        # 解析回退起点
        try:
            cursor = _dt.strptime(iso, "%Y-%m-%d").date()
        except ValueError:
            return out

        try:
            from markets.calendar import AShareCalendar
            cal = AShareCalendar()
            is_trading = cal.is_trading_day
        except Exception:  # noqa: BLE001
            # 极端兜底：只过滤周末
            def is_trading(x: _date_cls) -> bool:
                return x.weekday() < 5

        for step in range(1, max(1, fallback_max_days) + 1):
            cand = cursor - timedelta(days=step)
            if not is_trading(cand):
                continue
            cand_iso = cand.isoformat()
            attempt = _fetch_lhb_for_iso(cand_iso, enrich_top_n=enrich_top_n)
            if attempt.items:
                attempt.date = iso  # 保留请求日
                attempt.data_as_of = cand_iso
                logger.info(
                    "fetch_lhb_day(%s) fallback 命中 %s (%d 条)",
                    iso, cand_iso, len(attempt.items),
                )
                return attempt
    return out


def _fetch_lhb_for_iso(iso: str, *, enrich_top_n: int = 0) -> LHBDay:
    """fetch + enrich 单日龙虎榜（不含 fallback；供 fetch_lhb_day 复用）."""
    yyyymmdd = iso.replace("-", "")
    out = LHBDay(date=iso, data_as_of=iso)
    try:
        import akshare as ak

        df = ak.stock_lhb_detail_em(start_date=yyyymmdd, end_date=yyyymmdd)
        # 当日尚未发布（如交易日 17:30 前）akshare 返回 None
        if df is None or (hasattr(df, "empty") and df.empty):
            out.items = []
            return out
        items = _df_to_records(df)
        seats = load_seats()
        for it in items:
            text = " ".join(
                str(it.get(k) or "")
                for k in ("解读", "上榜原因", "营业部名称")
            )
            seat = match_seat(text, seats)
            it["famous_seat"] = seat.to_dict() if seat else None
            it["seat_rows"] = []

        if enrich_top_n > 0 and items:
            ranked = sorted(
                enumerate(items),
                key=lambda iv: abs(iv[1].get("龙虎榜净买额") or 0),
                reverse=True,
            )
            for idx, it in ranked[:enrich_top_n]:
                code = str(it.get("代码") or "")
                if not code:
                    continue
                matched, rows = _enrich_seats_from_stock_detail(code, yyyymmdd, seats)
                items[idx]["seat_rows"] = rows
                if matched is not None and items[idx].get("famous_seat") is None:
                    items[idx]["famous_seat"] = matched.to_dict()

        out.items = items
        out.famous_seat_count = sum(1 for it in items if it.get("famous_seat"))
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        if "NoneType" in msg and "subscriptable" in msg:
            logger.info("fetch_lhb_day(%s): 龙虎榜当日尚未发布", yyyymmdd)
            return out
        out.error = f"{type(exc).__name__}: {msg[:200]}"
        logger.warning("fetch_lhb_day(%s) 失败: %s", yyyymmdd, exc)
    return out


def fetch_lhb_for_stock(
    code: str, recent_n: int = 30,
) -> dict[str, Any]:
    """单股最近 N 次龙虎榜历史（不依赖 date 参数）.

    用于个股详情页：『600506 最近 30 次上榜情况』。
    """
    out: dict[str, Any] = {
        "code": code, "items": [], "source": "akshare/stock_lhb_stock_detail_em",
        "error": None,
    }
    try:
        import akshare as ak

        df = ak.stock_lhb_stock_detail_em(symbol=code)
        if df is not None and len(df) > recent_n:
            df = df.head(recent_n)
        out["items"] = _df_to_records(df)
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        logger.warning("fetch_lhb_for_stock(%s) 失败: %s", code, exc)
    return out


# ---------------------------------------------------------------------- #
# 衍生指标
# ---------------------------------------------------------------------- #
def top_net_buy(lhb: LHBDay, n: int = 10) -> list[dict[str, Any]]:
    """按龙虎榜净买额排序 Top N（净买额 > 0 的上榜股）."""
    items = [it for it in lhb.items if (it.get("龙虎榜净买额") or 0) > 0]
    items.sort(key=lambda x: x.get("龙虎榜净买额") or 0, reverse=True)
    return items[:n]


def famous_seat_active_today(lhb: LHBDay) -> list[dict[str, Any]]:
    """返回当日有知名席位活动的所有上榜记录."""
    return [it for it in lhb.items if it.get("famous_seat")]


def institution_net_position(lhb: LHBDay) -> dict[str, float]:
    """机构席位（含 QFII / 北向）当日净买入 / 净卖出汇总."""
    net_buy = 0.0
    net_sell = 0.0
    for it in lhb.items:
        seat = it.get("famous_seat") or {}
        if seat.get("type") not in ("机构", "外资"):
            continue
        amount = it.get("龙虎榜净买额") or 0
        if amount > 0:
            net_buy += float(amount)
        else:
            net_sell += float(abs(amount))
    return {
        "institution_net_buy": net_buy,
        "institution_net_sell": net_sell,
        "institution_net_total": net_buy - net_sell,
    }


# ---------------------------------------------------------------------- #
# Parquet 落地
# ---------------------------------------------------------------------- #
def save_lhb_day(lhb: LHBDay) -> Path:
    LHB_DIR.mkdir(parents=True, exist_ok=True)
    iso = lhb.date
    path = LHB_DIR / f"{iso}.parquet"
    if not lhb.items:
        pd.DataFrame(columns=["_date"]).to_parquet(path, index=False)
        logger.info("lhb 空数据落盘: %s", path)
        return path
    rows = []
    for it in lhb.items:
        row = dict(it)
        # famous_seat dict 拍平为单字段 alias，避免 parquet nested 复杂度
        seat = row.pop("famous_seat", None)
        row["_date"] = iso
        row["famous_seat_alias"] = seat.get("alias") if seat else None
        row["famous_seat_type"] = seat.get("type") if seat else None
        row["famous_seat_risk"] = seat.get("risk") if seat else None
        rows.append(row)
    pd.DataFrame(rows).to_parquet(path, index=False)
    logger.info(
        "lhb 已落盘: %s (total=%d famous=%d)", path, len(lhb.items), lhb.famous_seat_count,
    )
    return path


def load_lhb_day(d: date | str) -> LHBDay:
    iso = _iso_date(d)
    path = LHB_DIR / f"{iso}.parquet"
    if not path.exists():
        return LHBDay(date=iso, items=[], source=f"missing:{path}")
    df = pd.read_parquet(path)
    items = []
    famous = 0
    for _, row in df.iterrows():
        d_dict = {k: v for k, v in row.items() if not k.startswith("_")
                  and not k.startswith("famous_seat_")}
        d_dict = {
            k: (None if isinstance(v, float) and pd.isna(v) else v)
            for k, v in d_dict.items()
        }
        if row.get("famous_seat_alias") and not pd.isna(row.get("famous_seat_alias")):
            d_dict["famous_seat"] = {
                "alias": row.get("famous_seat_alias"),
                "type": row.get("famous_seat_type"),
                "risk": row.get("famous_seat_risk"),
            }
            famous += 1
        else:
            d_dict["famous_seat"] = None
        items.append(d_dict)
    return LHBDay(
        date=iso, items=items, famous_seat_count=famous,
        source=f"data/lhb/{iso}.parquet",
    )


__all__ = [
    "LHBSeat",
    "LHBDay",
    "load_seats",
    "reset_seats_cache",
    "match_seat",
    "fetch_lhb_day",
    "fetch_lhb_for_stock",
    "top_net_buy",
    "famous_seat_active_today",
    "institution_net_position",
    "save_lhb_day",
    "load_lhb_day",
    "LHB_DIR",
    "LHB_SEATS_YAML",
]
