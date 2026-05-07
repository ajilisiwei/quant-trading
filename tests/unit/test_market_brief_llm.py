"""Sprint 18 Phase B M4 · LLM 分析层 单元测试."""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from analytics.market_brief_llm import (
    _compact_snapshot,
    _fallback_template_summary,
    generate_ai_summary,
)
from analytics.market_brief_schema import (
    BoardItem,
    IndexSpot,
    LHBStockItem,
    LHBView,
    MarketBreadth,
    MarketBriefSnapshot,
    NorthFlowView,
    SentimentLabel,
    StockMoneyFlowItem,
    ZTPoolView,
    ZTStock,
)

pytestmark = pytest.mark.unit


def _sample_snap() -> MarketBriefSnapshot:
    return MarketBriefSnapshot(
        date=date(2026, 5, 7),
        captured_at=datetime(2026, 5, 7, 17, 30, 0),
        indices=[
            IndexSpot(code="000001", name="上证指数", change_pct=0.85),
            IndexSpot(code="399001", name="深证成指", change_pct=1.02),
            IndexSpot(code="399006", name="创业板指", change_pct=1.35),
        ],
        market_breadth=MarketBreadth(
            advance=3920, decline=1349, zt_count=142, dt_count=8, zb_rate_pct=12.0
        ),
        zt_pool=ZTPoolView(
            total=142,
            items=[ZTStock(code="600506", name="香梨股份", lianban=3)],
        ),
        industry_top_gain=[
            BoardItem(
                name="半导体", change_pct=3.8, leader_stock="中芯国际",
                leader_change_pct=5.2,
            ),
            BoardItem(name="数字经济", change_pct=2.5, leader_stock="浪潮信息"),
        ],
        north_flow=NorthFlowView(
            today_net_inflow_yi=35.2,
            last_5d_net_inflow_yi=120.0,
            trend="持续加仓",
        ),
        main_money_flow_top=[
            StockMoneyFlowItem(code="600519", name="贵州茅台", main_net_inflow_yi=5.0),
            StockMoneyFlowItem(code="002594", name="比亚迪", main_net_inflow_yi=4.0),
        ],
        lhb=LHBView(
            total=20,
            famous_seat_count=5,
            institution_net_buy_yi=3.5,
            top_net_buy=[
                LHBStockItem(code="600506", name="香梨股份", net_buy_yi=0.8),
            ],
        ),
        sentiment=SentimentLabel(score=68, label="进攻", rationale="测试 rationale"),
        risk_warnings=["ST 板块异动"],
    )


# ---------------------------------------------------------------------- #
# generate_ai_summary
# ---------------------------------------------------------------------- #
class TestGenerateAISummary:
    def test_calls_provider_and_returns_content(self) -> None:
        """provider 注入 → 返回 content；prompt 含 snap 关键数据."""
        snap = _sample_snap()
        captured: dict = {}

        def _fake_chat(messages, **kwargs):
            captured["messages"] = messages
            captured["kwargs"] = kwargs
            return SimpleNamespace(content="# 测试 markdown 输出")

        provider = SimpleNamespace(chat=_fake_chat)
        out = generate_ai_summary(snap, provider=provider)
        assert out == "# 测试 markdown 输出"

        # prompt 系统消息含结构化标题；user 消息含关键 KPI（半导体 / 北向）
        all_text = ""
        for m in captured["messages"]:
            all_text += getattr(m, "content", "") if not isinstance(m, dict) else m["content"]
        assert "一句话定调" in all_text
        assert "半导体" in all_text
        assert "中芯国际" in all_text
        assert "35.2" in all_text or "35.20" in all_text  # 北向

    def test_provider_exception_falls_back(self) -> None:
        """provider.chat 抛异常 → fallback；含『LLM 未启用』标记."""
        snap = _sample_snap()

        def _bad_chat(messages, **kwargs):
            raise RuntimeError("API down")

        provider = SimpleNamespace(chat=_bad_chat)
        out = generate_ai_summary(snap, provider=provider)
        assert "LLM 未启用" in out
        assert "## 一句话定调" in out
        assert "进攻" in out
        # 末尾免责声明
        assert "仅供参考" in out

    def test_provider_empty_content_falls_back(self) -> None:
        """provider 返回空 content → fallback."""
        snap = _sample_snap()
        provider = SimpleNamespace(
            chat=lambda messages, **kw: SimpleNamespace(content="   ")
        )
        out = generate_ai_summary(snap, provider=provider)
        assert "LLM 未启用" in out


class TestFallbackTemplate:
    def test_fallback_contains_kpis(self) -> None:
        snap = _sample_snap()
        out = _fallback_template_summary(snap)
        assert "## 一句话定调" in out
        assert "## 大盘观察" in out
        assert "## 题材主线" in out
        assert "## 聪明钱动向" in out
        assert "## 风险提示" in out
        assert "## 明日操作倾向" in out
        assert "上证指数" in out
        assert "半导体" in out
        assert "ST 板块异动" in out  # risk_warnings
        assert "进攻" in out
        assert "LLM 未启用" in out

    def test_fallback_handles_empty_snapshot(self) -> None:
        """极端：几乎全空也能产出 markdown 不抛."""
        snap = MarketBriefSnapshot(
            date=date(2026, 5, 7),
            captured_at=datetime(2026, 5, 7, 17, 30, 0),
        )
        out = _fallback_template_summary(snap)
        assert "## 一句话定调" in out
        assert "（指数数据缺失）" in out
        assert "（板块数据缺失）" in out


class TestCompactSnapshot:
    def test_truncates_lists_to_safe_size(self) -> None:
        """main_money_flow_top 50 项 → 仅保留 10."""
        snap = _sample_snap()
        snap.main_money_flow_top = [
            StockMoneyFlowItem(code=f"60000{i:02d}", name=f"测试{i}")
            for i in range(50)
        ]
        compact = _compact_snapshot(snap)
        assert len(compact["main_money_flow_top"]) == 10
