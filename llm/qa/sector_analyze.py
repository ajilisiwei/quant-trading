"""板块主线 AI 分析（Tier 2）.

复用 ``analyze_stock`` 同样的"后端 prefetch + 强约束 JSON 输出"模式，
只是上下文换成"行业 / 概念 × 多窗口资金流 + 近期宏观/政策新闻"。

入口：:func:`analyze_sector_landscape` → 一次 LLM 调用产出
:class:`SectorLandscapeAnalysis` 结构化报告。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from llm.provider.base import LLMProvider, Message, ProviderError
from llm.provider.factory import get_provider
from llm.tools.handlers import get_macro_news

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# Schema
# ---------------------------------------------------------------------- #
class SectorBrief(BaseModel):
    """单板块 1-2 句话点评."""

    name: str
    reason: str = Field(..., min_length=4, max_length=200)


class SectorLandscapeAnalysis(BaseModel):
    """板块主线报告 —— 一次 LLM 调用产出全部字段."""

    as_of: str = Field(..., description="基于哪一刻数据，YYYY-MM-DD HH:MM")

    main_theme: str = Field(
        ..., min_length=2, max_length=40,
        description="当前主线 / 主要资金方向（如『AI算力』『顺周期补库存』）",
    )
    narrative_md: str = Field(
        ..., min_length=40, max_length=1200,
        description="主线判断的完整叙述（Markdown，200-600 字）",
    )

    supporting_sectors: list[SectorBrief] = Field(
        default_factory=list, max_length=8,
        description="支撑主线的板块（按重要性排序）",
    )
    weakening_sectors: list[SectorBrief] = Field(
        default_factory=list, max_length=6,
        description="资金正在撤出 / 走弱的板块",
    )
    rising_sectors: list[SectorBrief] = Field(
        default_factory=list, max_length=6,
        description="排名上升 / 边际改善的板块（次主线观察）",
    )

    risk_alerts: list[str] = Field(
        default_factory=list, max_length=6,
        description="主线证伪信号 / 宏观风险",
    )

    confidence: int = Field(
        ..., ge=0, le=100,
        description="主线判断的置信度 0-100",
    )

    # 元数据（由后端兜底填充，LLM 可不填）
    provider: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_yuan: float = 0.0


# ---------------------------------------------------------------------- #
# Prompt
# ---------------------------------------------------------------------- #
_SYSTEM_PROMPT = """你是 A 股资金主线分析师。基于提供的:
- 行业 / 概念板块当日 + 5日 + 10日资金流 TOP 榜
- 近 7 天宏观 / 政策新闻

请综合判断当前 A 股市场的**资金主线**，并给出:
1. main_theme: 一个 2-12 字的主线标签（如 "AI 算力" / "顺周期补库存" /"低空经济"）
2. narrative_md: 主线推理（Markdown，引用具体板块名 + 资金净流入数字）
3. supporting_sectors: 支撑主线的 3-6 个板块，每个写 1 句 reason
4. weakening_sectors: 资金撤出的 2-4 个板块
5. rising_sectors: 边际改善 / 新冒头的 2-4 个板块
6. risk_alerts: 主线可能被证伪的 2-4 个信号
7. confidence: 0-100 置信度

约束:
- 数字一律用提供数据，不要捏造；判断不确定就降低 confidence
- 板块名必须从提供的榜单中选择，不要发明
- 严格输出符合 JSON Schema 的 JSON 对象，无任何前后多余文本
"""

_USER_TEMPLATE = """当前时刻: {as_of}

# 行业板块 - 今日资金流 TOP {ind_today_n}
{ind_today_block}

# 行业板块 - 5日资金流 TOP {ind_5d_n}
{ind_5d_block}

# 行业板块 - 10日资金流 TOP {ind_10d_n}
{ind_10d_block}

# 概念板块 - 今日资金流 TOP {con_today_n}
{con_today_block}

# 概念板块 - 5日资金流 TOP {con_5d_n}
{con_5d_block}

# 近 7 天宏观 / 政策新闻 (摘要)
{macro_block}

