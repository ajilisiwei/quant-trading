"""Sprint 18 Phase B · M4 · LLM 分析层.

输入：``MarketBriefSnapshot``（M2 已聚合 + M3 已填好 sentiment / risk_warnings）
输出：markdown 字符串，写回 ``snap.ai_summary_md``。

设计要点：

- **Prompt 严格按设计文档 § 6.2**：定调 / 大盘 / 题材 / 聪明钱 / 风险 / 操作倾向 + 免责声明。
- **token 控制**：snap 序列化时只塞 KPI + Top10，5286 行个股资金流绝不全塞。
- **失败兜底**：任何异常都 catch，调 ``_fallback_template_summary`` 返回结构化 markdown。
- **可注入 provider**：测试通过 ``provider=mock_provider`` 直接绕过环境依赖。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Protocol

from analytics.market_brief_schema import MarketBriefSnapshot

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# Provider Protocol（结构化 typing，便于测试 mock）
# ---------------------------------------------------------------------- #
class _ChatProvider(Protocol):
    def chat(self, messages: list[Any], **kwargs: Any) -> Any: ...


# ---------------------------------------------------------------------- #
# Prompt
# ---------------------------------------------------------------------- #
_SYSTEM_PROMPT = """\
角色：你是一个有 10 年 A 股交易经验的资深交易员，正在给你的同事写盘后总结。
请基于用户消息中给出的当日市场结构化数据，输出**专业风格的 markdown** 报告。

输出结构（严格按以下二级标题，缺一不可）：

## 一句话定调
（用一句话定性当日市场，如『分化加剧的诱多反弹，资金切换到题材股』）

## 大盘观察
- 指数走势 + 量能特征
- 市场宽度解读（涨跌家结构）

## 题材主线（最关键，3-4 条）
- 主线 1：板块名 / 涨幅 / 龙头股 / 资金面
- 主线 2、3...
- 每条要有『为什么涨』的可能解读

## 聪明钱动向
- 北向最新动向 + 趋势判断
- 龙虎榜知名席位 + 操作风格分析

## 风险提示
- 局部过热 / 接力意愿 / ST 投机 / 政策风险等

## 明日操作倾向
- 给出明确的『进攻 / 平衡 / 防御』倾向 + 理由
- 推荐重点跟踪的板块 / 个股（≤ 5 只）

