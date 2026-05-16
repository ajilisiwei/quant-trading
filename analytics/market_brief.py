"""Sprint 18 Phase B M2 · 市场速览聚合层.

负责把 M1 三件 fetcher 的产物（涨停四池 / 龙虎榜 / 资金流向）+ 实时大盘
/ 板块 / 财联社头条聚合成顶层 :class:`MarketBriefSnapshot`。

设计原则：

- **fail-open**：每个数据源独立 try/except，单源失败 → 在
  ``snapshot.sources_status`` 记 ``error: <msg>``，其它源正常返回
- **优先读 parquet 缓存**，不命中再 fetch（M1 fetcher 已落盘）
- **不调 LLM / 飞书**：M4 / M5 在外层加
- **不动 schema**：所有字段写入都映射到 ``analytics.market_brief_schema``
  里已锁定的 18 个 Pydantic 模型

落盘：``data/market_brief/{YYYY-MM-DD}.json``（Pydantic ``model_dump_json``）
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from utils.clock import now as clock_now

from analytics.market_brief_schema import (
    BoardItem,
    DTStock,
    FamousSeat,
    IndexSpot,
    IndustryHotItem,
    LHBStockItem,
    LHBView,
    LianbanLadderItem,
    MarketBreadth,
    MarketBriefSnapshot,
    NewsItem,
    NorthFlowView,
    SectorMoneyFlowItem,
    SentimentLabel,
    StockMoneyFlowItem,
    WatchObservationItem,
    ZTPoolView,
    ZTStock,
)
from data.fund_flow_fetcher import (
    FUND_FLOW_DIR,
    IndividualFlowDay,
    NorthFlowDay,
    SectorFlowDay,
    fetch_individual_flow,
    fetch_north_flow_today,
    fetch_sector_flow,
    main_money_flow_bottom,
    main_money_flow_top,
    save_individual_flow,
    sector_money_flow_top,
)
from data.lhb_fetcher import (
    LHBDay,
    famous_seat_active_today,
    fetch_lhb_day,
    institution_net_position,
    load_lhb_day,
    top_net_buy,
)
from data.zt_pool_fetcher import (
    ZT_POOL_DIR,
    ZTPoolDay,
    fetch_dt_pool,
    fetch_strong_pool,
    fetch_zb_pool,
    fetch_zt_pool,
    industry_distribution,
    lianban_ladder,
    load_zt_pool_day,
    zb_rate,
)

logger = logging.getLogger(__name__)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MARKET_BRIEF_DIR = PROJECT_ROOT / "data" / "market_brief"


# ---------------------------------------------------------------------- #
# 路径 helper
# ---------------------------------------------------------------------- #
def market_brief_path(d: date | str) -> Path:
    """单日 snapshot JSON 落盘路径."""
    iso = _iso(d)
    return MARKET_BRIEF_DIR / f"{iso}.json"


def _iso(d: date | str) -> str:
    if isinstance(d, str):
        # 接受 YYYY-MM-DD 或 YYYYMMDD
        s = d.replace("-", "")
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return d.isoformat()


# ---------------------------------------------------------------------- #
# 通用安全转换
# ---------------------------------------------------------------------- #
def _to_float(v: Any) -> float | None:
    """安全转 float：None / NaN / '-' / 不可解析 → None."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if pd.isna(f) or f in (float("inf"), float("-inf")):
        return None
    return f


def _to_int(v: Any, default: int = 0) -> int:
    f = _to_float(v)
    if f is None:
        return default
    return int(f)


def _yi(v: Any) -> float | None:
    """元 → 亿元."""
    f = _to_float(v)
    if f is None:
        return None
    return f / 1e8


# ---------------------------------------------------------------------- #
# zt_pool / dt_pool 字段映射
# ---------------------------------------------------------------------- #
def _zt_item_to_model(it: dict[str, Any]) -> ZTStock:
    """把 fetcher 返回的 dict（中文 key）映射到 ZTStock."""
    return ZTStock(
        code=str(it.get("代码") or it.get("code") or ""),
        name=str(it.get("名称") or it.get("name") or ""),
        change_pct=_to_float(it.get("涨跌幅") or it.get("change_pct")),
        last_price=_to_float(it.get("最新价") or it.get("last_price")),
        seal_amount_yi=_yi(it.get("封板资金")),
        first_seal_time=(str(it.get("首次封板时间")) if it.get("首次封板时间") else None),
        last_seal_time=(str(it.get("最后封板时间")) if it.get("最后封板时间") else None),
        zb_count=_to_int(it.get("炸板次数"), 0),
        lianban=_to_int(it.get("连板数"), 1),
        industry=(str(it.get("所属行业")) if it.get("所属行业") else None),
    )


def _dt_item_to_model(it: dict[str, Any]) -> DTStock:
    return DTStock(
        code=str(it.get("代码") or ""),
        name=str(it.get("名称") or ""),
        change_pct=_to_float(it.get("涨跌幅")),
        last_price=_to_float(it.get("最新价")),
        consecutive_dt=_to_int(it.get("连续跌停") or it.get("连板数"), 1),
        industry=(str(it.get("所属行业")) if it.get("所属行业") else None),
    )


