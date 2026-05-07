"""回归测试：intraday_signal_scan 必须给 risk.filter_signals 注入 context.

历史 bug：scripts.intraday_signal_scan 早期把 ``broker_lookup=None``、
filter_signals(..., context=None) — 导致 position_limit / daily_loss /
持仓相关风控规则全部跳过，盘中信号可全仓裸进。
此测试 lock 住「broker 已打开 + context 非 None 调到 filter_signals」的契约。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from scripts import intraday_signal_scan as scan_mod


pytestmark = pytest.mark.unit


def _fake_plan(strategy_ids: list[str]) -> MagicMock:
    """构造一个最小可用的 ScanPlan mock."""
    target = MagicMock(code="600506", name="统一股份", strategy_ids=strategy_ids)
    plan = MagicMock(
        targets=[target], total_pairs=1, mode="subscription"
    )
    plan.is_empty.return_value = False
    return plan


def test_run_passes_risk_context_into_filter_signals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run() 必须用真实账户构造 RiskContext 并传给 filter_signals."""
    monkeypatch.setattr(
        scan_mod, "_list_all_strategies",
        lambda: [{"id": "dsl_2", "name": "test", "dsl": {}}],
    )
    monkeypatch.setattr(
        scan_mod,
        "_scan_one_stock",
        lambda **kw: (
            [
                {
                    "type": "BUY",
                    "code": kw["code"],
                    "name": kw["name"],
                    "price": 17.79,
                    "strategy": "dsl_2",
                    "reason": "smoke",
                    "date": kw["target_time"].strftime("%Y-%m-%d"),
                }
            ],
            [],
            400,
            "ok",
            17.79,
        ),
    )

    fake_context = MagicMock(name="RiskContext")
    fake_broker = MagicMock()
    fake_broker.get_risk_context.return_value = fake_context
    fake_broker.get_positions.return_value = {}

    captured: dict[str, Any] = {}

    def _spy_filter(signals, context=None, rules=None):
        captured["context"] = context
        captured["signal_count"] = len(signals)
        return signals, []

    with (
        patch(
            "scripts._scan_targets.resolve_scan_targets",
            return_value=_fake_plan(["dsl_2"]),
        ),
        patch("broker.open_paper_broker", return_value=fake_broker),
        patch("risk.filter_signals", side_effect=_spy_filter),
        patch("risk.load_risk_rules", return_value=MagicMock()),
        patch("signals.store.get_default_store"),
        patch.object(
            scan_mod, "_filter_already_seen_today",
            side_effect=lambda s, *a, **kw: s,
        ),
    ):
        scan_mod.run(
            push=False,
            pull_data_first=False,
            target_time=datetime(2026, 5, 6, 14, 5),
        )

    assert "context" in captured, "filter_signals 没被调用？"
    assert captured["context"] is fake_context, (
        "filter_signals 收到的 context 不是 broker.get_risk_context() 的返回值；"
        "风控可能再次退化为 None"
    )
    fake_broker.get_risk_context.assert_called_once()


def test_run_falls_back_gracefully_when_broker_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """broker 打开失败时不应该把整个扫描挂掉，仅退化到无 context."""
    monkeypatch.setattr(
        scan_mod, "_list_all_strategies",
        lambda: [{"id": "dsl_2", "name": "test", "dsl": {}}],
    )
    monkeypatch.setattr(
        scan_mod,
        "_scan_one_stock",
        lambda **kw: ([], [], 400, "ok", None),
    )

    captured: dict[str, Any] = {}

    def _spy_filter(signals, context=None, rules=None):
        captured["context"] = context
        return signals, []

    with (
        patch(
            "scripts._scan_targets.resolve_scan_targets",
            return_value=_fake_plan(["dsl_2"]),
        ),
        patch("broker.open_paper_broker", side_effect=RuntimeError("db locked")),
        patch("risk.filter_signals", side_effect=_spy_filter),
        patch("risk.load_risk_rules", return_value=MagicMock()),
        patch("signals.store.get_default_store"),
        patch.object(
            scan_mod, "_filter_already_seen_today",
            side_effect=lambda s, *a, **kw: s,
        ),
    ):
        # 不应该抛
        scan_mod.run(
            push=False,
            pull_data_first=False,
            target_time=datetime(2026, 5, 6, 14, 5),
        )

    # broker 不可用时 context 退化为 None（fail-open，但日志会有 WARNING）
    assert captured.get("context") is None
