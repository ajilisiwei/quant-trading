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

from data.fallback import is_connection_error, with_fallback_chain, with_sina_fallback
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
# 同花顺数字串解析（'23.26亿' / '-6043.55万' / '12.3' → 亿元 float）
# ---------------------------------------------------------------------- #
def _parse_money_to_yi(s: Any) -> float:
    """同花顺资金字段统一转 float（单位：亿元）.

    同花顺个股表的字符串规则：
    - 带 '亿' 后缀：``'23.26亿' → 23.26``
    - 带 '万' 后缀：``'-6043.55万' → -0.604355``
    - 无后缀（小额场景）：原始 **元**，需 /1e8 转亿：``'3877.00' → 3.877e-5``
    - 同花顺行业/概念净额是 float（单位已是亿，直接 passthrough）

    其它输入：
    - int/float：直接转 float（视为已是亿元）
    - None / 空串 / '--' / 'nan'：返回 0.0
    """
    if s is None:
        return 0.0
    if isinstance(s, (int, float)):
        try:
            f = float(s)
        except (TypeError, ValueError):
            return 0.0
        if pd.isna(f):
            return 0.0
        return f
    txt = str(s).strip()
    if not txt or txt in ("--", "nan", "None"):
        return 0.0
    sign = -1.0 if txt.startswith("-") else 1.0
    body = txt.lstrip("+-")
    try:
        if body.endswith("亿"):
            return sign * float(body[:-1])
        if body.endswith("万"):
            return sign * float(body[:-1]) / 10000.0
        # 无后缀：同花顺字符串路径下原始单位是元，转亿
        return sign * float(body) / 1e8
    except ValueError:
        return 0.0


def _ths_pct_to_float(s: Any) -> float | None:
    """同花顺 '297.20%' → 297.20；数字直接转；空/异常 → None."""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        try:
            f = float(s)
        except (TypeError, ValueError):
            return None
        return None if pd.isna(f) else f
    txt = str(s).strip().rstrip("%")
    if not txt or txt in ("--", "nan"):
        return None
    try:
        return float(txt)
    except ValueError:
        return None


def _ths_code_pad(code: Any) -> str:
    """同花顺股票代码可能是 int；统一 6 位 zfill 字符串."""
    if code is None:
        return ""
    txt = str(code).strip()
    if not txt:
        return ""
    return txt.zfill(6) if txt.isdigit() else txt


# ---------------------------------------------------------------------- #
# 个股资金流向
# ---------------------------------------------------------------------- #
def _fetch_individual_flow_east(indicator: str) -> tuple[list[dict[str, Any]], str]:
    """东财个股资金流入排行（主源）."""
    import akshare as ak

    df = ak.stock_individual_fund_flow_rank(indicator=indicator)
    return _df_to_records(df), "akshare/stock_individual_fund_flow_rank"


def _fetch_individual_flow_ths() -> tuple[list[dict[str, Any]], str]:
    """同花顺个股资金流（即时；5000+ 行）.

    字段映射 → 东财 schema（让上游 _flow_item_to_model / main_money_flow_top 通用）:
        股票代码 → 代码
        股票简称 → 名称
        最新价   → 最新价
        涨跌幅   → 今日涨跌幅（去掉 %）
        净额     → 今日主力净流入-净额（**单位：元**，与东财对齐）
        流入资金 → _ths_inflow_yi（辅助，亿元）
        流出资金 → _ths_outflow_yi（辅助，亿元）

    单位说明：
        东财原始数据 ``今日主力净流入-净额`` 单位是 **元**（上游 ``_flow_item_to_model``
        会调 ``_yi()`` 除 1e8 转亿）。为了让上游 schema 映射零修改，
        THS 这里把『净额』也存为元（``_parse_money_to_yi`` 结果 × 1e8）。

    Note:
        同花顺『净额』≠ 东财『主力净流入-净额』（同花顺无主力/散户拆分，
        是『流入资金 - 流出资金』，已含散户）。但作为东财不可用时的兜底，
        排序仍然能拉出"今日资金流最强 / 最弱"，UI 含义近似。
    """
    import akshare as ak

    df = ak.stock_fund_flow_individual(symbol="即时")
    if df is None or df.empty:
        return [], "ths/stock_fund_flow_individual/empty"
    records: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        net_yi = _parse_money_to_yi(row.get("净额"))
        records.append({
            "代码": _ths_code_pad(row.get("股票代码")),
            "名称": str(row.get("股票简称") or ""),
            "最新价": row.get("最新价"),
            "今日涨跌幅": _ths_pct_to_float(row.get("涨跌幅")),
            # 关键：上游 _yi() 会再除 1e8 → 这里乘 1e8 把亿还原成元
            "今日主力净流入-净额": net_yi * 1e8,
            "今日主力净流入-净占比": None,  # 同花顺无此字段
            "_ths_inflow_yi": _parse_money_to_yi(row.get("流入资金")),
            "_ths_outflow_yi": _parse_money_to_yi(row.get("流出资金")),
            "_degraded_ths": True,
        })
    return records, "ths/stock_fund_flow_individual"


