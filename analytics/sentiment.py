"""Sprint 18 Phase B · M3 · 情绪指数 + 风险规则.

纯函数：输入已聚合好的 :class:`MarketBriefSnapshot`，输出情绪标签 / 风险警告。
不做任何 IO，便于单测和回放。

设计要点：

- 加权打分（0-100）→ label 三档（进攻 / 平衡 / 防御）。
- rationale 拼一句话，方便飞书 / LLM prompt 直接引用。
- risk_warnings 走规则模板，命中即加，可叠加多条；不命中保持空 list。
"""

from __future__ import annotations

import logging

from analytics.market_brief_schema import (
    MarketBriefSnapshot,
    SentimentLabel,
)
from data.ashare_rules import is_st_stock

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 内部工具
# ---------------------------------------------------------------------- #
def _index_change(snap: MarketBriefSnapshot, code: str) -> float:
    """读取指定指数 change_pct（缺失记 0）."""
    for idx in snap.indices:
        if idx.code == code and idx.change_pct is not None:
            return float(idx.change_pct)
    return 0.0


def _clip(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


# ---------------------------------------------------------------------- #
# 情绪指数
# ---------------------------------------------------------------------- #
def compute_sentiment(snap: MarketBriefSnapshot) -> SentimentLabel:
    """根据 snap 关键 KPI 算 0-100 分情绪指数 + label + 一句话 rationale.

    打分维度：

    - 大盘指数加权（上证 0.4 / 深证 0.3 / 创业板 0.3）：每 +1% +5 分。
    - 涨停 - 跌停（市场宽度）：``(zt - dt) * 0.3`` 直接加分。
    - 炸板率：< 10% +5；10-25% 0；> 25% -10。
    - 北向当日：> +30 亿 +10、> +10 亿 +5、< -30 亿 -10、< -10 亿 -5。
    - 龙虎榜机构净买入 / 1 亿 → 直接加分。

    最终 clip 到 [0, 100]，label 映射：

    - score >= 70 → "进攻"
    - score >= 40 → "平衡"
    - 否则       → "防御"
    """

    # 基线 50 分（中性）
    score: float = 50.0

    # ---------- 1. 大盘指数加权 ---------- #
    sh_pct = _index_change(snap, "000001")
    sz_pct = _index_change(snap, "399001")
    cy_pct = _index_change(snap, "399006")
    weighted_pct = sh_pct * 0.4 + sz_pct * 0.3 + cy_pct * 0.3
    score += weighted_pct * 5.0

    # ---------- 2. 市场宽度（涨停 - 跌停） ---------- #
    zt = snap.market_breadth.zt_count
    dt = snap.market_breadth.dt_count
    score += (zt - dt) * 0.3

    # ---------- 3. 炸板率 ---------- #
    zb_rate = snap.market_breadth.zb_rate_pct
    if zb_rate is not None:
        if zb_rate < 10:
            score += 5
        elif zb_rate > 25:
            score -= 10
        # 10-25% 区间不加不减

    # ---------- 4. 北向当日 ---------- #
    north_today = snap.north_flow.today_net_inflow_yi
    if north_today is not None:
        if north_today > 30:
            score += 10
        elif north_today > 10:
            score += 5
        elif north_today < -30:
            score -= 10
        elif north_today < -10:
            score -= 5

    # ---------- 5. 龙虎榜机构净买入 ---------- #
    inst_net = (
        snap.lhb.institution_net_buy_yi - snap.lhb.institution_net_sell_yi
    )
    score += inst_net  # 1 亿 = 1 分

    final_score = int(round(_clip(score)))

    # ---------- label 映射 ---------- #
    if final_score >= 70:
        label = "进攻"
    elif final_score >= 40:
        label = "平衡"
    else:
        label = "防御"

    # ---------- rationale ---------- #
    rationale = _format_rationale(
        weighted_pct=weighted_pct,
        zt=zt,
        dt=dt,
        north_today=north_today,
        inst_net=inst_net,
        label=label,
    )

    return SentimentLabel(score=final_score, label=label, rationale=rationale)


def _format_rationale(
    *,
    weighted_pct: float,
    zt: int,
    dt: int,
    north_today: float | None,
    inst_net: float,
    label: str,
) -> str:
    """拼一句话 rationale，便于飞书 / LLM 直接引用."""
    parts: list[str] = [f"大盘加权 {weighted_pct:+.2f}%"]
    parts.append(f"涨停 {zt} vs 跌停 {dt}")
    if north_today is not None:
        parts.append(f"北向 {north_today:+.1f} 亿")
    if abs(inst_net) >= 0.5:
        parts.append(f"机构净{'买' if inst_net > 0 else '卖'} {inst_net:+.1f} 亿")
    body = " / ".join(parts)
    return f"{body} → {label}"


# ---------------------------------------------------------------------- #
# 风险规则
# ---------------------------------------------------------------------- #
def compute_risk_warnings(snap: MarketBriefSnapshot) -> list[str]:
    """命中规则模板的全部追加进 list，不命中返回空 list."""
    warnings: list[str] = []

    # ---------- R1. 炸板率 > 25% ---------- #
    zb_rate = snap.market_breadth.zb_rate_pct
    if zb_rate is not None and zb_rate > 25:
        warnings.append(f"炸板率 {zb_rate:.1f}% 偏高，接力意愿弱")

    # ---------- R2. 涨停里 ST 数量 > 3 ---------- #
    st_zt_count = sum(1 for s in snap.zt_pool.items if is_st_stock(s.name))
    if st_zt_count > 3:
        warnings.append(f"{st_zt_count} 只 ST 涨停（投机情绪过热）")

    # ---------- R3. 北向连续减仓 + 5 日累计 < -50 亿 ---------- #
    nf_trend = snap.north_flow.trend or ""
    nf_5d = snap.north_flow.last_5d_net_inflow_yi
    if (
        nf_trend in ("持续减仓", "倾向减仓")
        and nf_5d is not None
        and nf_5d < -50
    ):
        warnings.append(f"北向连续减仓 {nf_5d:.1f} 亿，资金外流")

    # ---------- R4. 创业板 < -2% 同时上证 > 0% ---------- #
    sh_pct = _index_change(snap, "000001")
    cy_pct = _index_change(snap, "399006")
    if cy_pct < -2 and sh_pct > 0:
        warnings.append(
            f"创业板 {cy_pct:+.2f}% 大幅落后大盘（上证 {sh_pct:+.2f}%），结构分化"
        )

    # ---------- R5. 机构净卖出 > 5 亿 ---------- #
    inst_net = snap.lhb.institution_net_buy_yi - snap.lhb.institution_net_sell_yi
    if inst_net < -5:
        warnings.append(f"机构净卖出 {abs(inst_net):.1f} 亿，机构资金离场")

    return warnings


__all__ = ["compute_sentiment", "compute_risk_warnings"]
