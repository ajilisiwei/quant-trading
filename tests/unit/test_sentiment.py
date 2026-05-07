"""Sprint 18 Phase B M3 · 情绪指数 + 风险规则 单元测试."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from analytics.market_brief_schema import (
    IndexSpot,
    LHBStockItem,
    LHBView,
    MarketBreadth,
    MarketBriefSnapshot,
    NorthFlowView,
    ZTPoolView,
    ZTStock,
)
from analytics.sentiment import compute_risk_warnings, compute_sentiment

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# 辅助：构造 snapshot
# ---------------------------------------------------------------------- #
def _make_snap(
    *,
    sh_pct: float = 0.0,
    sz_pct: float = 0.0,
    cy_pct: float = 0.0,
    zt: int = 0,
    dt: int = 0,
    zb_rate_pct: float | None = None,
    north_today: float | None = None,
    north_5d: float | None = None,
    north_trend: str = "震荡",
    inst_buy: float = 0.0,
    inst_sell: float = 0.0,
    zt_items: list[ZTStock] | None = None,
) -> MarketBriefSnapshot:
    return MarketBriefSnapshot(
        date=date(2026, 5, 7),
        captured_at=datetime(2026, 5, 7, 17, 30, 0),
        indices=[
            IndexSpot(code="000001", name="上证指数", change_pct=sh_pct),
            IndexSpot(code="399001", name="深证成指", change_pct=sz_pct),
            IndexSpot(code="399006", name="创业板指", change_pct=cy_pct),
        ],
        market_breadth=MarketBreadth(
            advance=2000,
            decline=2000,
            zt_count=zt,
            dt_count=dt,
            zb_rate_pct=zb_rate_pct,
        ),
        zt_pool=ZTPoolView(items=zt_items or []),
        north_flow=NorthFlowView(
            today_net_inflow_yi=north_today,
            last_5d_net_inflow_yi=north_5d,
            trend=north_trend,
        ),
        lhb=LHBView(
            institution_net_buy_yi=inst_buy,
            institution_net_sell_yi=inst_sell,
        ),
    )


# ---------------------------------------------------------------------- #
# 情绪指数
# ---------------------------------------------------------------------- #
class TestSentiment:
    def test_extreme_bullish(self) -> None:
        """极度乐观：指数涨 3% + 涨停 200 + 北向 +100 亿 → 进攻 / score >= 80."""
        snap = _make_snap(
            sh_pct=3.0,
            sz_pct=3.0,
            cy_pct=3.0,
            zt=200,
            dt=2,
            zb_rate_pct=5.0,
            north_today=100.0,
            north_5d=200.0,
            north_trend="持续加仓",
            inst_buy=8.0,
        )
        sent = compute_sentiment(snap)
        assert sent.score >= 80
        assert sent.label == "进攻"
        assert "进攻" in sent.rationale

    def test_extreme_bearish(self) -> None:
        """极度悲观：指数跌 2% + 涨停 5 + 跌停 50 + 北向 -50 亿 → 防御 / score <= 30."""
        snap = _make_snap(
            sh_pct=-2.0,
            sz_pct=-2.0,
            cy_pct=-3.0,
            zt=5,
            dt=50,
            zb_rate_pct=35.0,
            north_today=-50.0,
            north_5d=-200.0,
            north_trend="持续减仓",
            inst_sell=8.0,
        )
        sent = compute_sentiment(snap)
        assert sent.score <= 30
        assert sent.label == "防御"
        assert "防御" in sent.rationale

    def test_neutral_balanced(self) -> None:
        """平盘 / 中性 → 平衡 / 40 <= score < 70."""
        snap = _make_snap(
            sh_pct=0.1,
            sz_pct=-0.1,
            cy_pct=0.0,
            zt=30,
            dt=10,
            zb_rate_pct=15.0,
            north_today=0.0,
        )
        sent = compute_sentiment(snap)
        assert 40 <= sent.score < 70
        assert sent.label == "平衡"

    def test_score_clipped_to_100(self) -> None:
        """边界值：极端值不会超 100."""
        snap = _make_snap(
            sh_pct=10.0,
            sz_pct=10.0,
            cy_pct=10.0,
            zt=500,
            dt=0,
            zb_rate_pct=0.0,
            north_today=200.0,
            inst_buy=50.0,
        )
        sent = compute_sentiment(snap)
        assert sent.score == 100
        assert sent.label == "进攻"

    def test_score_clipped_to_0(self) -> None:
        """边界值：极端负不会低于 0."""
        snap = _make_snap(
            sh_pct=-10.0,
            sz_pct=-10.0,
            cy_pct=-10.0,
            zt=0,
            dt=300,
            zb_rate_pct=80.0,
            north_today=-200.0,
            inst_sell=50.0,
        )
        sent = compute_sentiment(snap)
        assert sent.score == 0
        assert sent.label == "防御"


# ---------------------------------------------------------------------- #
# 风险规则
# ---------------------------------------------------------------------- #
class TestRiskWarnings:
    def test_high_zb_rate(self) -> None:
        """炸板率 30% → 命中『接力意愿弱』."""
        snap = _make_snap(zb_rate_pct=30.0)
        warns = compute_risk_warnings(snap)
        assert any("接力意愿" in w for w in warns)

    def test_st_zt_overheat(self) -> None:
        """5 只 ST 涨停 → 命中『投机情绪过热』."""
        zt_items = [
            ZTStock(code=f"00000{i}", name=f"ST 测试{i}") for i in range(5)
        ]
        snap = _make_snap(zt_items=zt_items)
        warns = compute_risk_warnings(snap)
        assert any("ST" in w and "投机" in w for w in warns)

    def test_north_continuous_outflow(self) -> None:
        """北向持续减仓 + 5 日累计 -60 亿 → 命中『资金外流』."""
        snap = _make_snap(
            north_5d=-60.0,
            north_trend="持续减仓",
        )
        warns = compute_risk_warnings(snap)
        assert any("资金外流" in w for w in warns)

    def test_growth_diverge(self) -> None:
        """创业板 -2.5% 同时上证 +0.5% → 结构分化."""
        snap = _make_snap(sh_pct=0.5, cy_pct=-2.5)
        warns = compute_risk_warnings(snap)
        assert any("结构分化" in w for w in warns)

    def test_institution_net_sell(self) -> None:
        """机构净卖出 6 亿 → 命中『机构资金离场』."""
        snap = _make_snap(inst_sell=6.0, inst_buy=0.0)
        warns = compute_risk_warnings(snap)
        assert any("机构净卖出" in w for w in warns)

    def test_all_clean(self) -> None:
        """全部正常 → 返回空 list."""
        snap = _make_snap(
            sh_pct=0.5,
            sz_pct=0.5,
            cy_pct=0.5,
            zb_rate_pct=8.0,
            north_today=10.0,
            north_5d=20.0,
            north_trend="震荡",
        )
        warns = compute_risk_warnings(snap)
        assert warns == []