def _ladder_to_models(ladder: dict[str, list[dict[str, Any]]]) -> list[LianbanLadderItem]:
    """连板梯队 → ``[LianbanLadderItem]``，按 4板+ → 1板 顺序."""
    order = ("4板+", "3板", "2板", "1板")
    out: list[LianbanLadderItem] = []
    for key in order:
        bucket = ladder.get(key) or []
        leaders = [_zt_item_to_model(it) for it in bucket]
        out.append(LianbanLadderItem(level=key, count=len(bucket), leaders=leaders))
    return out


def _industry_hot_to_models(rows: list[dict[str, Any]]) -> list[IndustryHotItem]:
    return [
        IndustryHotItem(
            industry=str(r.get("industry") or "未分类"),
            count=int(r.get("count") or 0),
            leaders=list(r.get("leaders") or []),
        )
        for r in rows
    ]


# ---------------------------------------------------------------------- #
# zt_pool 装填（含失败兜底）
# ---------------------------------------------------------------------- #
def _build_zt_section(
    target_iso: str, status: dict[str, str], *, force_refresh: bool = False,
) -> tuple[ZTPoolView, list[DTStock], dict[str, ZTPoolDay]]:
    """先读 parquet，失败 / 缺失再 fetch。返回 (zt_view, dt_models, raw_pools)."""
    zt_view = ZTPoolView()
    dt_list: list[DTStock] = []
    pools: dict[str, ZTPoolDay] = {}

    try:
        if not force_refresh:
            cached = load_zt_pool_day(target_iso)
            if cached and any(p.items for p in cached.values()):
                pools = cached
                status["zt_pool"] = "cached"
        if not pools:
            pools = {
                "zt": fetch_zt_pool(target_iso),
                "dt": fetch_dt_pool(target_iso),
                "zb": fetch_zb_pool(target_iso),
                "strong": fetch_strong_pool(target_iso),
            }
            errs = [p.error for p in pools.values() if p.error]
            if errs and not any(p.items for p in pools.values()):
                status["zt_pool"] = f"error: {errs[0]}"
            else:
                status["zt_pool"] = "ok" if not errs else f"partial: {errs[0]}"
    except Exception as exc:  # noqa: BLE001
        status["zt_pool"] = f"error: {exc}"
        logger.warning("zt_pool 段聚合失败: %s", exc)
        return zt_view, dt_list, {}

    zt_pool = pools.get("zt") or ZTPoolDay(date=target_iso, kind="zt")
    dt_pool = pools.get("dt") or ZTPoolDay(date=target_iso, kind="dt")

    try:
        items = [_zt_item_to_model(it) for it in zt_pool.items]
        ladder_raw = lianban_ladder(zt_pool)
        ladder = _ladder_to_models(ladder_raw)
        ind_dist = _industry_hot_to_models(industry_distribution(zt_pool))
        zt_view = ZTPoolView(
            total=len(items),
            items=items,
            ladder=ladder,
            industry_distribution=ind_dist,
        )
    except Exception as exc:  # noqa: BLE001
        status["zt_pool"] = f"transform_error: {exc}"
        logger.warning("zt_pool transform 失败: %s", exc)

    try:
        dt_list = [_dt_item_to_model(it) for it in dt_pool.items]
    except Exception as exc:  # noqa: BLE001
        status["dt_pool"] = f"error: {exc}"
        logger.warning("dt_pool transform 失败: %s", exc)

    return zt_view, dt_list, pools


# ---------------------------------------------------------------------- #
# 龙虎榜
# ---------------------------------------------------------------------- #
def _lhb_item_to_model(it: dict[str, Any]) -> LHBStockItem:
    famous_dict = it.get("famous_seat") or None
    famous: FamousSeat | None = None
    if famous_dict:
        try:
            famous = FamousSeat(
                alias=str(famous_dict.get("alias") or ""),
                type=str(famous_dict.get("type") or ""),
                risk=str(famous_dict.get("risk") or "mid"),
            )
        except Exception:  # noqa: BLE001
            famous = None
    return LHBStockItem(
        code=str(it.get("代码") or ""),
        name=str(it.get("名称") or ""),
        change_pct=_to_float(it.get("涨跌幅")),
        net_buy_yi=_yi(it.get("龙虎榜净买额")),
        reason=(str(it.get("上榜原因")) if it.get("上榜原因") else None),
        famous_seat=famous,
    )


