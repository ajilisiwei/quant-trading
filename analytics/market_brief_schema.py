"""Sprint 18 Phase B · ``MarketBriefSnapshot`` Pydantic 契约.

聚合层 / API / Web / 飞书 / LLM 都基于这一份 schema。**修改字段必须前后端
同步**：

- 后端：``analytics.market_brief.build_market_snapshot`` 返回此模型
- 前端：``web/lib/types.ts`` 的 ``MarketBriefSnapshot`` interface 镜像本文件
- 测试：所有 fixture 直接构造此模型
"""

from __future__ import annotations

from datetime import date as date_, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------- #
# 大盘
# ---------------------------------------------------------------------- #
class IndexSpot(BaseModel):
    """单个指数实时快照."""

    code: str            # 000001 (上证) / 399001 (深成) / 399006 (创业板)
    name: str
    close: float | None = None
    change_pct: float | None = None
    volume_yi: float | None = None        # 成交额（亿元）
    amount_change_pct: float | None = None  # 量比 vs 5 日均量


class MarketBreadth(BaseModel):
    """市场宽度."""

    advance: int = 0          # 上涨家数
    decline: int = 0          # 下跌家数
    flat: int = 0             # 平盘
    zt_count: int = 0         # 涨停
    dt_count: int = 0         # 跌停
    zb_count: int = 0         # 炸板
    zb_rate_pct: float | None = None  # 炸板率（%）


# ---------------------------------------------------------------------- #
# 涨跌停
# ---------------------------------------------------------------------- #
class ZTStock(BaseModel):
    """涨停股摘要（前端表格 / 连板梯队用）."""

    code: str
    name: str
    change_pct: float | None = None
    last_price: float | None = None
    seal_amount_yi: float | None = None     # 封板资金（亿）
    first_seal_time: str | None = None
    last_seal_time: str | None = None
    zb_count: int = 0
    lianban: int = 1                          # 连板数
    industry: str | None = None


class LianbanLadderItem(BaseModel):
    level: str                  # "1板" / "2板" / "3板" / "4板+"
    count: int
    leaders: list[ZTStock] = Field(default_factory=list)


class IndustryHotItem(BaseModel):
    """涨停板行业分布."""

    industry: str
    count: int
    leaders: list[dict[str, Any]] = Field(default_factory=list)  # [{code, name, lianban}]


class ZTPoolView(BaseModel):
    total: int = 0
    items: list[ZTStock] = Field(default_factory=list)
    ladder: list[LianbanLadderItem] = Field(default_factory=list)
    industry_distribution: list[IndustryHotItem] = Field(default_factory=list)


class DTStock(BaseModel):
    code: str
    name: str
    change_pct: float | None = None
    last_price: float | None = None
    consecutive_dt: int = 1
    industry: str | None = None


# ---------------------------------------------------------------------- #
# 板块
# ---------------------------------------------------------------------- #
class BoardItem(BaseModel):
    """单个板块（行业 / 概念）涨跌摘要."""

    name: str
    change_pct: float | None = None
    leader_stock: str | None = None
    leader_code: str | None = None        # AKShare 不直接给，需 name→code 反查
    leader_change_pct: float | None = None
    up_count: int | None = None
    down_count: int | None = None


class SectorMoneyFlowItem(BaseModel):
    """板块资金净流入排名项."""

    name: str
    net_flow_yi: float            # 净流入（亿元）
    change_pct: float | None = None


# ---------------------------------------------------------------------- #
# 资金流向
# ---------------------------------------------------------------------- #
class NorthFlowView(BaseModel):
    today_net_inflow_yi: float | None = None
    sh_net_inflow_yi: float | None = None
    sz_net_inflow_yi: float | None = None
    last_5d_net_inflow_yi: float | None = None
    trend: str = "unknown"        # 持续加仓/倾向加仓/震荡/倾向减仓/持续减仓


class StockMoneyFlowItem(BaseModel):
    """个股资金流向（用于 Top 流入 / 流出 / 自选股观察）."""

    code: str
    name: str
    change_pct: float | None = None
    last_price: float | None = None
    main_net_inflow_yi: float | None = None
    main_net_inflow_pct: float | None = None  # 主力净占比 (%)


# ---------------------------------------------------------------------- #
# 龙虎榜
# ---------------------------------------------------------------------- #
class FamousSeat(BaseModel):
    alias: str
    type: str                # 游资 / 机构 / 量化 / 外资
    risk: str = "mid"


class LHBStockItem(BaseModel):
    """龙虎榜上榜股（前端表格用）."""

    code: str
    name: str
    change_pct: float | None = None
    net_buy_yi: float | None = None
    reason: str | None = None
    famous_seat: FamousSeat | None = None


