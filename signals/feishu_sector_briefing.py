"""板块每日简报 → 飞书 interactive card 推送.

布局（紧凑、不刷屏，限 ~10 行内）：

::

    🌅 板块资金主线日报 · 2026-05-14 evening                 [header]
    ──────────────────────────────────────────────
    🎯 主题：半导体复苏 · 置信度 78 · 演进 ↗ 新主线         [hero md]

    🚀 新冒头
      · 半导体 ↑15 名 +35.6 亿 · AI 算力推升
      · 储能 ↑6 名 +18.4 亿 · 隔夜消息

    📈 持续主线
      · 白酒 +12.5 亿 · 5d 累计 + 主力净流入

    📉 资金撤离
      · 房地产 ↓8 名

    📋 明日关注
      · 600519 茅台 · 主线龙头蓄势
      · 002594 比亚迪 · 储能板块龙头

    ⚠️ 风险
      · 美联储利率决议；外资流出
    ──────────────────────────────────────────────
    [打开完整日报]                                          [action button]

依赖：``signals.feishu._post_card`` 复用已有的沙盒 / Webhook 路径。
"""

from __future__ import annotations

import logging
import os
from typing import Any

from signals.feishu import (
    _post_card,
    get_webhook_url,
    is_sandbox,
    sandbox_record,
)

logger = logging.getLogger(__name__)

# 简报详情页深链 base url；未配置时按钮指向 # 不跳转
ENV_WEB_URL = "QT_WEB_URL"

_THEME_EVOLUTION_BADGE = {
    "新主线": "↗ 新主线",
    "持续": "→ 持续",
    "切换": "⇄ 切换",
    "震荡": "～ 震荡",
}


def _confidence_template(confidence: int, degraded: bool = False) -> str:
    """根据置信度选飞书卡片主题色；降级一律 grey 让用户一眼识别."""
    if degraded:
        return "grey"
    if confidence >= 70:
        return "green"
    if confidence >= 40:
        return "blue"
    return "grey"


def _slot_label(slot: str) -> str:
    return {
        "morning": "早盘前",
        "evening": "盘后",
        "manual": "手动",
    }.get(slot, slot)


def _fmt_brief_line(it: dict[str, Any]) -> str:
    """单板块一行：『名称 ↑N名 +X.X 亿 · reason』."""
    name = it.get("name") or "?"
    parts = [f"**{name}**"]
    delta = it.get("rank_delta")
    if isinstance(delta, int) and delta != 0:
        if delta < 0:  # 上升
            parts.append(f"↑{abs(delta)}名")
        else:
            parts.append(f"↓{delta}名")
    inflow = it.get("net_inflow_yi")
    if isinstance(inflow, (int, float)):
        parts.append(f"{inflow:+.1f}亿")
    head = " ".join(parts)
    reason = (it.get("reason") or "").strip()
    return f"· {head} · {reason}" if reason else f"· {head}"


