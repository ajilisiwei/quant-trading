"""Sprint 18 Phase B · M3 · 飞书每日市场速览推送.

输入 :class:`MarketBriefSnapshot` → 构造卡片 → 调 ``signals.feishu._post_card``.

设计要点：

- 卡片样式严格按 ``docs/sprints/sprint-18-phase-b-market-brief.md § 5.3``。
- emoji / 主题色按 sentiment.label 映射。
- 任何字段缺失都不抛，缺啥跳过；保证『极端 case 也能推一张卡』。
- 沙盒模式（``QT_FEISHU_SANDBOX=1``）走 ring buffer，不打 HTTP（继承 ``_post_card``）。
"""

from __future__ import annotations

import logging
from typing import Any

from analytics.market_brief_schema import MarketBriefSnapshot
from signals.feishu import _build_card, _post_card

logger = logging.getLogger(__name__)


# 情绪 label → (emoji, 主题色)
_SENTIMENT_THEME: dict[str, tuple[str, str]] = {
    "进攻": ("🟢", "green"),
    "平衡": ("⚪", "grey"),
    "防御": ("🔴", "red"),
}


# ---------------------------------------------------------------------- #
# 单元拼装函数（pure，便于测试）
# ---------------------------------------------------------------------- #
def _fmt_pct(value: float | None) -> str:
    return f"{value:+.2f}%" if value is not None else "—"


def _fmt_yi(value: float | None) -> str:
    return f"{value:+.1f} 亿" if value is not None else "—"


def _index_by_code(snap: MarketBriefSnapshot, code: str) -> Any | None:
    for idx in snap.indices:
        if idx.code == code:
            return idx
    return None


def _build_indices_line(snap: MarketBriefSnapshot) -> str:
    sh = _index_by_code(snap, "000001")
    sz = _index_by_code(snap, "399001")
    cy = _index_by_code(snap, "399006")
    return (
        f"大盘：上证 {_fmt_pct(sh.change_pct if sh else None)} / "
        f"深证 {_fmt_pct(sz.change_pct if sz else None)} / "
        f"创业板 {_fmt_pct(cy.change_pct if cy else None)}"
    )


def _build_breadth_line(snap: MarketBriefSnapshot) -> str:
    mb = snap.market_breadth
    return (
        f"宽度：{mb.advance} 涨 / {mb.decline} 跌 / "
        f"涨停 {mb.zt_count} / 跌停 {mb.dt_count}"
    )


def _build_north_line(snap: MarketBriefSnapshot) -> str:
    nf = snap.north_flow
    today = (
        f"{nf.today_net_inflow_yi:+.1f} 亿"
        if nf.today_net_inflow_yi is not None
        else "—"
    )
    trend = nf.trend or "unknown"
    return f"北向：{today}（{trend}）"


def _build_main_lines(snap: MarketBriefSnapshot) -> list[str]:
    """题材主线 Top 3（行业涨幅 + 龙头）."""
    out: list[str] = ["🔥 **主线**"]
    if not snap.industry_top_gain:
        out.append("- （板块数据缺失）")
        return out
    for i, b in enumerate(snap.industry_top_gain[:3], 1):
        leader = ""
        if b.leader_stock:
            leader_pct = (
                f" {_fmt_pct(b.leader_change_pct)}"
                if b.leader_change_pct is not None
                else ""
            )
            leader = f"，龙头 {b.leader_stock}{leader_pct}"
        out.append(f"{i}. {b.name}（{_fmt_pct(b.change_pct)}）领涨{leader}")
    return out


def _build_smart_money_lines(snap: MarketBriefSnapshot) -> list[str]:
    """聪明钱：机构净买入 / 知名席位 / 主力流入 Top."""
    out: list[str] = ["💰 **聪明钱**"]
    inst_net = snap.lhb.institution_net_buy_yi - snap.lhb.institution_net_sell_yi
    if abs(inst_net) >= 0.1 or snap.lhb.total > 0:
        seat_alias = ""
        if snap.lhb.famous_seat_active:
            first = snap.lhb.famous_seat_active[0]
            if first.famous_seat:
                seat_alias = f"（{first.famous_seat.alias} 上榜 {first.name}）"
        out.append(
            f"· 机构净{'买' if inst_net >= 0 else '卖'} "
            f"{abs(inst_net):.1f} 亿{seat_alias}"
        )

    if snap.main_money_flow_top:
        codes = " / ".join(
            it.code for it in snap.main_money_flow_top[:3]
        )
        out.append(f"· 主力流入 Top: {codes}")

    if len(out) == 1:
        out.append("· （龙虎榜 / 主力资金数据缺失）")
    return out


def _build_risk_lines(snap: MarketBriefSnapshot) -> list[str]:
    out: list[str] = ["⚠️ **风险**"]
    if snap.risk_warnings:
        for w in snap.risk_warnings[:3]:
            out.append(f"· {w}")
    else:
        out.append("· 无显著风险信号")
    return out


def _build_card_payload(
    snap: MarketBriefSnapshot,
    *,
    web_base_url: str | None = None,
) -> dict[str, Any]:
    """构造完整卡片 payload（不发送，便于单测）."""
    sentiment = snap.sentiment
    emoji, color = _SENTIMENT_THEME.get(sentiment.label, ("⚪", "grey"))

    title = f"📊 {snap.date.isoformat()} 市场速览"

    body_parts: list[str] = []
    body_parts.append(
        f"{emoji} **{sentiment.label}** · 情绪 {sentiment.score}/100"
    )
    body_parts.append("")
    body_parts.append(_build_indices_line(snap))
    body_parts.append(_build_breadth_line(snap))
    body_parts.append(_build_north_line(snap))
    body_parts.append("")
    body_parts.extend(_build_main_lines(snap))
    body_parts.append("")
    body_parts.extend(_build_smart_money_lines(snap))
    body_parts.append("")
    body_parts.extend(_build_risk_lines(snap))
    body_parts.append("")
    body_parts.append(f"🎯 **操作建议**：{sentiment.rationale or '（暂无）'}")

    if web_base_url:
        url = web_base_url.rstrip("/") + "/market-brief"
        body_parts.append("")
        body_parts.append(f"[查看完整报告]({url})")

    body_md = "\n".join(body_parts)
    note = f"快照时间 {snap.captured_at.strftime('%Y-%m-%d %H:%M:%S')}"
    return _build_card(title, color, body_md, note)


# ---------------------------------------------------------------------- #
# 对外 API
# ---------------------------------------------------------------------- #
def send_market_brief(
    snap: MarketBriefSnapshot,
    *,
    web_base_url: str | None = None,
) -> bool:
    """构造卡片并推送到飞书.

    :param snap: 已聚合好的 snapshot（M2 + M3 + 可选 M4）。
    :param web_base_url: Web 完整报告链接的 base，例如 ``https://qt.example.com``；
        ``None`` 时不渲染链接段。
    :returns: 推送成功返回 True；失败 logger.warning + 返回 False（不抛异常）。
    """
    try:
        payload = _build_card_payload(snap, web_base_url=web_base_url)
    except Exception as exc:  # noqa: BLE001
        logger.warning("飞书市场速览卡片构造失败: %s", exc)
        return False

    try:
        return bool(_post_card(payload))
    except Exception as exc:  # noqa: BLE001
        logger.warning("飞书市场速览推送失败: %s", exc)
        return False


__all__ = ["send_market_brief"]