class LHBView(BaseModel):
    total: int = 0
    famous_seat_count: int = 0
    institution_net_buy_yi: float = 0.0
    institution_net_sell_yi: float = 0.0
    top_net_buy: list[LHBStockItem] = Field(default_factory=list)
    famous_seat_active: list[LHBStockItem] = Field(default_factory=list)
    # 实际命中的数据日期；非交易日 fallback 时与 snapshot.date 不同。
    # 形如 "2026-05-15"，或 "2026-05-15 (来自上一交易日)"。
    data_as_of: str | None = None


# ---------------------------------------------------------------------- #
# 自选 / 持仓观察 + 综合分析
# ---------------------------------------------------------------------- #
class WatchObservationItem(BaseModel):
    """自选 / 持仓股当日观察."""

    code: str
    name: str
    change_pct: float | None = None
    last_price: float | None = None
    main_net_inflow_yi: float | None = None
    is_zt: bool = False
    is_dt: bool = False
    on_lhb: bool = False              # 是否上龙虎榜
    risk_warnings: list[str] = Field(default_factory=list)


class NewsItem(BaseModel):
    title: str
    publish_at: str | None = None
    summary: str | None = None
    source: str = ""
    url: str | None = None


class SentimentLabel(BaseModel):
    """市场情绪一句话 + 操作倾向."""

    score: int = Field(default=50, ge=0, le=100)   # 0-100
    label: Literal["进攻", "平衡", "防御"] = "平衡"
    rationale: str = ""                              # 一句话解释


# ---------------------------------------------------------------------- #
# 顶层
# ---------------------------------------------------------------------- #
class MarketBriefSnapshot(BaseModel):
    """市场速览全量快照（一日一份，落 JSON）."""

    date: date_
    captured_at: datetime

    # 1. 大盘
    indices: list[IndexSpot] = Field(default_factory=list)
    market_breadth: MarketBreadth = Field(default_factory=MarketBreadth)

    # 2. 涨跌停
    zt_pool: ZTPoolView = Field(default_factory=ZTPoolView)
    dt_pool: list[DTStock] = Field(default_factory=list)

    # 3. 题材板块
    industry_top_gain: list[BoardItem] = Field(default_factory=list)
    industry_top_loss: list[BoardItem] = Field(default_factory=list)
    concept_top_gain: list[BoardItem] = Field(default_factory=list)
    concept_top_loss: list[BoardItem] = Field(default_factory=list)
    sector_money_flow_top: list[SectorMoneyFlowItem] = Field(default_factory=list)
    sector_money_flow_bottom: list[SectorMoneyFlowItem] = Field(default_factory=list)

    # 4. 资金流向
    north_flow: NorthFlowView = Field(default_factory=NorthFlowView)
    main_money_flow_top: list[StockMoneyFlowItem] = Field(default_factory=list)
    main_money_flow_bottom: list[StockMoneyFlowItem] = Field(default_factory=list)

    # 5. 龙虎榜
    lhb: LHBView = Field(default_factory=LHBView)

    # 6. 自选 / 持仓观察
    watchlist_observation: list[WatchObservationItem] = Field(default_factory=list)
    holding_observation: list[WatchObservationItem] = Field(default_factory=list)

    # 7. 综合
    sentiment: SentimentLabel = Field(default_factory=SentimentLabel)
    risk_warnings: list[str] = Field(default_factory=list)
    headline_news: list[NewsItem] = Field(default_factory=list)

    # 8. AI 分析（M4）
    ai_summary_md: str = ""

    # 9. 数据健康度（每个数据源是否成功）
    sources_status: dict[str, str] = Field(default_factory=dict)
    # e.g. {"zt_pool": "ok", "lhb": "ok", "north_flow": "stale", "lhb_enrich": "skipped"}

    def slim(self) -> "MarketBriefSnapshot":
        """删除 list 里的 raw 数据，仅保留 KPI（用于 /recent 趋势接口）."""
        copy = self.model_copy(deep=True)
        copy.zt_pool.items = []
        copy.zt_pool.industry_distribution = []
        copy.dt_pool = []
        copy.lhb.top_net_buy = []
        copy.lhb.famous_seat_active = []
        copy.main_money_flow_top = []
        copy.main_money_flow_bottom = []
        copy.headline_news = []
        copy.ai_summary_md = ""
        return copy


__all__ = [
    "IndexSpot",
    "MarketBreadth",
    "ZTStock",
    "LianbanLadderItem",
    "IndustryHotItem",
    "ZTPoolView",
    "DTStock",
    "BoardItem",
    "SectorMoneyFlowItem",
    "NorthFlowView",
    "StockMoneyFlowItem",
    "FamousSeat",
    "LHBStockItem",
    "LHBView",
    "WatchObservationItem",
    "NewsItem",
    "SentimentLabel",
    "MarketBriefSnapshot",
]