def _build_lhb_section(
    target_iso: str, status: dict[str, str], *,
    enrich_top_n: int = 0, force_refresh: bool = False,
) -> LHBView:
    view = LHBView()
    try:
        lhb: LHBDay
        if not force_refresh:
            cached = load_lhb_day(target_iso)
            if cached.items:
                lhb = cached
                lhb.data_as_of = target_iso
                status["lhb"] = "cached"
            else:
                lhb = fetch_lhb_day(
                    target_iso, enrich_top_n=enrich_top_n,
                    fallback_to_last_trading=True,
                )
                status["lhb"] = "ok" if lhb.error is None else f"error: {lhb.error}"
        else:
            lhb = fetch_lhb_day(
                target_iso, enrich_top_n=enrich_top_n,
                fallback_to_last_trading=True,
            )
            status["lhb"] = "ok" if lhb.error is None else f"error: {lhb.error}"
    except Exception as exc:  # noqa: BLE001
        status["lhb"] = f"error: {exc}"
        logger.warning("lhb 段聚合失败: %s", exc)
        return view

    try:
        top = [_lhb_item_to_model(it) for it in top_net_buy(lhb, n=10)]
        famous = [_lhb_item_to_model(it) for it in famous_seat_active_today(lhb)]
        inst = institution_net_position(lhb)
        # data_as_of 标注：fallback 命中前一交易日时附说明（前端 Frame meta 显示）
        data_as_of = lhb.data_as_of or target_iso
        if data_as_of != target_iso:
            data_as_of = f"{data_as_of} (来自上一交易日)"
            status["lhb"] = f"ok (fallback to {lhb.data_as_of})"
        view = LHBView(
            total=len(lhb.items),
            famous_seat_count=lhb.famous_seat_count,
            institution_net_buy_yi=(_yi(inst.get("institution_net_buy")) or 0.0),
            institution_net_sell_yi=(_yi(inst.get("institution_net_sell")) or 0.0),
            top_net_buy=top,
            famous_seat_active=famous,
            data_as_of=data_as_of,
        )
    except Exception as exc:  # noqa: BLE001
        status["lhb"] = f"transform_error: {exc}"
        logger.warning("lhb transform 失败: %s", exc)
    return view


