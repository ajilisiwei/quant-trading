"""板块每日简报 AI 分析（Tier 2 增强版）.

与 :func:`analyze_sector_landscape` 的区别：

- **趋势对比**：用 ``sector_flow_snapshots`` 历史做今日 vs 5d/20d rank 比对，
  提炼 emerging_sectors / continuation_sectors / fading_sectors（核心 catch-the-trend
  字段，专门对用户『错过半导体』场景设计）
- **明日关注**：让 LLM 从主线龙头里挑 3-5 只具体 ``(code, name, reason)``，
  闭环到 K 线决策
- **schedule-driven**：被 ``scripts/sector_briefing_daily.py`` cron 调用，落
  ``sector_briefings`` 表 + 推飞书

入口：:func:`analyze_sector_briefing` → 一次 LLM 调用产出 :class:`SectorBriefing`.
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
    """单板块 1-2 句话点评（reason 包含 rank delta / 资金数字）."""

    name: str
    reason: str = Field(..., min_length=4, max_length=200)
    rank_delta: int | None = Field(
        default=None, description="今日 rank - 基线 rank；负值=排名上升"
    )
    net_inflow_yi: float | None = Field(
        default=None, description="净流入(亿)"
    )


class TomorrowWatchItem(BaseModel):
    """明日关注的具体标的（强结构化，便于 UI 跳 K 线）."""

    code: str = Field(..., min_length=6, max_length=6)
    name: str
    reason: str = Field(..., min_length=4, max_length=160)


class SectorBriefing(BaseModel):
    """板块每日简报 —— 比 :class:`SectorLandscapeAnalysis` 多 4 个趋势字段."""

    as_of: str
    main_theme: str = Field(..., min_length=2, max_length=40)
    narrative_md: str = Field(..., min_length=40, max_length=1500)

    # 主题在 5d/20d 维度的演进；只是个 enum 让 UI 加 badge
    theme_evolution: str = Field(
        default="continuation",
        description="新主线 / 持续 / 切换；UI 据此显示 ↗→↘ badge",
    )

    # —— catch-the-trend 核心 3 个 —— #
    emerging_sectors: list[SectorBrief] = Field(
        default_factory=list, max_length=6,
        description="新冒头：rank 上升最猛 + 伴随资金净流入；用户最关心",
    )
    continuation_sectors: list[SectorBrief] = Field(
        default_factory=list, max_length=6,
        description="多窗口持续在榜的稳定主线",
    )
    fading_sectors: list[SectorBrief] = Field(
        default_factory=list, max_length=6,
        description="5d/20d 在榜但今日跌出 → 资金撤离",
    )

    risk_alerts: list[str] = Field(default_factory=list, max_length=6)

    # —— 明日动作 —— #
    tomorrow_watch: list[TomorrowWatchItem] = Field(
        default_factory=list, max_length=5,
        description="带 code 的具体观察标的；UI 用 StockLink 跳 K 线",
    )

    confidence: int = Field(..., ge=0, le=100)

    # 元数据 backend 兜底
    provider: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_yuan: float = 0.0

    # 降级标志：底层 fetch_sector_flow_rank 走了 Sina fallback 时 = True
    # 由 backend prefetch 强制覆盖（不让 LLM 自己设）；UI / 飞书据此显眼提示。
    degraded: bool = Field(
        default=False,
        description="True = 数据源降级（Sina）；5d/10d 缺失 + 净流入近似",
    )


# ---------------------------------------------------------------------- #
# Prompt
# ---------------------------------------------------------------------- #
_SYSTEM_PROMPT = """你是 A 股板块资金面分析师，每日工作日早晚各出一份『板块资金简报』。

数据输入：
- 行业 / 概念板块当日 + 5日 + 10日资金流榜（含主力净流入额、占比、领涨股）
- 轮动雷达：今日 vs 5日前 rank delta，已分好 rising / falling
- 近 7 天宏观 / 政策新闻摘要

输出目标：帮用户**不再错过新主线**（如半导体突发高涨）。请：

1. main_theme — 2-12 字主线标签
2. theme_evolution — enum {"新主线", "持续", "切换", "震荡"}
   - 新主线：5d/20d 没出现过，今日突然冲到资金榜前列
   - 持续：今日 + 5d 都在榜
   - 切换：今日主线明显不同于 5d 主线
3. narrative_md — 200-500 字主线推理（Markdown，引具体数字）
4. **emerging_sectors** — rank 上升 ≥3 名 + 净流入为正的板块（最重要！）
   每个 reason 必须含具体 rank delta + 净流入数字
5. continuation_sectors — 多窗口稳定在榜的板块
6. fading_sectors — 5d 在榜但今日跌出 / 资金撤离的板块
7. tomorrow_watch — 3-5 个具体标的 (code 6 位 + name + reason)
   从 emerging / continuation 板块的领涨股里挑
8. risk_alerts — 2-4 个主线可能被证伪的风险点
9. confidence — 0-100 整数