def _build_body_md(briefing: dict[str, Any]) -> str:
    """拼飞书 lark_md 富文本正文."""
    confidence = briefing.get("confidence") or 0
    main_theme = briefing.get("main_theme") or "—"
    evolution = briefing.get("theme_evolution") or "持续"
    badge = _THEME_EVOLUTION_BADGE.get(evolution, evolution)
    degraded = bool(briefing.get("degraded"))

    lines: list[str] = []

    # 降级提示置顶（一眼识别）
    if degraded:
        lines.append(
            "⚠️ **数据降级**：push2.eastmoney.com 不可用，已切换 Sina 兜底源；"
            "5日 / 10日 历史缺失，净流入用『成交额』近似 — **仅供参考**"
        )
        lines.append("")

    # Hero
    lines.append(
        f"🎯 **{main_theme}** · 置信度 **{confidence}** · 演进 **{badge}**"
    )
    lines.append("")

    # 新冒头
    emerging = briefing.get("emerging_sectors") or []
    if emerging:
        lines.append("**🚀 新冒头**")
        for it in emerging[:5]:
            lines.append(_fmt_brief_line(it))
        lines.append("")

    # 持续主线
    cont = briefing.get("continuation_sectors") or []
    if cont:
        lines.append("**📈 持续主线**")
        for it in cont[:4]:
            lines.append(_fmt_brief_line(it))
        lines.append("")

    # 撤离
    fading = briefing.get("fading_sectors") or []
    if fading:
        lines.append("**📉 资金撤离**")
        for it in fading[:4]:
            lines.append(_fmt_brief_line(it))
        lines.append("")

    # 明日关注
    watch = briefing.get("tomorrow_watch") or []
    if watch:
        lines.append("**📋 明日关注**")
        for it in watch[:5]:
            code = it.get("code") or ""
            name = it.get("name") or ""
            reason = (it.get("reason") or "").strip()
            lines.append(f"· `{code}` **{name}** · {reason}")
        lines.append("")

    # 风险
    risks = briefing.get("risk_alerts") or []
    if risks:
        lines.append("**⚠️ 风险**")
        for r in risks[:4]:
            lines.append(f"· {r}")

    return "\n".join(lines).rstrip()


def _build_card_payload(
    briefing: dict[str, Any],
    *,
    briefing_id: int | None = None,
    deep_link_base: str | None = None,
) -> dict[str, Any]:
    """构造飞书 interactive card payload.

    与 :func:`signals.feishu._build_card` 同结构，但底部带 action button
    跳到 ``{deep_link_base}/sectors?tab=briefing&id=N``.
    """
    briefing_date = briefing.get("briefing_date") or briefing.get("as_of", "")[:10]
    slot = briefing.get("slot") or "manual"
    confidence = briefing.get("confidence") or 0
    degraded = bool(briefing.get("degraded"))

    title_prefix = "⚠️ " if degraded else "🌅 "
    title = (
        f"{title_prefix}板块资金主线日报 · {briefing_date} "
        f"{_slot_label(slot)}"
        + ("（降级源）" if degraded else "")
    )
    body_md = _build_body_md(briefing)

    elements: list[dict[str, Any]] = [
        {"tag": "div", "text": {"tag": "lark_md", "content": body_md}},
    ]

    # 深链按钮
    url_base = deep_link_base or os.environ.get(ENV_WEB_URL, "").strip()
    if url_base and briefing_id is not None:
        deep_url = f"{url_base.rstrip('/')}/sectors?tab=briefing&id={briefing_id}"
        elements.append({"tag": "hr"})
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "🔗 打开完整日报"},
                        "type": "primary",
                        "url": deep_url,
                    }
                ],
            }
        )

    note = (
        f"as_of {briefing.get('as_of', '')} · provider "
        f"{briefing.get('provider') or '?'} · ¥{briefing.get('cost_yuan') or 0:.4f}"
    )
    elements.append({"tag": "hr"})
    elements.append(
        {
            "tag": "note",
            "elements": [{"tag": "plain_text", "content": note}],
        }
    )

    return {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": title},
                "template": _confidence_template(confidence, degraded),
            },
            "elements": elements,
        },
    }


def push_sector_briefing(
    briefing: dict[str, Any],
    *,
    briefing_id: int | None = None,
    deep_link_base: str | None = None,
) -> bool:
    """构造卡片并推送到飞书 Webhook（沙盒模式时只入 ring buffer + 日志）.

    :returns: True = 成功（含沙盒）；False = 推送失败。
    """
    payload = _build_card_payload(
        briefing, briefing_id=briefing_id, deep_link_base=deep_link_base,
    )

    if is_sandbox():
        sandbox_record(payload)
        logger.info(
            "[飞书沙盒] 拦截板块简报: id=%s theme=%s",
            briefing_id, briefing.get("main_theme"),
        )
        return True

    url = get_webhook_url()
    if not url:
        logger.warning("未配置飞书 Webhook，跳过板块简报推送")
        return False

    return _post_card(payload)


__all__ = [
    "push_sector_briefing",
    "_build_card_payload",  # 单测用
]