# ---------------------------------------------------------------------- #
# 资金流向
# ---------------------------------------------------------------------- #
def _load_individual_flow_cached(target_iso: str) -> IndividualFlowDay | None:
    path = FUND_FLOW_DIR / "individual" / f"{target_iso}.parquet"
    if not path.exists():
        return None
    try:
        df = pd.read_parquet(path)
        if df.empty or "代码" not in df.columns:
            return None
        items = [
            {k: (None if isinstance(v, float) and pd.isna(v) else v)
             for k, v in row.items() if not str(k).startswith("_")}
            for _, row in df.iterrows()
        ]
        return IndividualFlowDay(date=target_iso, items=items, source=f"cache:{path}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("读 individual_flow parquet 失败: %s", exc)
        return None


def _load_sector_flow_cached(target_iso: str, sector_type: str) -> SectorFlowDay | None:
    path = FUND_FLOW_DIR / "sector" / f"{target_iso}_{sector_type}.parquet"
    if not path.exists():
        return None
    try:
        df = pd.read_parquet(path)
        if df.empty or "名称" not in df.columns:
            return None
        items = [
            {k: (None if isinstance(v, float) and pd.isna(v) else v)
             for k, v in row.items() if not str(k).startswith("_")}
            for _, row in df.iterrows()
        ]
        return SectorFlowDay(date=target_iso, items=items, source=f"cache:{path}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("读 sector_flow parquet 失败: %s", exc)
        return None


def _load_north_flow_cached(target_iso: str) -> NorthFlowDay | None:
    path = FUND_FLOW_DIR / "north" / f"{target_iso}.json"
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return NorthFlowDay(
            date=target_iso,
            today_net_inflow_yi=raw.get("today_net_inflow_yi"),
            sh_net_inflow_yi=raw.get("sh_net_inflow_yi"),
            sz_net_inflow_yi=raw.get("sz_net_inflow_yi"),
            last_5d_net_inflow_yi=raw.get("last_5d_net_inflow_yi"),
            trend=str(raw.get("trend") or "unknown"),
            raw_summary=list(raw.get("raw_summary") or []),
            source=f"cache:{path}",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("读 north_flow json 失败: %s", exc)
        return None


def _flow_item_to_model(it: dict[str, Any]) -> StockMoneyFlowItem:
    return StockMoneyFlowItem(
        code=str(it.get("代码") or ""),
        name=str(it.get("名称") or ""),
        change_pct=_to_float(it.get("今日涨跌幅") or it.get("涨跌幅")),
        last_price=_to_float(it.get("最新价")),
        main_net_inflow_yi=_yi(it.get("今日主力净流入-净额")),
        main_net_inflow_pct=_to_float(it.get("今日主力净流入-净占比")),
    )


def _sector_flow_item_to_model(it: dict[str, Any]) -> SectorMoneyFlowItem:
    """板块资金流（来自 sector_money_flow_top 输出，含 _net_flow 字段）."""
    raw_net = it.get("_net_flow")
    if raw_net is None:
        for cand in (
            "今日主力净流入-净额", "主力净流入-净额", "今日主力净流入",
            "净流入", "净额",
        ):
            if it.get(cand) is not None:
                raw_net = it.get(cand)
                break
    net_yi = _yi(raw_net) or 0.0
    return SectorMoneyFlowItem(
        name=str(it.get("名称") or ""),
        net_flow_yi=net_yi,
        change_pct=_to_float(it.get("今日涨跌幅") or it.get("涨跌幅")),
    )


def _north_to_view(north: NorthFlowDay | None) -> NorthFlowView:
    if north is None:
        return NorthFlowView()
    return NorthFlowView(
        today_net_inflow_yi=north.today_net_inflow_yi,
        sh_net_inflow_yi=north.sh_net_inflow_yi,
        sz_net_inflow_yi=north.sz_net_inflow_yi,
        last_5d_net_inflow_yi=north.last_5d_net_inflow_yi,
        trend=north.trend or "unknown",
    )


def _build_fund_flow_section(
    target_iso: str, status: dict[str, str], *, force_refresh: bool = False,
) -> tuple[
    NorthFlowView,
    list[StockMoneyFlowItem],
    list[StockMoneyFlowItem],
    list[SectorMoneyFlowItem],
    list[SectorMoneyFlowItem],
]:
    """北向 + 主力 Top/Bottom + 板块 Top/Bottom（行业 + 概念合并）."""
    # ---- 北向 ---- #
    north_view = NorthFlowView()
    try:
        north = _load_north_flow_cached(target_iso) if not force_refresh else None
        if north is None:
            north = fetch_north_flow_today(target_iso)
            status["north_flow"] = "ok" if north.error is None else f"error: {north.error}"
        else:
            status["north_flow"] = "cached"
        north_view = _north_to_view(north)
    except Exception as exc:  # noqa: BLE001
        status["north_flow"] = f"error: {exc}"
        logger.warning("north_flow 失败: %s", exc)

    # ---- 主力净流入 Top / Bottom ---- #
    main_top: list[StockMoneyFlowItem] = []
    main_bot: list[StockMoneyFlowItem] = []
    try:
        flow = _load_individual_flow_cached(target_iso) if not force_refresh else None
        if flow is None:
            flow = fetch_individual_flow(target_iso)
            src = flow.source or ""
            if flow.error is None and flow.items:
                # 标注来源：east_money / ths / cached
                if "ths" in src:
                    status["individual_flow"] = "ok(ths)"
                elif "east_money" in src or "stock_individual_fund_flow_rank" in src:
                    status["individual_flow"] = "ok"
                else:
                    status["individual_flow"] = "ok"
            elif "no_sina_equiv" in src or "unreachable" in src:
                # 所有源都不可达；不当 error，标 degraded 让上游不报警
                status["individual_flow"] = "degraded (all sources unreachable)"
            else:
                status["individual_flow"] = f"error: {flow.error}"
            # 落盘以便 _build_observation_for_codes（M5 自选 join）下游复用
            if flow.error is None and flow.items:
                try:
                    save_individual_flow(flow)
                except Exception as save_exc:  # noqa: BLE001
                    logger.debug("individual_flow 落盘失败（不阻断）: %s", save_exc)
        else:
            status["individual_flow"] = "cached"
        if flow.items:
            main_top = [_flow_item_to_model(it) for it in main_money_flow_top(flow, n=20)]
            main_bot = [_flow_item_to_model(it) for it in main_money_flow_bottom(flow, n=20)]
    except Exception as exc:  # noqa: BLE001
        status["individual_flow"] = f"error: {exc}"
        logger.warning("individual_flow 失败: %s", exc)

    # ---- 板块（行业 + 概念合并 → Top 10 / Bottom 10） ---- #
    sector_top: list[SectorMoneyFlowItem] = []
    sector_bot: list[SectorMoneyFlowItem] = []
    try:
        ind_flow = _load_sector_flow_cached(target_iso, "industry") if not force_refresh else None
        if ind_flow is None:
            ind_flow = fetch_sector_flow(target_iso, sector_type="行业资金流")
        cpt_flow = _load_sector_flow_cached(target_iso, "concept") if not force_refresh else None
        if cpt_flow is None:
            cpt_flow = fetch_sector_flow(target_iso, sector_type="概念资金流")
        sector_top_raw = sector_money_flow_top(ind_flow, n=5) + sector_money_flow_top(cpt_flow, n=5)
        sector_bot_raw = sector_money_flow_top(ind_flow, n=5, ascending=True) + \
            sector_money_flow_top(cpt_flow, n=5, ascending=True)
        sector_top = [_sector_flow_item_to_model(it) for it in sector_top_raw]
        sector_bot = [_sector_flow_item_to_model(it) for it in sector_bot_raw]
        # 状态：以行业为主，concept 失败不致命；并标注来源（ths/sina/east_money）
        def _src_tag(src: str) -> str:
            if "ths" in src:
                return "ok(ths)"
            if "sina" in src:
                return "ok(sina)"
            return "ok"

        if ind_flow.error is None and cpt_flow.error is None:
            status["sector_flow"] = _src_tag(ind_flow.source or "")
        elif ind_flow.error and cpt_flow.error:
            status["sector_flow"] = f"error: {ind_flow.error}"
        else:
            status["sector_flow"] = "partial"
    except Exception as exc:  # noqa: BLE001
        status["sector_flow"] = f"error: {exc}"
        logger.warning("sector_flow 失败: %s", exc)

    return north_view, main_top, main_bot, sector_top, sector_bot


# ---------------------------------------------------------------------- #
# 行业 / 概念实时涨跌（akshare 实时接口）
# ---------------------------------------------------------------------- #
def _resolve_leader_code(leader_name: str | None) -> str | None:
    """领涨股名 → 6 位 code（用 ``data.stock_names`` 全市场反查）.

    AKShare 板块接口只给『领涨股票』中文名，缺 code；前端要跳 K 线就必须
    自带 code。这里走 stock_names 的 24h 缓存映射，失败 / 找不到 → None
    （前端 StockLink 看到 None 自动退化为纯文本）。
    """
    if not leader_name:
        return None
    try:
        from data.stock_names import get_name_map

        name_map = get_name_map()
        if not name_map:
            return None
        # 反向索引；重名时取第一个（A 股重名极少）
        for code, name in name_map.items():
            if name == leader_name:
                return code
    except Exception as exc:  # noqa: BLE001
        logger.debug("resolve_leader_code(%s) 失败: %s", leader_name, exc)
    return None


def _board_row_to_model(row: dict[str, Any]) -> BoardItem:
    leader_name = (
        str(row.get("领涨股票") or row.get("领涨股"))
        if row.get("领涨股票") or row.get("领涨股")
        else None
    )
    # row 里若已被 fetcher 提前填好 code，则直接采纳；否则反查 stock_names
    leader_code = (
        str(row.get("领涨股票-代码") or row.get("领涨股-代码"))
        if row.get("领涨股票-代码") or row.get("领涨股-代码")
        else _resolve_leader_code(leader_name)
    )
    return BoardItem(
        name=str(row.get("板块名称") or row.get("名称") or ""),
        change_pct=_to_float(row.get("涨跌幅")),
        leader_stock=leader_name,
        leader_code=leader_code,
        leader_change_pct=_to_float(row.get("领涨股票-涨跌幅") or row.get("领涨股-涨跌幅")),
        up_count=_to_int(row.get("上涨家数"), 0) or None,
        down_count=_to_int(row.get("下跌家数"), 0) or None,
    )


_BOARD_SINA_INDICATOR: dict[str, str] = {
    "stock_board_industry_name_em": "新浪行业",
    "stock_board_concept_name_em": "概念",
}


def _board_section_sina_fallback(
    fetch_name: str,
) -> pd.DataFrame | None:
    """新浪兜底：``ak.stock_sector_spot`` 返回行业/概念实时快照.

    Sina schema 与东财差异：
        - 板块名列名：``板块``（东财为 ``板块名称``）
        - 没有"上涨家数 / 下跌家数 / 领涨股票"等富字段
        - 多了"股票名称 / 个股-涨跌幅"作为"领涨股"近似

    为了让上游 ``_board_row_to_model`` 复用同一段代码，这里把 sina 字段
    映射成东财风格。
    """
    indicator = _BOARD_SINA_INDICATOR.get(fetch_name)
    if indicator is None:
        return None
    import akshare as ak

    df = ak.stock_sector_spot(indicator=indicator)
    if df is None or df.empty:
        return None
    df = df.copy()
    rename_map = {
        "板块": "板块名称",
        "股票名称": "领涨股票",
        "个股-涨跌幅": "领涨股票-涨跌幅",
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})
    # 把 sina 不存在的字段补 None，避免 KeyError
    for col in ("上涨家数", "下跌家数"):
        if col not in df.columns:
            df[col] = None
    return df


def _build_board_section(
    fetch_name: str, status_key: str, status: dict[str, str], top_n: int = 10,
) -> tuple[list[BoardItem], list[BoardItem], list[dict[str, Any]]]:
    """通用：调 ``ak.<fetch_name>``，返回 (top_gain, top_loss, raw_rows)。

    主源：东财 (``stock_board_industry_name_em`` / ``stock_board_concept_name_em``)。
    兜底：新浪 ``stock_sector_spot``（行业 / 概念实时快照，字段精简）。
    """
    from data.fallback import with_sina_fallback

    raw_rows: list[dict[str, Any]] = []

    def _east() -> tuple[pd.DataFrame | None, str]:
        import akshare as ak

        fn = getattr(ak, fetch_name)
        return fn(), "east_money"

    def _sina() -> tuple[pd.DataFrame | None, str]:
        return _board_section_sina_fallback(fetch_name), "sina"

    try:
        df, source = with_sina_fallback(
            primary=_east, fallback=_sina, label=fetch_name,
        )
        if df is None or df.empty:
            status[status_key] = "empty"
            return [], [], []
        raw_rows = df.to_dict(orient="records")
        # 涨跌幅排序
        df = df.copy()
        df["涨跌幅_num"] = pd.to_numeric(df.get("涨跌幅"), errors="coerce")
        df = df.dropna(subset=["涨跌幅_num"])
        gain = df.sort_values("涨跌幅_num", ascending=False).head(top_n)
        loss = df.sort_values("涨跌幅_num", ascending=True).head(top_n)
        gains = [_board_row_to_model(r) for r in gain.to_dict(orient="records")]
        losses = [_board_row_to_model(r) for r in loss.to_dict(orient="records")]
        status[status_key] = "ok" if source == "east_money" else "ok(sina)"
        return gains, losses, raw_rows
    except Exception as exc:  # noqa: BLE001
        status[status_key] = f"error: {exc}"
        logger.warning("%s 失败: %s", fetch_name, exc)
        return [], [], []


# ---------------------------------------------------------------------- #
# 大盘指数实时
# ---------------------------------------------------------------------- #
_INDEX_TARGETS: tuple[tuple[str, str], ...] = (
    ("000001", "上证指数"),
    ("399001", "深证成指"),
    ("399006", "创业板指"),
    ("000688", "科创50"),
)


def _build_indices_section(status: dict[str, str]) -> list[IndexSpot]:
    """大盘指数实时（东财 spot_em → 新浪 spot_sina 兜底）."""
    from data.fallback import with_sina_fallback

    out: list[IndexSpot] = []

    def _east() -> tuple[pd.DataFrame | None, str]:
        import akshare as ak

        df = ak.stock_zh_index_spot_em(symbol="指数成份")
        if df is None or df.empty:
            try:
                df = ak.stock_zh_index_spot_em()
            except Exception:  # noqa: BLE001
                df = None
        return df, "east_money"

    def _sina() -> tuple[pd.DataFrame | None, str]:
        import akshare as ak

        df = ak.stock_zh_index_spot_sina()
        return df, "sina"

    try:
        df, source = with_sina_fallback(
            primary=_east, fallback=_sina, label="indices",
        )
        if df is None or df.empty:
            status["indices"] = "empty"
            return out
        # 字段名兼容
        code_col = next((c for c in df.columns if c in ("代码", "code")), "代码")
        name_col = next((c for c in df.columns if c in ("名称", "name")), "名称")
        # Sina code 形如 "sh000001"，要剥前缀后再 match
        if source == "sina":
            df = df.copy()
            df[code_col] = df[code_col].astype(str).str.replace(
                r"^(sh|sz|bj)", "", regex=True,
            ).str.zfill(6)
        df_indexed = df.set_index(code_col, drop=False)
        for code, name in _INDEX_TARGETS:
            if code not in df_indexed.index:
                continue
            row = df_indexed.loc[code]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[0]
            out.append(IndexSpot(
                code=code,
                name=str(row.get(name_col) or name),
                close=_to_float(row.get("最新价") or row.get("close")),
                change_pct=_to_float(row.get("涨跌幅")),
                volume_yi=_yi(row.get("成交额")),
                amount_change_pct=_to_float(row.get("量比")),
            ))
        status["indices"] = "ok" if source == "east_money" else "ok(sina)"
    except Exception as exc:  # noqa: BLE001
        status["indices"] = f"error: {exc}"
        logger.warning("indices 失败: %s", exc)
    return out


# ---------------------------------------------------------------------- #
# 市场宽度
# ---------------------------------------------------------------------- #
def _build_breadth(
    pools: dict[str, ZTPoolDay],
    industry_rows: list[dict[str, Any]],
    status: dict[str, str],
) -> MarketBreadth:
    breadth = MarketBreadth()
    try:
        zt = pools.get("zt")
        dt = pools.get("dt")
        zb = pools.get("zb")
        breadth.zt_count = len(zt.items) if zt else 0
        breadth.dt_count = len(dt.items) if dt else 0
        breadth.zb_count = len(zb.items) if zb else 0
        if zt and zb:
            r = zb_rate(zt, zb)
            breadth.zb_rate_pct = (r * 100) if r is not None else None

        # 行业 advance/decline 估算：基于实时行业板块的『上涨家数』/『下跌家数』
        advance, decline = 0, 0
        for row in industry_rows:
            advance += _to_int(row.get("上涨家数"), 0)
            decline += _to_int(row.get("下跌家数"), 0)
        breadth.advance = advance
        breadth.decline = decline
        # flat 估算：A 股 ~5300 - advance - decline；为避免负数兜底
        flat = max(0, 5300 - advance - decline) if (advance + decline) > 0 else 0
        breadth.flat = flat
    except Exception as exc:  # noqa: BLE001
        status["market_breadth"] = f"error: {exc}"
        logger.warning("breadth 计算失败: %s", exc)
    return breadth


# ---------------------------------------------------------------------- #
# 头条新闻（财联社）
# ---------------------------------------------------------------------- #
def _build_headline_news(status: dict[str, str], limit: int = 5) -> list[NewsItem]:
    out: list[NewsItem] = []
    try:
        from data.news_fetcher import fetch_macro_news

        result = fetch_macro_news(category="policy", days=2)
        for it in (result.get("items") or [])[:limit]:
            out.append(NewsItem(
                title=str(it.get("title") or "")[:120],
                publish_at=(str(it.get("publish_at")) if it.get("publish_at") else None),
                summary=(str(it.get("summary")) if it.get("summary") else None),
                source=str(it.get("source") or "财联社"),
                url=(str(it.get("url")) if it.get("url") else None),
            ))
        status["headline_news"] = "ok" if out else "empty"
    except Exception as exc:  # noqa: BLE001
        status["headline_news"] = f"error: {exc}"
        logger.warning("headline_news 失败: %s", exc)
    return out


# ---------------------------------------------------------------------- #
# 自选 / 持仓股 join（M5）
# ---------------------------------------------------------------------- #
def _build_observation_for_codes(
    codes: list[tuple[str, str]],
    individual_flow: IndividualFlowDay | None,
    pools: dict[str, Any],
    lhb_view: LHBView,
) -> list[WatchObservationItem]:
    """对 ``codes`` 列表里的每只股票，从已聚合的数据切片产出 WatchObservationItem.

    :param codes: list of (code, name)
    :param individual_flow: 全市场个股资金流向（已 fetch）
    :param pools: zt/dt pool day dict
    :param lhb_view: 当日龙虎榜视图

    避免再调 akshare：用已落盘 / 已构造好的对象做 in-memory join.
    """
    if not codes:
        return []

    # 索引化加速：code → record
    flow_idx: dict[str, dict[str, Any]] = {}
    if individual_flow is not None:
        for it in individual_flow.items:
            c = str(it.get("代码") or "").strip()
            if c:
                flow_idx[c] = it

    # pools 是 dict[str, ZTPoolDay]；items 在 .items 字段
    zt_pool_obj = pools.get("zt")
    dt_pool_obj = pools.get("dt")
    zt_codes = {str(it.get("代码") or "") for it in (zt_pool_obj.items if zt_pool_obj else [])}
    dt_codes = {str(it.get("代码") or "") for it in (dt_pool_obj.items if dt_pool_obj else [])}
    lhb_codes = {it.code for it in lhb_view.top_net_buy} | {
        it.code for it in lhb_view.famous_seat_active
    }

    out: list[WatchObservationItem] = []
    for code, name in codes:
        flow = flow_idx.get(code)
        change_pct = None
        last_price = None
        main_net_yi = None
        if flow is not None:
            change_pct = _to_float(flow.get("今日涨跌幅"))
            last_price = _to_float(flow.get("最新价"))
            main_net_yi = _yi(flow.get("今日主力净流入-净额"))

        is_zt = code in zt_codes
        is_dt = code in dt_codes
        on_lhb = code in lhb_codes

        warnings: list[str] = []
        # 风险提示：跌停 + 主力大幅净流出 + 上龙虎榜
        if is_dt:
            warnings.append("⚠️ 当日跌停")
        if main_net_yi is not None and main_net_yi <= -0.5:
            warnings.append(f"主力净流出 {abs(main_net_yi):.2f} 亿")
        if change_pct is not None and change_pct <= -7.0:
            warnings.append(f"大幅下跌 {change_pct:.2f}%")
        if is_zt and main_net_yi is not None and main_net_yi <= -0.3:
            warnings.append("涨停诱多（主力净流出）")
        if on_lhb and not is_zt:
            warnings.append("非涨停上龙虎榜（异动）")

        out.append(WatchObservationItem(
            code=code,
            name=name,
            change_pct=change_pct,
            last_price=last_price,
            main_net_inflow_yi=main_net_yi,
            is_zt=is_zt,
            is_dt=is_dt,
            on_lhb=on_lhb,
            risk_warnings=warnings,
        ))

    # 按涨幅降序展示（用户视觉一致）
    out.sort(key=lambda w: (w.change_pct if w.change_pct is not None else -999), reverse=True)
    return out


def _list_watchlist_codes() -> list[tuple[str, str]]:
    """从 data.watchlist_store 拿 (code, name) 列表."""
    try:
        from data.watchlist_store import get_default_store

        return [
            (str(w.get("code") or ""), str(w.get("name") or ""))
            for w in get_default_store().list_all()
            if w.get("code")
        ]
    except Exception as exc:  # noqa: BLE001
        logger.warning("watchlist 读取失败: %s", exc)
        return []


def _list_holding_codes() -> list[tuple[str, str]]:
    """从 paper broker 拿当前持仓（默认账户 / 第一个活跃账户）."""
    try:
        from broker import open_paper_broker

        broker = open_paper_broker()
        # get_positions 需要 prices；传空 dict 用 avg_cost 兜底（这里只取 code/name）
        positions = broker.get_positions({})
        return [(p.code, p.name or p.code) for p in positions.values() if p.qty > 0]
    except Exception as exc:  # noqa: BLE001
        logger.warning("paper broker 持仓读取失败: %s", exc)
        return []


# ---------------------------------------------------------------------- #
# 顶层入口
# ---------------------------------------------------------------------- #
def build_market_snapshot(
    target_date: date | str,
    *,
    enrich_top_n: int = 0,
    force_refresh: bool = False,
) -> MarketBriefSnapshot:
    """聚合 M1 三件 fetcher 产出 + 实时大盘 / 板块 / 头条 → ``MarketBriefSnapshot``.

    :param target_date: 交易日；``date`` 或 ``YYYY-MM-DD`` / ``YYYYMMDD``
    :param enrich_top_n: 龙虎榜对净买额 Top N enrich 营业部明细（默认 0）
    :param force_refresh: 跳过 parquet/json 缓存，全部走 fetch
    :return: 完整 :class:`MarketBriefSnapshot`，单源失败 → sources_status 标 error
    """
    target_iso = _iso(target_date)
    target_date_obj = (
        target_date if isinstance(target_date, date)
        else datetime.strptime(target_iso, "%Y-%m-%d").date()
    )
    status: dict[str, str] = {}

    # 1. 涨跌停（zt / dt）
    zt_view, dt_models, pools = _build_zt_section(
        target_iso, status, force_refresh=force_refresh,
    )

    # 2. 龙虎榜
    lhb_view = _build_lhb_section(
        target_iso, status, enrich_top_n=enrich_top_n, force_refresh=force_refresh,
    )

    # 3. 资金流向
    north_view, main_top, main_bot, sector_top, sector_bot = _build_fund_flow_section(
        target_iso, status, force_refresh=force_refresh,
    )

    # 4. 行业 / 概念实时涨跌
    industry_top, industry_loss, industry_rows = _build_board_section(
        "stock_board_industry_name_em", "industry_board", status, top_n=10,
    )
    concept_top, concept_loss, _ = _build_board_section(
        "stock_board_concept_name_em", "concept_board", status, top_n=10,
    )

    # 5. 大盘指数 + 市场宽度
    indices = _build_indices_section(status)
    breadth = _build_breadth(pools, industry_rows, status)

    # 6. 头条新闻
    headlines = _build_headline_news(status)

    # 7. 自选 / 持仓股 join（M5）—— 用第 3 步已 fetch 的 individual_flow 在内存做 join
    # individual_flow 也在 _build_fund_flow_section 内被读出，这里再读一次
    # （命中 parquet 缓存，几乎零成本）
    individual_flow = _load_individual_flow_cached(target_iso)
    watchlist_codes = _list_watchlist_codes()
    watchlist_obs = _build_observation_for_codes(
        watchlist_codes, individual_flow, pools, lhb_view,
    )
    status["watchlist_observation"] = "ok" if watchlist_codes else "empty"

    holding_codes = _list_holding_codes()
    holding_obs = _build_observation_for_codes(
        holding_codes, individual_flow, pools, lhb_view,
    )
    status["holding_observation"] = "ok" if holding_codes else "empty"

    snapshot = MarketBriefSnapshot(
        date=target_date_obj,
        captured_at=clock_now(),
        indices=indices,
        market_breadth=breadth,
        zt_pool=zt_view,
        dt_pool=dt_models,
        industry_top_gain=industry_top,
        industry_top_loss=industry_loss,
        concept_top_gain=concept_top,
        concept_top_loss=concept_loss,
        sector_money_flow_top=sector_top,
        sector_money_flow_bottom=sector_bot,
        north_flow=north_view,
        main_money_flow_top=main_top,
        main_money_flow_bottom=main_bot,
        lhb=lhb_view,
        watchlist_observation=watchlist_obs,
        holding_observation=holding_obs,
        sentiment=SentimentLabel(),  # M3 / M4 重写
        risk_warnings=[],            # M3 / M4 重写
        headline_news=headlines,
        ai_summary_md="",            # M4 填
        sources_status=status,
    )
    return snapshot


# ---------------------------------------------------------------------- #
# 落地 / 读回
# ---------------------------------------------------------------------- #
def save_snapshot(snapshot: MarketBriefSnapshot) -> Path:
    """落盘 ``data/market_brief/{date}.json``，覆盖写."""
    MARKET_BRIEF_DIR.mkdir(parents=True, exist_ok=True)
    path = market_brief_path(snapshot.date)
    path.write_text(
        snapshot.model_dump_json(indent=2, exclude_none=False),
        encoding="utf-8",
    )
    logger.info("market_brief 已落盘: %s", path)
    return path


def load_snapshot(d: date | str) -> MarketBriefSnapshot | None:
    """读已落盘 snapshot；不存在返回 None."""
    path = market_brief_path(d)
    if not path.exists():
        return None
    try:
        raw = path.read_text(encoding="utf-8")
        return MarketBriefSnapshot.model_validate_json(raw)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读 snapshot %s 失败: %s", path, exc)
        return None


def list_recent_snapshots(days: int = 7) -> list[MarketBriefSnapshot]:
    """从 ``data/market_brief/`` 读最近 N 个日期的 snapshot，按日期升序.

    返回的是 :meth:`MarketBriefSnapshot.slim` 之前的完整对象；调用方按需
    再调 ``slim()``。
    """
    if not MARKET_BRIEF_DIR.exists():
        return []
    files = sorted(MARKET_BRIEF_DIR.glob("*.json"), key=lambda p: p.stem)
    if not files:
        return []
    out: list[MarketBriefSnapshot] = []
    for path in files[-days:]:
        try:
            out.append(MarketBriefSnapshot.model_validate_json(
                path.read_text(encoding="utf-8")
            ))
        except Exception as exc:  # noqa: BLE001
            logger.warning("读 snapshot %s 失败（跳过）: %s", path, exc)
    return out


__all__ = [
    "MARKET_BRIEF_DIR",
    "build_market_snapshot",
    "save_snapshot",
    "load_snapshot",
    "list_recent_snapshots",
    "market_brief_path",
]
