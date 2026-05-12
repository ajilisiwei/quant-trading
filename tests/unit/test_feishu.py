"""signals.feishu 单元测试 (mock requests + Webhook 解析)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from signals import feishu

pytestmark = pytest.mark.unit


WEBHOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/test-token"


# ---------------------------------------------------------------------- #
# Webhook 解析
# ---------------------------------------------------------------------- #
class TestGetWebhookUrl:
    def test_env_var_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(feishu.ENV_FEISHU_WEBHOOK, WEBHOOK)
        assert feishu.get_webhook_url() == WEBHOOK

    def test_falls_back_to_yaml(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            f"feishu:\n  webhook_url: {WEBHOOK}\n",
            encoding="utf-8",
        )
        monkeypatch.delenv(feishu.ENV_FEISHU_WEBHOOK, raising=False)
        monkeypatch.setattr(feishu, "DEFAULT_CONFIG_PATH", cfg)
        assert feishu.get_webhook_url() == WEBHOOK

    def test_resolves_env_placeholder_in_yaml(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            'feishu:\n  webhook_url: "${MY_HOOK}"\n',
            encoding="utf-8",
        )
        monkeypatch.delenv(feishu.ENV_FEISHU_WEBHOOK, raising=False)
        monkeypatch.setenv("MY_HOOK", WEBHOOK)
        monkeypatch.setattr(feishu, "DEFAULT_CONFIG_PATH", cfg)
        assert feishu.get_webhook_url() == WEBHOOK

    def test_missing_returns_empty(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(feishu.ENV_FEISHU_WEBHOOK, raising=False)
        monkeypatch.setattr(feishu, "DEFAULT_CONFIG_PATH", tmp_path / "missing.yaml")
        assert feishu.get_webhook_url() == ""

    def test_empty_string_in_yaml_is_treated_as_missing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text('feishu:\n  webhook_url: ""\n', encoding="utf-8")
        monkeypatch.delenv(feishu.ENV_FEISHU_WEBHOOK, raising=False)
        monkeypatch.setattr(feishu, "DEFAULT_CONFIG_PATH", cfg)
        assert feishu.get_webhook_url() == ""


# ---------------------------------------------------------------------- #
# _post_card：HTTP 行为
# ---------------------------------------------------------------------- #
def _ok_response() -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = 200
    resp.json.return_value = {"code": 0, "msg": "success"}
    resp.text = '{"code":0}'
    return resp


def _err_response(code: int = 19021, status: int = 200) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status
    resp.json.return_value = {"code": code, "msg": "bad"}
    resp.text = f'{{"code":{code}}}'
    return resp


class TestPostCard:
    def test_no_webhook_returns_false(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(feishu.ENV_FEISHU_WEBHOOK, raising=False)
        monkeypatch.setattr(
            feishu, "DEFAULT_CONFIG_PATH", Path("/nonexistent.yaml")
        )
        assert feishu._post_card({"any": "payload"}) is False

    def test_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(feishu.ENV_FEISHU_WEBHOOK, WEBHOOK)
        with patch.object(
            feishu.requests, "post", return_value=_ok_response()
        ) as mocked:
            ok = feishu._post_card({"k": "v"})
        assert ok is True
        mocked.assert_called_once()
        args, kwargs = mocked.call_args
        assert args[0] == WEBHOOK
        assert kwargs["json"] == {"k": "v"}
        assert kwargs["timeout"] == feishu.HTTP_TIMEOUT

    def test_request_exception_returns_false(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(feishu.ENV_FEISHU_WEBHOOK, WEBHOOK)
        with patch.object(
            feishu.requests,
            "post",
            side_effect=requests.ConnectionError("dns fail"),
        ):
            assert feishu._post_card({"x": 1}) is False

    def test_non_200_returns_false(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(feishu.ENV_FEISHU_WEBHOOK, WEBHOOK)
        with patch.object(
            feishu.requests, "post", return_value=_err_response(status=500)
        ):
            assert feishu._post_card({"x": 1}) is False

    def test_business_error_returns_false(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(feishu.ENV_FEISHU_WEBHOOK, WEBHOOK)
        with patch.object(
            feishu.requests, "post", return_value=_err_response(code=19021)
        ):
            assert feishu._post_card({"x": 1}) is False

    def test_non_json_response_returns_false(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(feishu.ENV_FEISHU_WEBHOOK, WEBHOOK)
        resp = MagicMock(spec=requests.Response)
        resp.status_code = 200
        resp.json.side_effect = ValueError("not json")
        resp.text = "<html>error</html>"
        with patch.object(feishu.requests, "post", return_value=resp):
            assert feishu._post_card({"x": 1}) is False


# ---------------------------------------------------------------------- #
# 高层 API：卡片结构
# ---------------------------------------------------------------------- #
def _capture_payload(monkeypatch: pytest.MonkeyPatch) -> dict:
    """让 _post_card 在不发起请求的前提下捕获 payload."""
    monkeypatch.setenv(feishu.ENV_FEISHU_WEBHOOK, WEBHOOK)
    captured: dict = {}

    def fake_post(url, json, timeout):  # noqa: ARG001 — 接口签名兼容 requests.post
        captured["url"] = url
        captured["payload"] = json
        return _ok_response()

    monkeypatch.setattr(feishu.requests, "post", fake_post)
    return captured


class TestSendFeishuSignal:
    @pytest.mark.parametrize(
        "sig, color",
        [("BUY", "green"), ("SELL", "red"), ("HOLD", "grey"), ("buy", "green")],
    )
    def test_signal_color_matches_type(
        self, sig: str, color: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        ok = feishu.send_feishu_signal(
            signal_type=sig,
            stock_code="600519",
            stock_name="贵州茅台",
            price=1700.0,
            reason="测试",
            strategy="SmaCross",
        )
        assert ok is True
        card = captured["payload"]["card"]
        assert card["header"]["template"] == color
        assert "贵州茅台" in card["header"]["title"]["content"]
        body = card["elements"][0]["text"]["content"]
        assert "600519" in body
        assert "1700.00" in body

    def test_unknown_signal_falls_back_to_grey(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        feishu.send_feishu_signal("UNKNOWN", "000001", "平安银行", 11.4, "x")
        assert captured["payload"]["card"]["header"]["template"] == "grey"

    def test_buy_with_atr_stops_renders_stop_take_rr(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        feishu.send_feishu_signal(
            signal_type="BUY",
            stock_code="600519",
            stock_name="贵州茅台",
            price=100.0,
            reason="金叉",
            strategy="SmaCross",
            stop_loss=96.0,
            take_profit=106.0,
        )
        body = captured["payload"]["card"]["elements"][0]["text"]["content"]
        assert "止损/止盈" in body
        assert "96.00" in body
        assert "106.00" in body
        # R:R = (106-100)/(100-96) = 1.5
        assert "R:R 1.50" in body

    def test_signal_without_stops_omits_stop_line(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        feishu.send_feishu_signal(
            signal_type="SELL",
            stock_code="000001",
            stock_name="平安银行",
            price=11.5,
            reason="死叉",
            strategy="SmaCross",
        )
        body = captured["payload"]["card"]["elements"][0]["text"]["content"]
        assert "止损/止盈" not in body


class TestSendDailySummary:
    def test_summary_with_positive_pnl_uses_green(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        feishu.send_daily_summary(
            "2026-05-01",
            stats={
                "net_value": 102_000.0,
                "daily_pnl": 1500.0,
                "daily_pnl_pct": 1.5,
                "positions": 2,
                "positions_detail": [
                    {"code": "600519", "name": "贵州茅台", "qty": 100, "cost": 1650.0}
                ],
            },
            signals_today=[
                {"type": "BUY", "code": "600519", "name": "贵州茅台", "price": 1700.0}
            ],
        )
        card = captured["payload"]["card"]
        assert card["header"]["template"] == "green"
        body = card["elements"][0]["text"]["content"]
        assert "102000.00" in body
        assert "贵州茅台(600519)" in body

    def test_summary_with_negative_pnl_uses_red(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        feishu.send_daily_summary(
            "2026-05-01",
            stats={
                "daily_pnl": -300.0,
                "daily_pnl_pct": -0.3,
                "positions": 0,
            },
        )
        assert captured["payload"]["card"]["header"]["template"] == "red"

    def test_summary_no_pnl_uses_blue(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        feishu.send_daily_summary("2026-05-01", stats={"positions": 0})
        assert captured["payload"]["card"]["header"]["template"] == "blue"

    def test_summary_renders_strategy_and_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """信号副行应展示 策略 + 触发原因 + 涨跌（增强版模板）."""
        captured = _capture_payload(monkeypatch)
        feishu.send_daily_summary(
            "2026-05-08 11:00 · 盘中扫描 (5min)",
            stats={"positions": 0},
            signals_today=[
                {
                    "type": "BUY",
                    "code": "601866",
                    "name": "中远海发",
                    "price": 2.72,
                    "strategy": "dsl_53",
                    "strategy_name": "smoke_above_269",
                    "reason": "加仓 buy_above_269 触发（size 100%）",
                    "change_pct": 3.45,
                    "stop_loss": 2.60,
                    "take_profit": 3.10,
                },
            ],
        )
        body = captured["payload"]["card"]["elements"][0]["text"]["content"]
        # 主行：类型 + 名称 + 价 + 涨跌
        assert "BUY" in body and "中远海发(601866)" in body and "@ 2.72" in body
        assert "+3.45%" in body
        # 副行：策略 + reason
        assert "smoke_above_269" in body
        assert "dsl_53" in body  # id 也保留以便调试
        assert "加仓 buy_above_269 触发" in body
        # 风控提示
        assert "止损 2.60" in body and "止盈 3.10" in body


class TestSendMultiAccountSummary:
    """多账户汇总模板（Sprint 18 替代 daily_report 的 watchlist 误导推送）."""

    def test_renders_all_accounts_with_positions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        accounts = [
            {
                "id": 5, "name": "[AI] 600506 统一股份", "strategy_id": "dsl_2",
                "net_value": 100_500.0, "cash": 98_900.0,
                "daily_pnl": 123.45, "daily_pnl_pct": 0.12,
                "cumulative_pnl_pct": 0.50,
                "positions": [
                    {"code": "600506", "name": "统一股份", "qty": 100,
                     "cost": 18.05, "last_price": 18.25, "pnl_pct": 1.11},
                ],
            },
            {
                "id": 6, "name": "[AI] 002245 蔚蓝锂芯", "strategy_id": "dsl_47",
                "net_value": 100_000.0, "cash": 100_000.0,
                "daily_pnl": 0.0, "daily_pnl_pct": 0.0,
                "cumulative_pnl_pct": 0.0,
                "positions": [],
            },
        ]
        feishu.send_multi_account_summary("2026-05-09", accounts)
        card = captured["payload"]["card"]
        body = card["elements"][0]["text"]["content"]

        # 合计行
        assert "合计净值" in body
        assert "活跃账户" in body and "2 个" in body
        # 账户分段
        assert "#5" in body and "[AI] 600506 统一股份" in body
        assert "dsl_2" in body
        assert "#6" in body and "[AI] 002245" in body
        # 持仓行
        assert "统一股份(600506)" in body
        assert "100 股" in body
        # 空仓账户兜底
        assert "暂无持仓" in body
        # 卡片色：合计正盈 → 红（A 股语义）
        assert card["header"]["template"] == "red"

    def test_empty_falls_back_to_daily_summary(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        feishu.send_multi_account_summary("2026-05-09", [])
        # 兜底走 send_daily_summary（空状态）—— 仍应发出一份卡
        assert captured.get("payload") is not None

    def test_body_has_no_total_init_dead_code(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Bug 2 回归：模板从未渲染 ``total_init``，源码里不应保留死代码

        变量。这里既校验渲染后的卡片 body 不含字符串 ``total_init``，也校验
        ``signals.feishu`` 源码里不再出现 ``total_init`` 标识符（防回归）。
        """
        import inspect

        captured = _capture_payload(monkeypatch)
        accounts = [
            {
                "id": 5, "name": "[AI] 600506 统一股份", "strategy_id": "dsl_2",
                "net_value": 100_500.0, "cash": 98_900.0,
                "daily_pnl": 123.45, "daily_pnl_pct": 0.12,
                "cumulative_pnl_pct": 0.50,
                "positions": [],
            },
        ]
        feishu.send_multi_account_summary("2026-05-09", accounts)
        body = captured["payload"]["card"]["elements"][0]["text"]["content"]
        assert "total_init" not in body

        # 源码层面也校验：``total_init`` 标识符不应出现在 send_multi_account_summary
        src = inspect.getsource(feishu.send_multi_account_summary)
        # 注释 / NOTE 里可以提到 ``total_init`` 这个词，但不应作为变量赋值
        assert "total_init =" not in src, (
            "send_multi_account_summary 不应再赋值 total_init（Bug 2 死代码）"
        )


