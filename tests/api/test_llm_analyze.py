"""tests/api/test_llm_analyze.py · /api/llm/chat/analyze 端点 + schema."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from llm.provider.base import ChatResponse, Message
from llm.qa.analyze import StockAnalysis, analyze_stock

pytestmark = pytest.mark.integration


def _good_payload() -> dict:
    """LLM 返回的合规 JSON（mock）."""
    return {
        "code": "600506",
        "name": "统一股份",
        "as_of": "2026-05-07",
        "last_close": 18.25,
        "key_insight": "短期均线多头排列，量能配合，处于趋势加速阶段，关注 19 元上方阻力。",
        "sentiment_score": 73,
        "sentiment_label": "贪婪",
        "operation": "持有",
        "trend": "震荡偏多",
        "sniper_points": {
            "ideal_buy": 17.50, "ideal_buy_note": "MA10 支撑",
            "secondary_buy": 18.00, "secondary_buy_note": "突破回踩",
            "stop_loss": 16.80, "stop_loss_note": "跌破 MA20 趋势走坏",
            "take_profit": 19.50, "take_profit_note": "前高阻力位",
        },
        "risk_alerts": ["乖离率 5.5% 偏高，注意短期回踩"],
        "positive_catalysts": ["MACD 红柱扩张", "RSI 72 强势区间"],
        "technical_summary": "MA5/MA10/MA20 多头排列，MACD 金叉后红柱持续扩张，量比 1.76。",
        "chips_health": "未提供筹码数据",
    }


class _StubProvider:
    name = "stub"

    def __init__(self, payload: dict | str | None = None, *, fail_first: bool = False):
        self._payload = payload if payload is not None else _good_payload()
        self.fail_first = fail_first
        self.calls = 0

    def chat(self, messages, *, tools=None, temperature=0.0, max_tokens=2000, json_schema=None):
        self.calls += 1
        if self.fail_first and self.calls == 1:
            content = "this is not json"
        else:
            content = (
                self._payload if isinstance(self._payload, str)
                else json.dumps(self._payload, ensure_ascii=False)
            )
        return ChatResponse(
            content=content, tool_calls=[], tokens_in=120, tokens_out=380,
            cost_yuan=0.0042, finish_reason="stop", model="stub",
        )

    def chat_stream(self, *_a, **_kw):
        raise NotImplementedError


def _patch_prefetch(monkeypatch):
    """避开真实 akshare 调用，让 _prefetch 返回固定数据."""
    import llm.qa.analyze as mod

    def fake_score(_args):
        return {
            "code": "600506", "name": "统一股份",
            "last_date": "2026-05-07", "last_close": 18.25,
            "score": 73.5, "signal": "BUY",
            "sub_scores": {"trend": 80, "momentum": 70},
            "reasons": ["均线多头排列"], "risks": [],
        }

    def fake_kline(_args):
        return {"code": "600506", "items": [
            {"date": "2026-05-06", "open": 18.0, "high": 18.4, "low": 17.9, "close": 18.2, "volume": 1e6},
            {"date": "2026-05-07", "open": 18.2, "high": 18.5, "low": 18.0, "close": 18.25, "volume": 1.1e6},
        ]}

    def fake_news(_args):
        return {"code": "600506", "name": "统一股份", "items": []}

    monkeypatch.setattr(mod, "score_stock", fake_score)
    monkeypatch.setattr(mod, "get_kline", fake_kline)
    monkeypatch.setattr(mod, "get_stock_news", fake_news)


# ---------------------------------------------------------------------- #
# analyze_stock 直接调用
# ---------------------------------------------------------------------- #
class TestAnalyzeStock:
    def test_happy_path(self, monkeypatch):
        _patch_prefetch(monkeypatch)
        prov = _StubProvider()
        result = analyze_stock("600506", provider=prov)
        assert isinstance(result, StockAnalysis)
        assert result.code == "600506"
        assert 0 <= result.sentiment_score <= 100
        assert result.sentiment_label == "贪婪"
        assert result.sniper_points.ideal_buy == 17.50
        assert result.sniper_points.take_profit_note
        assert prov.calls == 1
        assert result.tokens_in == 120 and result.tokens_out == 380
        assert result.provider == "stub"

    def test_invalid_code(self, monkeypatch):
        _patch_prefetch(monkeypatch)
        prov = _StubProvider()
        with pytest.raises(ValueError):
            analyze_stock("ABC123", provider=prov)
        with pytest.raises(ValueError):
            analyze_stock("60050", provider=prov)

    def test_retries_on_invalid_json_then_succeeds(self, monkeypatch):
        _patch_prefetch(monkeypatch)
        prov = _StubProvider(fail_first=True)
        result = analyze_stock("600506", provider=prov, max_retries=1)
        assert result.code == "600506"
        assert prov.calls == 2

    def test_raises_when_prefetch_returns_zero_close(self, monkeypatch):
        """Bug 4 回归：score_stock 返回 last_close=0 / 缺失 → ValueError，
        不应把 0.00 元喂给 LLM 生成无意义狙击点位。"""
        import llm.qa.analyze as mod

        def fake_score_zero(_args):
            return {
                "code": "600506", "name": "统一股份",
                "last_date": "2026-05-07", "last_close": 0,
                "score": 0.0, "signal": "WAIT",
                "sub_scores": {}, "reasons": [], "risks": [],
            }

        monkeypatch.setattr(mod, "score_stock", fake_score_zero)
        monkeypatch.setattr(mod, "get_kline", lambda _a: {"code": "600506", "items": []})
        monkeypatch.setattr(
            mod, "get_stock_news",
            lambda _a: {"code": "600506", "name": "统一股份", "items": []},
        )

        prov = _StubProvider()
        with pytest.raises(ValueError, match="last_close"):
            analyze_stock("600506", provider=prov)
        assert prov.calls == 0  # 不应触发 LLM 调用

    def test_raises_when_prefetch_missing_as_of(self, monkeypatch):
        """Bug 4 回归：last_date 缺失同样应抛 ValueError。"""
        import llm.qa.analyze as mod

        def fake_score_no_date(_args):
            return {
                "code": "600506", "name": "统一股份",
                "last_date": "", "last_close": 18.25,
                "score": 50.0, "signal": "HOLD",
                "sub_scores": {}, "reasons": [], "risks": [],
            }

        monkeypatch.setattr(mod, "score_stock", fake_score_no_date)
        monkeypatch.setattr(mod, "get_kline", lambda _a: {"code": "600506", "items": []})
        monkeypatch.setattr(
            mod, "get_stock_news",
            lambda _a: {"code": "600506", "name": "统一股份", "items": []},
        )
        prov = _StubProvider()
        with pytest.raises(ValueError, match="last_date"):
            analyze_stock("600506", provider=prov)

    def test_backend_fills_missing_metadata(self, monkeypatch):
        """LLM 漏写 code / name / as_of / last_close 时后端兜底填充."""
        _patch_prefetch(monkeypatch)
        slim = _good_payload()
        for k in ("code", "name", "as_of", "last_close"):
            slim.pop(k)
        prov = _StubProvider(payload=slim)
        result = analyze_stock("600506", provider=prov)
        assert result.code == "600506"
        assert result.name == "统一股份"
        assert result.as_of == "2026-05-07"
        assert result.last_close == 18.25


# ---------------------------------------------------------------------- #
# /api/llm/chat/analyze endpoint
# ---------------------------------------------------------------------- #
class TestAnalyzeEndpoint:
    def test_endpoint_returns_envelope(self, client: TestClient, auth_headers: dict, monkeypatch):
        _patch_prefetch(monkeypatch)
        prov = _StubProvider()
        # 让 get_provider() 返回 stub
        import llm.qa.analyze as mod
        monkeypatch.setattr(mod, "get_provider", lambda: prov)

        resp = client.post(
            "/api/llm/chat/analyze?code=600506", headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["ok"] is True
        d = body["data"]
        assert d["code"] == "600506"
        assert d["sentiment_score"] == 73
        assert d["operation"] == "持有"
        assert d["sniper_points"]["ideal_buy"] == 17.50

    def test_endpoint_400_on_bad_code(self, client: TestClient, auth_headers: dict):
        # Query 校验拒绝（min_length=6）
        resp = client.post("/api/llm/chat/analyze?code=ABC", headers=auth_headers)
        assert resp.status_code in (400, 422)

    def test_endpoint_422_on_non_digit_code(
        self, client: TestClient, auth_headers: dict
    ):
        """6 位但非纯数字 → pattern 校验 422，不进 analyze_stock 业务层."""
        resp = client.post(
            "/api/llm/chat/analyze?code=ABCDEF", headers=auth_headers
        )
        assert resp.status_code in (400, 422)