约束：
- 数字必带『vs 昨日』『vs 5 日均值』等对比口径
- 避免空话、套话；每个判断必有数据支撑
- 篇幅控制在 800-1200 字
- 末尾加 `_仅供参考、不构成投资建议_`
"""


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def generate_ai_summary(
    snap: MarketBriefSnapshot,
    *,
    model: str | None = None,
    provider: _ChatProvider | None = None,
) -> str:
    """调 LLM 生成 markdown 报告；失败兜底模板.

    :param snap: 已填好 sentiment / risk_warnings 的 snapshot.
    :param model: 可选 provider 名 (deepseek / openai / qwen / mock)；
        ``None`` 走 :func:`llm.provider.factory.get_provider` 默认。
    :param provider: 测试 / 自定义注入的 provider；优先级 > ``model``。
    :returns: markdown 字符串；LLM 失败 → 模板兜底（前缀『模板生成（LLM 失败 / 未配置）』）。
    """
    try:
        chat = provider or _resolve_provider(model)
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM provider 初始化失败 (%s)，走模板兜底", exc)
        return _fallback_template_summary(snap)

    try:
        compact = _compact_snapshot(snap)
        user_msg = "以下是当日市场结构化数据 (JSON)：\n```json\n" + json.dumps(
            compact, ensure_ascii=False, indent=2
        ) + "\n```\n请按系统消息要求输出 markdown 报告。"

        # 兼容 llm.provider.base.Message dataclass 与 dict messages（测试可用 dict）
        messages = _build_messages(_SYSTEM_PROMPT, user_msg)
        resp = chat.chat(messages, temperature=0.3, max_tokens=2400)
        content = getattr(resp, "content", None) or ""
        if not content.strip():
            logger.warning("LLM 返回空内容，走模板兜底")
            return _fallback_template_summary(snap)
        return content
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM 调用失败 (%s)，走模板兜底", exc)
        return _fallback_template_summary(snap)


# ---------------------------------------------------------------------- #
# 内部：provider 解析 + messages 构造
# ---------------------------------------------------------------------- #
def _resolve_provider(model: str | None) -> _ChatProvider:
    """惰性 import，避免在测试 / mock 场景拉 provider 依赖."""
    from llm.provider.factory import get_provider

    return get_provider(model)


def _build_messages(system_prompt: str, user_msg: str) -> list[Any]:
    """构造 messages 列表，优先用 :class:`Message` dataclass；失败兜底裸 dict."""
    try:
        from llm.provider.base import Message

        return [
            Message(role="system", content=system_prompt),
            Message(role="user", content=user_msg),
        ]
    except Exception:  # noqa: BLE001
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_msg},
        ]


# ---------------------------------------------------------------------- #
# 内部：snapshot 精简（控制 token）
# ---------------------------------------------------------------------- #
def _compact_snapshot(snap: MarketBriefSnapshot) -> dict[str, Any]:
    """把 snap 序列化成 LLM 友好的精简 JSON.

    - main_money_flow_top / bottom 取前 10
    - zt_pool.items 取前 15（连板梯队信息）
    - dt_pool 取前 10
    - lhb.top_net_buy / famous_seat_active 各取前 8
    - watchlist / holding_observation 全保留（量本来就少）
    - headline_news 取前 5
    """

    def _dump_list(items: list[Any], n: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for it in items[:n]:
            if hasattr(it, "model_dump"):
                out.append(it.model_dump(exclude_none=True))
            elif isinstance(it, dict):
                out.append(it)
        return out

    return {
        "date": snap.date.isoformat(),
        "captured_at": snap.captured_at.isoformat(),
        "indices": _dump_list(list(snap.indices), 10),
        "market_breadth": snap.market_breadth.model_dump(exclude_none=True),
        "zt_pool": {
            "total": snap.zt_pool.total,
            "items": _dump_list(snap.zt_pool.items, 15),
            "ladder": _dump_list(snap.zt_pool.ladder, 10),
            "industry_distribution": _dump_list(
                snap.zt_pool.industry_distribution, 10
            ),
        },
        "dt_pool": _dump_list(snap.dt_pool, 10),
        "industry_top_gain": _dump_list(snap.industry_top_gain, 10),
        "industry_top_loss": _dump_list(snap.industry_top_loss, 5),
        "concept_top_gain": _dump_list(snap.concept_top_gain, 10),
        "concept_top_loss": _dump_list(snap.concept_top_loss, 5),
        "sector_money_flow_top": _dump_list(snap.sector_money_flow_top, 10),
        "sector_money_flow_bottom": _dump_list(snap.sector_money_flow_bottom, 5),
        "north_flow": snap.north_flow.model_dump(exclude_none=True),
        "main_money_flow_top": _dump_list(snap.main_money_flow_top, 10),
        "main_money_flow_bottom": _dump_list(snap.main_money_flow_bottom, 10),
        "lhb": {
            "total": snap.lhb.total,
            "famous_seat_count": snap.lhb.famous_seat_count,
            "institution_net_buy_yi": snap.lhb.institution_net_buy_yi,
            "institution_net_sell_yi": snap.lhb.institution_net_sell_yi,
            "top_net_buy": _dump_list(snap.lhb.top_net_buy, 8),
            "famous_seat_active": _dump_list(snap.lhb.famous_seat_active, 8),
        },
        "watchlist_observation": _dump_list(snap.watchlist_observation, 30),
        "holding_observation": _dump_list(snap.holding_observation, 30),
        "sentiment": snap.sentiment.model_dump(exclude_none=True),
        "risk_warnings": list(snap.risk_warnings),
        "headline_news": _dump_list(snap.headline_news, 5),
    }


# ---------------------------------------------------------------------- #
# 失败兜底：模板化 markdown
# ---------------------------------------------------------------------- #
def _fallback_template_summary(snap: MarketBriefSnapshot) -> str:
    """无 LLM 时的模板兜底；用 snap 数据填空，保证非空且有数据支撑."""
    lines: list[str] = []
    lines.append("> 模板生成（LLM 失败 / 未配置）")
    lines.append("")

    # ---------- 一句话定调 ---------- #
    lines.append("## 一句话定调")
    sentiment = snap.sentiment
    rationale = sentiment.rationale or "（情绪 rationale 缺失）"
    lines.append(
        f"当日情绪 **{sentiment.label}** ({sentiment.score}/100)：{rationale}"
    )
    lines.append("")

    # ---------- 大盘观察 ---------- #
    lines.append("## 大盘观察")
    if snap.indices:
        for idx in snap.indices:
            cp = idx.change_pct
            cp_str = f"{cp:+.2f}%" if cp is not None else "—"
            vol = (
                f"，成交 {idx.volume_yi:.0f} 亿"
                if idx.volume_yi is not None
                else ""
            )
            lines.append(f"- {idx.name}（{idx.code}）{cp_str}{vol}")
    else:
        lines.append("- （指数数据缺失）")
    mb = snap.market_breadth
    lines.append(
        f"- 市场宽度：上涨 {mb.advance} / 下跌 {mb.decline} / 涨停 "
        f"{mb.zt_count} / 跌停 {mb.dt_count}"
    )
    lines.append("")

    # ---------- 题材主线 ---------- #
    lines.append("## 题材主线")
    if snap.industry_top_gain:
        for i, b in enumerate(snap.industry_top_gain[:4], 1):
            cp = b.change_pct
            cp_str = f"{cp:+.2f}%" if cp is not None else "—"
            leader = b.leader_stock or ""
            lines.append(f"{i}. {b.name}（{cp_str}）领涨，龙头 {leader}")
    else:
        lines.append("- （板块数据缺失）")
    lines.append("")

    # ---------- 聪明钱动向 ---------- #
    lines.append("## 聪明钱动向")
    nf = snap.north_flow
    if nf.today_net_inflow_yi is not None:
        lines.append(
            f"- 北向当日净流入 {nf.today_net_inflow_yi:+.1f} 亿（趋势：{nf.trend}）"
        )
    else:
        lines.append("- 北向数据缺失")
    inst_net = snap.lhb.institution_net_buy_yi - snap.lhb.institution_net_sell_yi
    lines.append(
        f"- 龙虎榜机构净{'买入' if inst_net >= 0 else '卖出'} "
        f"{abs(inst_net):.1f} 亿"
    )
    if snap.lhb.famous_seat_active:
        names = ", ".join(
            f"{it.name}({it.code})" for it in snap.lhb.famous_seat_active[:3]
        )
        lines.append(f"- 知名席位活跃：{names}")
    lines.append("")

    # ---------- 风险提示 ---------- #
    lines.append("## 风险提示")
    if snap.risk_warnings:
        for w in snap.risk_warnings:
            lines.append(f"- {w}")
    else:
        lines.append("- 无显著风险信号")
    lines.append("")

    # ---------- 明日操作倾向 ---------- #
    lines.append("## 明日操作倾向")
    lines.append(f"- 倾向：**{sentiment.label}**（{sentiment.rationale}）")
    if snap.main_money_flow_top:
        codes = " / ".join(
            f"{it.name}({it.code})" for it in snap.main_money_flow_top[:5]
        )
        lines.append(f"- 主力资金 Top 关注：{codes}")
    lines.append("")

    lines.append("_由模板生成（LLM 未启用）_")
    lines.append("")
    lines.append("_仅供参考、不构成投资建议_")
    return "\n".join(lines)


__all__ = ["generate_ai_summary"]