class TestSendBacktestReport:
    def test_positive_return(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured = _capture_payload(monkeypatch)
        ok = feishu.send_backtest_report(
            report_data={
                "total_return_pct": 12.34,
                "annual_return_pct": 8.0,
                "max_drawdown_pct": 5.0,
                "sharpe_ratio": 1.4,
                "win_rate": 55.0,
                "total_trades": 10,
            },
            trades=[
                {"date": "2025-03-01", "side": "BUY", "price": 100.0, "size": 100},
                {"date": "2025-04-01", "side": "SELL", "price": 112.0, "size": 100},
            ],
            strategy_name="SmaCross",
            stock_code="600519",
        )
        assert ok is True
        card = captured["payload"]["card"]
        assert card["header"]["template"] == "green"
        body = card["elements"][0]["text"]["content"]
        assert "SmaCross" in body
        assert "12.34" in body

    def test_negative_return_uses_red(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        feishu.send_backtest_report(
            report_data={"total_return_pct": -5.5, "total_trades": 3},
            trades=[],
            strategy_name="MeanReversion",
            stock_code="000001",
        )
        assert captured["payload"]["card"]["header"]["template"] == "red"

    def test_truncates_trade_list(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _capture_payload(monkeypatch)
        many_trades = [
            {"date": f"2025-{i:02d}-01", "side": "BUY", "price": 10.0, "size": 100}
            for i in range(1, 13)  # 12 条
        ]
        feishu.send_backtest_report(
            report_data={"total_return_pct": 0.0},
            trades=many_trades,
            strategy_name="X",
            stock_code="000001",
        )
        body = captured["payload"]["card"]["elements"][0]["text"]["content"]
        assert "共 12 条" in body
