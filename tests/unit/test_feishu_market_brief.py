"""Sprint 18 Phase B M3 · 飞书市场速览推送 单元测试."""

from __future__ import annotations

from datetime import date, datetime
from unittest.mock import patch

import pytest

from analytics.market_brief_schema import (
    BoardItem,
    FamousSeat,
    IndexSpot,
    LHBStockItem,
    LHBView,
    MarketBreadth,
    MarketBriefSnapshot,
    NorthFlowView,
    SentimentLabel,
    StockMoneyFlowItem,
)
from signals import feishu_market_brief
from signals.feishu_market_brief import (
    _build_card_payload,
    send_market_brief,
)

pytestmark = pytest.mark.unit


def _full_snap() -> MarketBriefSnapshot:
    return MarketBriefSnapshot(
        date=date(2026, 5, 7),
        captured_at=datetime(2026, 5, 7, 17, 30, 0),
        indices=[
            IndexSpot(code="000001", name="上证指数", change_pct=0.85),
            IndexSpot(code="399001", name="深证成指", change_pct=1.02),
            IndexSpot(code="399006", name="创业板指", change_pct=1.35),
        ],
        market_breadth=MarketBreadth(
            advance=3920, decline=1349, zt_count=142, dt_count=8
        ),
        industry_top_gain=[
            BoardItem(
                name="半导体",
                change_pct=3.8,
                leader_stock="中芯国际",
                leader_change_pct=5.2,
            ),
            BoardItem(name="数字经济", change_pct=2.5, leader_stock="浪潮信息"),
            BoardItem(name="新能源", change_pct=1.5, leader_stock="宁德时代"),
        ],
        north_flow=NorthFlowView(
            today_net_inflow_yi=35.2, trend="持续加仓"
        ),
        main_money_flow_top=[
            StockMoneyFlowItem(code="600519", name="贵州茅台"),
            StockMoneyFlowItem(code="002594", name="比亚迪"),
            StockMoneyFlowItem(code="300750", name="宁德时代"),
        ],
        lhb=LHBView(
            total=20,
            famous_seat_count=5,
            institution_net_buy_yi=3.5,
            famous_seat_active=[
                LHBStockItem(
                    code="600506",
                    name="香梨股份",
                    famous_seat=FamousSeat(alias="章盟主", type="游资"),
                )
            ],
        ),
        sentiment=SentimentLabel(
            score=68, label="进攻", rationale="持仓延续，新仓审慎追高"
        ),
        risk_warnings=["3 只 ST 涨停（投机情绪过热）", "炸板率 18% 偏高"],
    )


# ---------------------------------------------------------------------- #
# payload 构造
# ---------------------------------------------------------------------- #
class TestBuildCardPayload:
    def test_full_card_contents(self) -> None:
        snap = _full_snap()
        payload = _build_card_payload(
            snap, web_base_url="https://qt.example.com"
        )
        # 标题 + 颜色（进攻 → 绿色）
        header = payload["card"]["header"]
        assert "2026-05-07" in header["title"]["content"]
        assert "市场速览" in header["title"]["content"]
        assert header["template"] == "green"

        body_md = payload["card"]["elements"][0]["text"]["content"]
        # emoji + label
        assert "🟢" in body_md
        assert "进攻" in body_md
        assert "68/100" in body_md
        # 大盘
        assert "上证 +0.85%" in body_md
        assert "深证 +1.02%" in body_md
        assert "创业板 +1.35%" in body_md
        # 宽度
        assert "3920 涨" in body_md
        assert "1349 跌" in body_md
        # 北向
        assert "+35.1 亿" in body_md or "+35.2 亿" in body_md
        # 主线
        assert "半导体" in body_md
        assert "中芯国际" in body_md
        # 聪明钱
        assert "机构净买" in body_md
        assert "章盟主" in body_md
        # 主力流入
        assert "600519" in body_md
        # 风险
        assert "ST" in body_md
        # 操作建议
        assert "持仓延续" in body_md
        # Web 链接
        assert "qt.example.com/market-brief" in body_md

    def test_defensive_label_uses_red_theme(self) -> None:
        snap = _full_snap()
        snap.sentiment = SentimentLabel(score=20, label="防御", rationale="风险 / 防御")
        payload = _build_card_payload(snap)
        assert payload["card"]["header"]["template"] == "red"
        body = payload["card"]["elements"][0]["text"]["content"]
        assert "🔴" in body
        assert "防御" in body

    def test_balanced_label_uses_grey_theme(self) -> None:
        snap = _full_snap()
        snap.sentiment = SentimentLabel(score=50, label="平衡", rationale="—")
        payload = _build_card_payload(snap)
        assert payload["card"]["header"]["template"] == "grey"
        body = payload["card"]["elements"][0]["text"]["content"]
        assert "⚪" in body

    def test_empty_snapshot_still_builds(self) -> None:
        """极端：snapshot 全空也能产出卡片不抛."""
        empty = MarketBriefSnapshot(
            date=date(2026, 5, 7),
            captured_at=datetime(2026, 5, 7, 17, 30, 0),
        )
        payload = _build_card_payload(empty)
        body = payload["card"]["elements"][0]["text"]["content"]
        # 缺数据时应有占位提示
        assert "—" in body
        assert "市场速览" in payload["card"]["header"]["title"]["content"]
        assert "无显著风险信号" in body

    def test_no_web_url_omits_link(self) -> None:
        snap = _full_snap()
        payload = _build_card_payload(snap, web_base_url=None)
        body = payload["card"]["elements"][0]["text"]["content"]
        assert "查看完整报告" not in body


# ---------------------------------------------------------------------- #
# send_market_brief
# ---------------------------------------------------------------------- #
class TestSendMarketBrief:
    def test_send_success_calls_post_card(self) -> None:
        snap = _full_snap()
        with patch.object(
            feishu_market_brief, "_post_card", return_value=True
        ) as mock_post:
            ok = send_market_brief(snap, web_base_url="https://x.com")
        assert ok is True
        assert mock_post.call_count == 1
        sent_payload = mock_post.call_args[0][0]
        assert sent_payload["msg_type"] == "interactive"

    def test_send_failure_returns_false(self) -> None:
        snap = _full_snap()
        with patch.object(feishu_market_brief, "_post_card", return_value=False):
            ok = send_market_brief(snap)
        assert ok is False

    def test_post_card_exception_swallowed(self) -> None:
        snap = _full_snap()
        with patch.object(
            feishu_market_brief,
            "_post_card",
            side_effect=RuntimeError("boom"),
        ):
            ok = send_market_brief(snap)
        assert ok is False