请输出 SectorLandscapeAnalysis JSON。"""


# ---------------------------------------------------------------------- #
# Prefetch
# ---------------------------------------------------------------------- #
@dataclass
class _PrefetchedContext:
    as_of: str
    industry_today: dict[str, Any]
    industry_5d: dict[str, Any]
    industry_10d: dict[str, Any]
    concept_today: dict[str, Any]
    concept_5d: dict[str, Any]
    macro: dict[str, Any]


_FLOW_TOP_FOR_LLM = 12  # 给 LLM 看的每榜条数 —— 平衡 token 成本与判断信息量


def _format_flow_block(payload: dict[str, Any], top: int = _FLOW_TOP_FOR_LLM) -> str:
    items = (payload.get("items") or [])[:top]
    if not items:
        return "(无数据)"
    lines = []
    for i, it in enumerate(items, 1):
        chg = it.get("change_pct")
        chg_str = f"{chg:+.2f}%" if isinstance(chg, (int, float)) else "—"
        inflow = it.get("net_inflow_yi")
        inflow_str = f"{inflow:+.2f}亿" if isinstance(inflow, (int, float)) else "—"
        leader = it.get("leader_inflow_stock") or ""
        lines.append(
            f"{i}. {it.get('name')} 涨跌={chg_str} 净流入={inflow_str}"
            + (f" 主流入股={leader}" if leader else "")
        )
    return "\n".join(lines)


def _format_macro_block(macro: dict[str, Any]) -> str:
    items = (macro.get("items") or [])[:10]
    if not items:
        return "(无数据)"
    lines = []
    for it in items:
        title = it.get("title") or ""
        date = (it.get("publish_at") or "")[:10]
        lines.append(f"- [{date}] {title}")
    return "\n".join(lines)


def _prefetch() -> _PrefetchedContext:
    """同步串行 fetch 板块榜 + 宏观新闻. 单项失败不阻断（填空数据）."""
    from data import news_fetcher

    def _safe_flow(kind: str, window: str) -> dict[str, Any]:
        try:
            return news_fetcher.fetch_sector_flow_rank(
                kind=kind, window=window, top=_FLOW_TOP_FOR_LLM,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("prefetch sector_flow_rank %s/%s 失败: %s", kind, window, exc)
            return {"items": [], "error": str(exc)[:120]}

    industry_today = _safe_flow("industry", "today")
    industry_5d = _safe_flow("industry", "5d")
    industry_10d = _safe_flow("industry", "10d")
    concept_today = _safe_flow("concept", "today")
    concept_5d = _safe_flow("concept", "5d")

    # 宏观新闻：用现有 LLM tool handler（带 cache）
    try:
        macro = get_macro_news({"category": "policy", "days": 7})
        if "error" in macro:
            macro = {"items": []}
    except Exception as exc:  # noqa: BLE001
        logger.warning("prefetch macro_news 失败: %s", exc)
        macro = {"items": []}

    return _PrefetchedContext(
        as_of=datetime.now().strftime("%Y-%m-%d %H:%M"),
        industry_today=industry_today,
        industry_5d=industry_5d,
        industry_10d=industry_10d,
        concept_today=concept_today,
        concept_5d=concept_5d,
        macro=macro,
    )


# ---------------------------------------------------------------------- #
# Entrypoint
# ---------------------------------------------------------------------- #
def analyze_sector_landscape(
    *,
    provider: LLMProvider | None = None,
    max_retries: int = 1,
) -> SectorLandscapeAnalysis:
    """生成板块主线分析.

    :raises ProviderError: LLM provider 错误
    :raises ValueError: schema 校验耗尽重试仍失败
    """
    prov = provider or get_provider()
    ctx = _prefetch()

    user_prompt = _USER_TEMPLATE.format(
        as_of=ctx.as_of,
        ind_today_n=min(_FLOW_TOP_FOR_LLM, len(ctx.industry_today.get("items") or [])),
        ind_today_block=_format_flow_block(ctx.industry_today),
        ind_5d_n=min(_FLOW_TOP_FOR_LLM, len(ctx.industry_5d.get("items") or [])),
        ind_5d_block=_format_flow_block(ctx.industry_5d),
        ind_10d_n=min(_FLOW_TOP_FOR_LLM, len(ctx.industry_10d.get("items") or [])),
        ind_10d_block=_format_flow_block(ctx.industry_10d),
        con_today_n=min(_FLOW_TOP_FOR_LLM, len(ctx.concept_today.get("items") or [])),
        con_today_block=_format_flow_block(ctx.concept_today),
        con_5d_n=min(_FLOW_TOP_FOR_LLM, len(ctx.concept_5d.get("items") or [])),
        con_5d_block=_format_flow_block(ctx.concept_5d),
        macro_block=_format_macro_block(ctx.macro),
    )

    messages: list[Message] = [
        Message(role="system", content=_SYSTEM_PROMPT),
        Message(role="user", content=user_prompt),
    ]

    last_err = ""
    for attempt in range(max_retries + 1):
        try:
            resp = prov.chat(
                messages,
                tools=None,
                temperature=0.3,
                max_tokens=2048,
                json_schema=SectorLandscapeAnalysis.model_json_schema(),
            )
        except ProviderError:
            raise

        try:
            payload = json.loads(resp.content or "{}")
        except json.JSONDecodeError as exc:
            last_err = f"JSON 解析失败: {exc}"
            logger.warning(
                "analyze_sector_landscape attempt=%d %s", attempt, last_err,
            )
            messages.append(Message(role="assistant", content=resp.content or ""))
            messages.append(Message(
                role="user",
                content=f"上一轮输出不是有效 JSON（{exc}）。请重新仅输出符合 schema 的 JSON 对象。",
            ))
            continue

        payload.setdefault("as_of", ctx.as_of)

        try:
            analysis = SectorLandscapeAnalysis(**payload)
        except ValidationError as exc:
            last_err = f"schema 校验失败: {exc.errors()[:2]}"
            logger.warning(
                "analyze_sector_landscape attempt=%d %s", attempt, last_err,
            )
            messages.append(Message(role="assistant", content=resp.content or ""))
            messages.append(Message(
                role="user",
                content=f"上一轮 JSON 字段不合规（{exc.errors()[:2]}）。按 schema 修正后重新输出。",
            ))
            continue

        analysis.provider = getattr(prov, "name", "")
        analysis.tokens_in = resp.tokens_in
        analysis.tokens_out = resp.tokens_out
        analysis.cost_yuan = resp.cost_yuan
        return analysis

    raise ValueError(
        f"analyze_sector_landscape 重试 {max_retries + 1} 次后仍失败：{last_err}",
    )


__all__ = [
    "analyze_sector_landscape",
    "SectorLandscapeAnalysis",
    "SectorBrief",
]
