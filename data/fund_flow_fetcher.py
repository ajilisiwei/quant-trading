"""Sprint 18 Phase B M1 · 资金流向 fetcher（北向 + 个股 + 板块 + 大盘）.

包装 AKShare 资金流向接口：
- ``stock_hsgt_fund_flow_summary_em``：沪深港通当日汇总
- ``stock_hsgt_hist_em``：北向历史净流入
- ``stock_hsgt_hold_stock_em``：北向持股个股明细
- ``stock_individual_fund_flow_rank``：个股资金流入排行
- ``stock_individual_fund_flow``：单股资金流向历史
- ``stock_market_fund_flow``：大盘资金流向
- ``stock_sector_fund_flow_rank``：板块资金流排名

衍生：
- ``north_flow_today``：北向今日 + 5 日 + 趋势判断
- ``main_money_flow_top``：主力净流入 Top N
- ``sector_money_flow_top``：板块资金净流入 Top N
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from data.fallback import is_connection_error, with_sina_fallback
from data.zt_pool_fetcher import _df_to_records, _iso_date, _normalize_date

logger = logging.getLogger(__name__)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
FUND_FLOW_DIR = PROJECT_ROOT / "data" / "fund_flow"


# ---------------------------------------------------------------------- #
# 数据结构
# ---------------------------------------------------------------------- #
@dataclass
class NorthFlowDay:
    """北向资金当日 + 近 5 日."""

    date: str                                   # ISO YYYY-MM-DD
    today_net_inflow_yi: float | None = None    # 当日北向净流入（亿元）
    sh_net_inflow_yi: float | None = None       # 沪股通净流入
    sz_net_inflow_yi: float | None = None       # 深股通净流入
    last_5d_net_inflow_yi: float | None = None  # 近 5 个交易日累计
    trend: str = "unknown"                      # 加仓/减仓/震荡
    raw_summary: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    source: str = "akshare/stock_hsgt_*_em"

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "today_net_inflow_yi": self.today_net_inflow_yi,
            "sh_net_inflow_yi": self.sh_net_inflow_yi,
            "sz_net_inflow_yi": self.sz_net_inflow_yi,
            "last_5d_net_inflow_yi": self.last_5d_net_inflow_yi,
            "trend": self.trend,
            "raw_summary": self.raw_summary,
            "error": self.error,
            "source": self.source,
        }


@dataclass
class IndividualFlowDay:
    """个股资金流入排行（当日全市场 ~5000 股）."""

    date: str
    items: list[dict[str, Any]] = field(default_factory=list)
    source: str = "akshare/stock_individual_fund_flow_rank"
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "total": len(self.items),
            "items": self.items[:50],  # JSON 序列化时只吐前 50（节省）
            "source": self.source,
            "error": self.error,
        }


@dataclass
class SectorFlowDay:
    """板块资金流排名."""

    date: str
    items: list[dict[str, Any]] = field(default_factory=list)
    source: str = "akshare/stock_sector_fund_flow_rank"
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "total": len(self.items),
            "items": self.items,
            "source": self.source,
            "error": self.error,
        }


# ---------------------------------------------------------------------- #
# 北向资金
# ---------------------------------------------------------------------- #
def fetch_north_flow_today(d: date | str | None = None) -> NorthFlowDay:
    """北向资金当日汇总 + 近 5 日累计 + 趋势判断.

    数据源：``stock_hsgt_fund_flow_summary_em`` + ``stock_hsgt_hist_em``。
    """
    iso = _iso_date(d)
    out = NorthFlowDay(date=iso)

    # 1. 当日汇总
    try:
        import akshare as ak

        df = ak.stock_hsgt_fund_flow_summary_em()
        if df is not None and not df.empty:
            out.raw_summary = _df_to_records(df)
            # akshare 返回 4 行：沪股通(北向) / 港股通沪 / 深股通(北向) / 港股通深
            # 我们只关心『北向』两条
            for row in out.raw_summary:
                if str(row.get("资金方向", "")) != "北向":
                    continue
                board = str(row.get("板块", ""))
                inflow = row.get("成交净买额")
                if inflow is None or pd.isna(inflow):
                    continue
                if "沪" in board:
                    out.sh_net_inflow_yi = float(inflow)
                elif "深" in board:
                    out.sz_net_inflow_yi = float(inflow)
            if out.sh_net_inflow_yi is not None and out.sz_net_inflow_yi is not None:
                out.today_net_inflow_yi = out.sh_net_inflow_yi + out.sz_net_inflow_yi
            elif out.sh_net_inflow_yi is not None:
                out.today_net_inflow_yi = out.sh_net_inflow_yi
            elif out.sz_net_inflow_yi is not None:
                out.today_net_inflow_yi = out.sz_net_inflow_yi
    except Exception as exc:  # noqa: BLE001
        out.error = f"summary_em: {type(exc).__name__}: {str(exc)[:120]}"
        logger.warning("北向当日汇总失败: %s", exc)

    # 2. 近 5 日累计 + 趋势
    try:
        import akshare as ak

        # 北向 = 北上资金；symbol 参数不同版本签名差异
        try:
            hist = ak.stock_hsgt_hist_em(symbol="北向资金")
        except Exception:  # noqa: BLE001
            hist = ak.stock_hsgt_hist_em()
        if hist is not None and not hist.empty:
            # 取最近 5 行
            recent = hist.tail(5)
            # 北向 hist 字段名因 akshare 版本而异：『当日资金流入』/
            # 『资金流入』/『净流入』/『净买额』
            net_col = next(
                (c for c in recent.columns
                 if "净流入" in c or "净买额" in c or "资金流入" in c),
                None,
            )
            if net_col:
                # 单位通常是亿
                series = pd.to_numeric(recent[net_col], errors="coerce").dropna()
                if len(series) > 0:
                    total = float(series.sum())
                    out.last_5d_net_inflow_yi = total
                    pos_days = (series > 0).sum()
                    if pos_days >= 4:
                        out.trend = "持续加仓"
                    elif pos_days >= 3:
                        out.trend = "倾向加仓"
                    elif pos_days <= 1:
                        out.trend = "持续减仓"
                    elif pos_days <= 2:
                        out.trend = "倾向减仓"
                    else:
                        out.trend = "震荡"
    except Exception as exc:  # noqa: BLE001
        if out.error is None:
            out.error = ""
        out.error += f" hist_em: {type(exc).__name__}: {str(exc)[:120]}"
        logger.warning("北向近 5 日累计失败: %s", exc)

    return out


# ---------------------------------------------------------------------- #
# 个股资金流向
# ---------------------------------------------------------------------- #
def fetch_individual_flow(
    d: date | str | None = None, indicator: str = "今日",
) -> IndividualFlowDay:
    """个股资金流入排行（全市场，约 5000 行）.

    :param indicator: ``今日`` / ``3日`` / ``5日`` / ``10日``

    Note:
        新浪源没有等价的全市场主力净流入排行；东财失败时仅打降级 log，
        返回 ``items=[]`` + ``error`` + ``source`` 标记，上游按"暂无数据"显示。
    """
    iso = _iso_date(d)
    out = IndividualFlowDay(date=iso)
    try:
        import akshare as ak

        df = ak.stock_individual_fund_flow_rank(indicator=indicator)
        out.items = _df_to_records(df)
    except Exception as exc:  # noqa: BLE001
        out.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        if is_connection_error(exc):
            logger.info(
                "east_money[individual_flow] connection failed, no sina equivalent → "
                "degraded empty: %s", exc,
            )
            out.source = "east_money(unreachable)/no_sina_equiv"
        else:
            logger.warning("fetch_individual_flow(%s) 失败: %s", indicator, exc)
    return out


def _safe_main_net(it: dict[str, Any]) -> float | None:
    """从 record 取『今日主力净流入-净额』并强转 float；'-' / None / NaN → None."""
    v = it.get("今日主力净流入-净额")
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if pd.isna(f):
        return None
    return f


def main_money_flow_top(flow: IndividualFlowDay, n: int = 20) -> list[dict[str, Any]]:
    """主力资金净流入 Top N（按『今日主力净流入-净额』降序）."""
    typed = [(it, _safe_main_net(it)) for it in flow.items]
    typed = [(it, v) for it, v in typed if v is not None]
    typed.sort(key=lambda x: x[1], reverse=True)
    return [it for it, _ in typed[:n]]


def main_money_flow_bottom(flow: IndividualFlowDay, n: int = 20) -> list[dict[str, Any]]:
    """主力资金净流出 Top N（按净流入升序，即流出最多）."""
    typed = [(it, _safe_main_net(it)) for it in flow.items]
    typed = [(it, v) for it, v in typed if v is not None]
    typed.sort(key=lambda x: x[1])
    return [it for it, _ in typed[:n]]


# ---------------------------------------------------------------------- #
# 板块资金流
# ---------------------------------------------------------------------- #
def fetch_sector_flow(
    d: date | str | None = None,
    indicator: str = "今日",
    sector_type: str = "行业资金流",
) -> SectorFlowDay:
    """板块资金流排名（东财主源 → 新浪 stock_sector_spot 兜底）.

    :param sector_type: ``行业资金流`` / ``概念资金流``

    Sina 兜底说明：
        - ``stock_sector_spot`` 只有实时快照（无 5日 / 10日 indicator）。
          当 ``indicator != "今日"`` 时 sina fallback 直接返回空 + degraded
          标记，避免假装拿到了历史窗口数据。
        - Sina 没有"主力净流入"概念；items 行的资金相关字段（净流入额、占比）
          填 None，仅保留板块名 + 涨跌幅 + 总成交额。下游 ``sector_money_flow_top``
          排序基准退化为成交额，UI 自行决定是否展示降级提示。
    """
    iso = _iso_date(d)
    out = SectorFlowDay(date=iso, source=f"akshare/stock_sector_fund_flow_rank({sector_type})")

    def _east() -> tuple[list[dict[str, Any]], str]:
        import akshare as ak

        df = ak.stock_sector_fund_flow_rank(
            indicator=indicator, sector_type=sector_type,
        )
        return _df_to_records(df), f"akshare/stock_sector_fund_flow_rank({sector_type})"

    def _sina() -> tuple[list[dict[str, Any]], str]:
        if indicator != "今日":
            logger.info(
                "sector_flow sina fallback skipped: indicator=%s 不支持非今日窗口",
                indicator,
            )
            return [], f"sina/no_window({indicator})"

        import akshare as ak

        sina_indicator = "新浪行业" if "行业" in sector_type else "概念"
        df = ak.stock_sector_spot(indicator=sina_indicator)
        if df is None or df.empty:
            return [], f"sina/stock_sector_spot({sina_indicator})/empty"
        # 行字段适配为下游可用 schema：保留中文 key 让 _sector_flow_item_to_model
        # 和 sector_money_flow_top 的 cand 列表能识别（"净流入"-等候选）。
        # Sina 无净流入额；填 None。把 总成交额 折成"亿"挂到 "今日主力净流入-净额"
        # 一列让排序仍有可比性 —— 但加 `_degraded_sina=True` 标志。
        records: list[dict[str, Any]] = []
        for _, row in df.iterrows():
            turnover = row.get("总成交额")
            try:
                turnover_yi = (
                    float(turnover) / 1e8 if turnover not in (None, "", "-")
                    else None
                )
            except (TypeError, ValueError):
                turnover_yi = None
            records.append({
                "名称": str(row.get("板块") or ""),
                "今日涨跌幅": row.get("涨跌幅"),
                "今日主力净流入-净额": None,  # Sina 没有
                "今日主力净流入-净占比": None,
                "成交额(亿)": turnover_yi,
                "_degraded_sina": True,
            })
        return records, f"sina/stock_sector_spot({sina_indicator})"

    try:
        items, src = with_sina_fallback(
            primary=_east,
            fallback=_sina,
            label=f"sector_flow:{sector_type}/{indicator}",
        )
        out.items = items
        out.source = src
    except Exception as exc:  # noqa: BLE001
        out.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        logger.warning("fetch_sector_flow 失败 %s/%s: %s", indicator, sector_type, exc)
    return out


def sector_money_flow_top(
    flow: SectorFlowDay, n: int = 5, ascending: bool = False,
) -> list[dict[str, Any]]:
    """板块资金净流入 Top N（默认降序：流入最多）.

    ``ascending=True`` 返回净流出最多 N 个。
    """
    # 找净流入字段（不同 indicator 字段名略有差异）
    items = []
    for it in flow.items:
        v = None
        for cand in (
            "今日主力净流入-净额", "主力净流入-净额", "今日主力净流入",
            "净流入", "净额",
        ):
            if cand in it and it[cand] is not None and not pd.isna(it[cand]):
                v = it[cand]
                break
        if v is None:
            continue
        it["_net_flow"] = float(v)
        items.append(it)
    items.sort(key=lambda x: x["_net_flow"], reverse=not ascending)
    return items[:n]


# ---------------------------------------------------------------------- #
# 落地（每类一个文件）
# ---------------------------------------------------------------------- #
def save_north_flow(flow: NorthFlowDay) -> Path:
    (FUND_FLOW_DIR / "north").mkdir(parents=True, exist_ok=True)
    path = FUND_FLOW_DIR / "north" / f"{flow.date}.json"
    import json

    path.write_text(
        json.dumps(flow.to_dict(), ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    logger.info("north_flow 已落盘: %s", path)
    return path


def _coerce_to_float(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """把 akshare 中混进 ``'-'``/空字符串等非数值的列强制转 float (errors='coerce')."""
    for c in columns:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def save_individual_flow(flow: IndividualFlowDay) -> Path:
    (FUND_FLOW_DIR / "individual").mkdir(parents=True, exist_ok=True)
    path = FUND_FLOW_DIR / "individual" / f"{flow.date}.parquet"
    if not flow.items:
        pd.DataFrame(columns=["_date"]).to_parquet(path, index=False)
        return path
    df = pd.DataFrame(flow.items)
    # akshare stock_individual_fund_flow_rank 返回中部分列对停牌 / 退市股
    # 写 '-'，必须强转 float 否则 parquet 类型混乱
    numeric_cols = [
        c for c in df.columns
        if c not in ("代码", "名称", "_date") and df[c].dtype == "object"
    ]
    df = _coerce_to_float(df, numeric_cols)
    df["_date"] = flow.date
    df.to_parquet(path, index=False)
    logger.info("individual_flow 已落盘: %s (%d 行)", path, len(flow.items))
    return path


def save_sector_flow(flow: SectorFlowDay, sector_type: str = "industry") -> Path:
    (FUND_FLOW_DIR / "sector").mkdir(parents=True, exist_ok=True)
    path = FUND_FLOW_DIR / "sector" / f"{flow.date}_{sector_type}.parquet"
    if not flow.items:
        pd.DataFrame(columns=["_date"]).to_parquet(path, index=False)
        return path
    df = pd.DataFrame(flow.items)
    # 同 individual：板块资金流也可能含 '-' 字符串
    numeric_cols = [
        c for c in df.columns
        if c not in ("名称", "_date", "_sector_type", "_net_flow")
        and df[c].dtype == "object"
    ]
    df = _coerce_to_float(df, numeric_cols)
    df["_date"] = flow.date
    df["_sector_type"] = sector_type
    df.to_parquet(path, index=False)
    logger.info("sector_flow 已落盘: %s (%d 行)", path, len(flow.items))
    return path


__all__ = [
    "NorthFlowDay",
    "IndividualFlowDay",
    "SectorFlowDay",
    "fetch_north_flow_today",
    "fetch_individual_flow",
    "fetch_sector_flow",
    "main_money_flow_top",
    "main_money_flow_bottom",
    "sector_money_flow_top",
    "save_north_flow",
    "save_individual_flow",
    "save_sector_flow",
    "FUND_FLOW_DIR",
]