约束：
- 数字一律用提供数据，不要捏造；判断不确定就降低 confidence
- 板块名 / code 必须从提供的榜单中选择，不要发明
- emerging_sectors 数量 ≥1 时优先于 continuation；用户最在意"新东西"
- 严格输出符合 JSON Schema 的 JSON 对象，无任何多余文本
"""


_USER_TEMPLATE = """简报时间: {as_of} ({slot_label})

# 行业资金流 TOP {ind_today_n} (今日)
{ind_today_block}

# 行业资金流 TOP {ind_5d_n} (5日)
{ind_5d_block}

# 概念资金流 TOP {con_today_n} (今日)
{con_today_block}

# 概念资金流 TOP {con_5d_n} (5日)
{con_5d_block}

# 轮动雷达 (今日 vs 5日前 rank delta)
## Rising (rank 上升):
{rotation_rising_block}

## Falling (rank 下降):
{rotation_falling_block}

# 近 7 天宏观 / 政策新闻
{macro_block}

请输出 SectorBriefing JSON。"""


# ---------------------------------------------------------------------- #
# Prefetch
# ---------------------------------------------------------------------- #
@dataclass
class _BriefingCtx:
    as_of: str
    industry_today: dict[str, Any]
    industry_5d: dict[str, Any]
    concept_today: dict[str, Any]
    concept_5d: dict[str, Any]
    rotation: dict[str, Any]
    macro: dict[str, Any]
    degraded: bool = False


_FLOW_TOP_FOR_LLM = 15


def _format_flow_block(payload: dict[str, Any], top: int = _FLOW_TOP_FOR_LLM) -> str:
    items = (payload.get("items") or [])[:top]
    if not items:
        return "(无数据)"
    lines = []
    for i, it in enumerate(items, 1):
        chg = it.get("change_pct")
        chg_str = f"{chg:+.2f}%" if isinstance(chg, (int, float)) else "—"
        inflow = it.get("net_inflow_yi")
        inflow_str = (
            f"{inflow:+.2f}亿" if isinstance(inflow, (int, float)) else "—"
        )
        leader = it.get("leader_inflow_stock") or ""
        lines.append(
            f"{i}. {it.get('name')} 涨跌={chg_str} 净流入={inflow_str}"
            + (f" 龙头={leader}" if leader else "")
        )
    return "\n".join(lines)


def _format_rotation_block(items: list[dict[str, Any]], top: int = 10) -> str:
    if not items:
        return "(无快照历史 — 至少需要 2 个不同 snapshot_date 才有 rotation)"
    lines = []
    for it in items[:top]:
        delta = it.get("rank_delta", 0)
        inflow = it.get("net_inflow_yi")
        inflow_str = (
            f"{inflow:+.2f}亿" if isinstance(inflow, (int, float)) else "—"
        )
        lines.append(
            f"  {it.get('name')} Δrank={delta:+d} (从 #{it.get('rank_prev')} 到 #{it.get('rank_now')}) 净流入={inflow_str}"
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


def _prefetch() -> _BriefingCtx:
    """同步串行 fetch；单项失败不阻断."""
    from data import news_fetcher
    from llm.session import get_session_store

    def _safe_flow(kind: str, window: str) -> dict[str, Any]:
        try:
            return news_fetcher.fetch_sector_flow_rank(
                kind=kind, window=window, top=_FLOW_TOP_FOR_LLM,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("prefetch %s/%s 失败: %s", kind, window, exc)
            return {"items": []}

    industry_today = _safe_flow("industry", "today")
    industry_5d = _safe_flow("industry", "5d")
    concept_today = _safe_flow("concept", "today")
    concept_5d = _safe_flow("concept", "5d")

    # 轮动雷达从快照库取（既有 list_sector_rotation 已经做了 latest vs N 天前对比）
    try:
        store = get_session_store()
        rotation = store.list_sector_rotation(
            kind="industry", window="today", baseline_days_ago=5, top=10,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("prefetch rotation 失败: %s", exc)
        rotation = {"rising": [], "falling": []}

    try:
        macro = get_macro_news({"category": "policy", "days": 7})
        if "error" in macro:
            macro = {"items": []}
    except Exception as exc:  # noqa: BLE001
        logger.warning("prefetch macro 失败: %s", exc)
        macro = {"items": []}

    # 聚合降级标志：4 个 flow 源任何一个 degraded 即整体降级
    # （push2 挂时全部走 Sina fallback，此时 degraded=True；
    # 即便部分子调用未触发 fallback，UI 也应该提醒用户数据不完整）
    degraded = any(
        bool(d.get("degraded"))
        for d in (industry_today, industry_5d, concept_today, concept_5d)
    )

    return _BriefingCtx(
        as_of=datetime.now().strftime("%Y-%m-%d %H:%M"),
        industry_today=industry_today,
        industry_5d=industry_5d,
        concept_today=concept_today,
        concept_5d=concept_5d,
        rotation=rotation,
        macro=macro,
        degraded=degraded,
    )


# ---------------------------------------------------------------------- #
# Entrypoint
# ---------------------------------------------------------------------- #
def analyze_sector_briefing(
    *,
    slot: str = "evening",
    provider: LLMProvider | None = None,
    max_retries: int = 1,
) -> SectorBriefing:
    """生成板块每日简报.

    :param slot: 'morning' | 'evening' | 'manual'，仅作为 prompt 上下文，
        让 LLM 知道当前是早盘前还是盘后。
    """
    prov = provider or get_provider()
    ctx = _prefetch()

    slot_label = {
        "morning": "早盘前 — 反映隔夜消息面",
        "evening": "盘后 — 反映当日资金流向",
        "manual": "手动触发",
    }.get(slot, slot)

    user_prompt = _USER_TEMPLATE.format(
        as_of=ctx.as_of,
        slot_label=slot_label,
        ind_today_n=min(
            _FLOW_TOP_FOR_LLM, len(ctx.industry_today.get("items") or [])
        ),
        ind_today_block=_format_flow_block(ctx.industry_today),
        ind_5d_n=min(
            _FLOW_TOP_FOR_LLM, len(ctx.industry_5d.get("items") or [])
        ),
        ind_5d_block=_format_flow_block(ctx.industry_5d),
        con_today_n=min(
            _FLOW_TOP_FOR_LLM, len(ctx.concept_today.get("items") or [])
        ),
        con_today_block=_format_flow_block(ctx.concept_today),
        con_5d_n=min(
            _FLOW_TOP_FOR_LLM, len(ctx.concept_5d.get("items") or [])
        ),
        con_5d_block=_format_flow_block(ctx.concept_5d),
        rotation_rising_block=_format_rotation_block(
            ctx.rotation.get("rising") or []
        ),
        rotation_falling_block=_format_rotation_block(
            ctx.rotation.get("falling") or []
        ),
        macro_block=_format_macro_block(ctx.macro),
    )

    # 降级模式：注入显式警告，迫使 LLM 调低 confidence + 收敛 emerging 判断
    if ctx.degraded:
        user_prompt += (
            "\n\n⚠️ **数据降级提示**：本次资金流数据来自 Sina 兜底源"
            "（push2.eastmoney.com 不可用）。已知限制：\n"
            "- 5日 / 10日 历史窗口为空（Sina 不提供）→ 趋势对比能力大幅下降\n"
            "- 主力净流入字段缺失（用『成交额』近似替代）→ 数字方向性可能反转\n"
            "- 轮动雷达若也为空，emerging_sectors 几乎无据可依\n\n"
            "请按以下规则输出：\n"
            "1. confidence 严格 ≤ 40（无论主线多强）\n"
            "2. emerging_sectors / fading_sectors 宁缺勿滥；找不到证据就给空数组\n"
            "3. narrative_md 开头第一句说明数据降级\n"
            "4. theme_evolution 倾向 '震荡'（无 5d 比对依据时禁判 '新主线 / 切换'）"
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
                max_tokens=2400,
                json_schema=SectorBriefing.model_json_schema(),
            )
        except ProviderError:
            raise

        try:
            payload = json.loads(resp.content or "{}")
        except json.JSONDecodeError as exc:
            last_err = f"JSON 解析失败: {exc}"
            logger.warning("briefing attempt=%d %s", attempt, last_err)
            messages.append(Message(role="assistant", content=resp.content or ""))
            messages.append(Message(
                role="user",
                content=f"上一轮输出不是有效 JSON（{exc}）。请重新仅输出符合 schema 的 JSON 对象。",
            ))
            continue

        payload.setdefault("as_of", ctx.as_of)

        try:
            briefing = SectorBriefing(**payload)
        except ValidationError as exc:
            last_err = f"schema 校验失败: {exc.errors()[:2]}"
            logger.warning("briefing attempt=%d %s", attempt, last_err)
            messages.append(Message(role="assistant", content=resp.content or ""))
            messages.append(Message(
                role="user",
                content=f"上一轮 JSON 字段不合规（{exc.errors()[:2]}）。按 schema 修正后重新输出。",
            ))
            continue

        briefing.provider = getattr(prov, "name", "")
        briefing.tokens_in = resp.tokens_in
        briefing.tokens_out = resp.tokens_out
        briefing.cost_yuan = resp.cost_yuan
        # 强制 backend 真相 — LLM 自己设的 degraded 不可信
        briefing.degraded = ctx.degraded
        # 二次保险：降级模式 LLM 可能仍输出高 confidence，硬卡到 ≤ 40
        if ctx.degraded and briefing.confidence > 40:
            briefing.confidence = 40
        return briefing

    raise ValueError(
        f"analyze_sector_briefing 重试 {max_retries + 1} 次后仍失败：{last_err}",
    )


__all__ = [
    "analyze_sector_briefing",
    "SectorBriefing",
    "SectorBrief",
    "TomorrowWatchItem",
]