def fetch_individual_flow(
    d: date | str | None = None, indicator: str = "今日",
) -> IndividualFlowDay:
    """个股资金流入排行（全市场，约 5000 行）.

    :param indicator: ``今日`` / ``3日`` / ``5日`` / ``10日``

    Fallback 链：
        1. 东财 ``stock_individual_fund_flow_rank``（主，含主力拆分）
        2. 同花顺 ``stock_fund_flow_individual`` 即时（兜底；仅 indicator='今日' 可用，
           且没有"主力"概念，用『净额』近似填）
        3. 全空 + degraded source 标记

    Note:
        新浪没有等价的全市场资金流排行接口。
    """
    iso = _iso_date(d)
    out = IndividualFlowDay(date=iso)

    def _east() -> tuple[list[dict[str, Any]], str]:
        return _fetch_individual_flow_east(indicator)

    def _ths() -> tuple[list[dict[str, Any]], str]:
        if indicator != "今日":
            logger.info(
                "individual_flow ths fallback skipped: indicator=%s 仅支持今日即时",
                indicator,
            )
            return [], f"ths/no_window({indicator})"
        return _fetch_individual_flow_ths()

    try:
        items, src = with_fallback_chain(
            sources=[("east_money", _east), ("ths", _ths)],
            label=f"individual_flow/{indicator}",
            skip_empty=True,
        )
        out.items = items
        out.source = src
        if not items:
            # 两个数据源都没拿到数据 → degraded（不算硬错误）
            out.source = (
                f"east_money(unreachable)/ths({src})/no_sina_equiv"
                if src else "east_money(unreachable)/ths(unreachable)/no_sina_equiv"
            )
            out.error = out.error or "all fallback sources returned empty"
    except Exception as exc:  # noqa: BLE001
        out.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        if is_connection_error(exc):
            logger.info(
                "individual_flow all sources connection failed → degraded empty: %s",
                exc,
            )
            out.source = "east_money(unreachable)/ths(unreachable)/no_sina_equiv"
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
def _fetch_sector_flow_ths(sector_type: str) -> tuple[list[dict[str, Any]], str]:
    """同花顺板块资金流（即时）.

    - 行业：``stock_fund_flow_industry``（90 行业）
    - 概念：``stock_fund_flow_concept``（387 概念）

    字段映射：
        行业       → 名称
        行业-涨跌幅 → 今日涨跌幅 (float)
        净额        → 今日主力净流入-净额（已是亿元 float）
        流入资金/流出资金 → _ths_inflow_yi / _ths_outflow_yi

    Note:
        同花顺『净额』≈ 净主动单（含散户），与东财『主力净流入』口径不同；
        但作为东财+新浪都不可用时的兜底，UI 排序结果近似可用。
    """
    import akshare as ak

    is_industry = "行业" in sector_type
    df = (
        ak.stock_fund_flow_industry(symbol="即时")
        if is_industry
        else ak.stock_fund_flow_concept(symbol="即时")
    )
    api_name = "stock_fund_flow_industry" if is_industry else "stock_fund_flow_concept"
    if df is None or df.empty:
        return [], f"ths/{api_name}/empty"

    records: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        # 同花顺行业/概念净额已是 float（单位亿）；上游 _yi() 会再除 1e8 → 乘 1e8 还原元
        net_yi = _parse_money_to_yi(row.get("净额"))
        change_pct = row.get("行业-涨跌幅")
        try:
            change_pct_f = (
                float(change_pct) if change_pct not in (None, "", "-") else None
            )
            if change_pct_f is not None and pd.isna(change_pct_f):
                change_pct_f = None
        except (TypeError, ValueError):
            change_pct_f = None
        records.append({
            "名称": str(row.get("行业") or ""),
            "今日涨跌幅": change_pct_f,
            # 与东财对齐存元，上游 _yi 再转亿
            "今日主力净流入-净额": net_yi * 1e8,
            "今日主力净流入-净占比": None,
            "_ths_inflow_yi": _parse_money_to_yi(row.get("流入资金")),
            "_ths_outflow_yi": _parse_money_to_yi(row.get("流出资金")),
            "_degraded_ths": True,
        })
    return records, f"ths/{api_name}"


def fetch_sector_flow(
    d: date | str | None = None,
    indicator: str = "今日",
    sector_type: str = "行业资金流",
) -> SectorFlowDay:
    """板块资金流排名（东财 → 新浪 → 同花顺 三档 fallback）.

    :param sector_type: ``行业资金流`` / ``概念资金流``

    Fallback 链：
        1. 东财 ``stock_sector_fund_flow_rank``（主源；完整主力拆分）
        2. 新浪 ``stock_sector_spot``（兜底；仅板块名+涨跌幅+成交额，无主力净额）
        3. 同花顺 ``stock_fund_flow_industry`` / ``stock_fund_flow_concept``
           （兜底；有『净额』可填充主力字段，仅 indicator='今日' 可用）

    Sina 兜底说明：
        - ``stock_sector_spot`` 只有实时快照（无 5日 / 10日 indicator）。
        - Sina 没有"主力净流入"概念；items 行的资金相关字段（净流入额、占比）
          填 None，仅保留板块名 + 涨跌幅 + 总成交额。

    THS 兜底说明：
        - 与 Sina 一样仅支持 indicator='今日'；行业/概念两接口分别覆盖。
        - 『净额』含散户，但 UI 排序近似可用，比 Sina 强（Sina 完全没有净额）。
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

    def _ths() -> tuple[list[dict[str, Any]], str]:
        if indicator != "今日":
            logger.info(
                "sector_flow ths fallback skipped: indicator=%s 仅支持今日即时",
                indicator,
            )
            return [], f"ths/no_window({indicator})"
        return _fetch_sector_flow_ths(sector_type)

    try:
        # 优先级调整：east → ths（含主力字段）→ sina（仅涨跌幅，无主力净额，
        # 仅用于兜底展示板块名）。sina 返回非空但主力字段全 None 会让上游
        # sector_money_flow_top 解析后是 0 项，所以 ths 必须在 sina 之前。
        items, src = with_fallback_chain(
            sources=[("east_money", _east), ("ths", _ths), ("sina", _sina)],
            label=f"sector_flow:{sector_type}/{indicator}",
            skip_empty=True,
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
