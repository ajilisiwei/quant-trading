"""risk 模块单元测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from risk import (
    BlacklistEntry,
    Position,
    RiskContext,
    RiskRules,
    check_signal,
    filter_signals,
    load_risk_rules,
)
from risk import config_loader


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# Type helpers
# ---------------------------------------------------------------------- #
class TestRiskRules:
    def test_default_rules_no_restriction(self) -> None:
        rules = RiskRules()
        assert rules.max_position_pct == 1.0
        assert rules.daily_loss_limit_pct is None
        assert rules.blacklist == ()
        assert rules.blacklist_codes == frozenset()

    def test_blacklist_codes_property(self) -> None:
        rules = RiskRules(
            blacklist=(
                BlacklistEntry("600001", "delisted"),
                BlacklistEntry("000002"),
            )
        )
        assert rules.blacklist_codes == frozenset({"600001", "000002"})

    def test_blacklist_reason_lookup(self) -> None:
        rules = RiskRules(
            blacklist=(
                BlacklistEntry("600001", "ST"),
                BlacklistEntry("000002", ""),
            )
        )
        assert rules.blacklist_reason("600001") == "ST"
        # 空原因兜底为"在黑名单"
        assert rules.blacklist_reason("000002") == "在黑名单"
        assert rules.blacklist_reason("999999") is None


class TestRiskContext:
    def test_position_of(self) -> None:
        pos = Position(code="600519", name="X", qty=100, cost=1000.0, market_value=110_000.0)
        ctx = RiskContext(
            portfolio_value=1_000_000.0,
            daily_pnl_pct=-1.5,
            positions={"600519": pos},
        )
        assert ctx.position_of("600519") is pos
        assert ctx.position_of("000001") is None


# ---------------------------------------------------------------------- #
# check_signal
# ---------------------------------------------------------------------- #
def _signal(side: str = "BUY", code: str = "600519", name: str = "贵州茅台") -> dict:
    return {"type": side, "code": code, "name": name, "price": 1700.0}


class TestCheckSignal:
    def test_passes_with_no_rules(self) -> None:
        decision = check_signal(_signal())
        assert decision.passed is True

    # ---- 黑名单 ----
    def test_blacklist_blocks_buy(self) -> None:
        rules = RiskRules(blacklist=(BlacklistEntry("600519", "ST"),))
        decision = check_signal(_signal("BUY"), rules=rules)
        assert decision.passed is False
        assert decision.rule == "blacklist"
        assert "ST" in decision.reason

    def test_blacklist_blocks_sell_too(self) -> None:
        # 黑名单对所有方向生效（避免买入同时也避免后续平仓时再触发）
        rules = RiskRules(blacklist=(BlacklistEntry("600519", "delisted"),))
        decision = check_signal(_signal("SELL"), rules=rules)
        assert decision.passed is False
        assert decision.rule == "blacklist"

    # ---- 日亏损熔断 ----
    def test_daily_loss_blocks_buy(self) -> None:
        rules = RiskRules(daily_loss_limit_pct=-3.0)
        ctx = RiskContext(daily_pnl_pct=-3.5)
        decision = check_signal(_signal("BUY"), context=ctx, rules=rules)
        assert decision.passed is False
        assert decision.rule == "daily_loss"

    def test_daily_loss_lets_sell_through(self) -> None:
        # 即使触发熔断，SELL 信号仍允许（让止损/平仓可以执行）
        rules = RiskRules(daily_loss_limit_pct=-3.0)
        ctx = RiskContext(daily_pnl_pct=-5.0)
        decision = check_signal(_signal("SELL"), context=ctx, rules=rules)
        assert decision.passed is True

    def test_daily_loss_above_threshold_passes(self) -> None:
        rules = RiskRules(daily_loss_limit_pct=-3.0)
        ctx = RiskContext(daily_pnl_pct=-1.0)
        assert check_signal(_signal("BUY"), context=ctx, rules=rules).passed is True

    def test_daily_loss_disabled_when_none(self) -> None:
        rules = RiskRules(daily_loss_limit_pct=None)
        ctx = RiskContext(daily_pnl_pct=-50.0)
        assert check_signal(_signal("BUY"), context=ctx, rules=rules).passed is True

    # ---- 单股仓位上限 ----
    def test_position_limit_blocks_when_over_cap(self) -> None:
        rules = RiskRules(max_position_pct=0.3)
        ctx = RiskContext(
            portfolio_value=1_000_000.0,
            positions={
                "600519": Position(
                    code="600519", name="X", qty=200, cost=1500.0, market_value=400_000.0
                )
            },
        )
        decision = check_signal(_signal("BUY", "600519"), context=ctx, rules=rules)
        assert decision.passed is False
        assert decision.rule == "position_limit"
        assert "400000" in decision.reason or "400_000" in decision.reason or "400,000" in decision.reason or "400000.00" in decision.reason

    def test_position_limit_passes_when_below_cap(self) -> None:
        rules = RiskRules(max_position_pct=0.3)
        ctx = RiskContext(
            portfolio_value=1_000_000.0,
            positions={
                "600519": Position(
                    code="600519", name="X", qty=100, cost=1500.0, market_value=200_000.0
                )
            },
        )
        assert check_signal(_signal("BUY", "600519"), context=ctx, rules=rules).passed is True

    def test_position_limit_disabled_when_pct_one(self) -> None:
        rules = RiskRules(max_position_pct=1.0)
        ctx = RiskContext(
            portfolio_value=100_000.0,
            positions={
                "600519": Position(
                    code="600519", name="X", qty=200, cost=2000.0, market_value=2_000_000.0
                )
            },
        )
        assert check_signal(_signal("BUY", "600519"), context=ctx, rules=rules).passed is True

    def test_position_limit_skipped_for_sell(self) -> None:
        # SELL 信号不触发仓位上限检查（卖出不会增加仓位）
        rules = RiskRules(max_position_pct=0.0)
        ctx = RiskContext(portfolio_value=1_000_000.0)
        assert check_signal(_signal("SELL"), context=ctx, rules=rules).passed is True

    def test_position_limit_skipped_when_no_portfolio_value(self) -> None:
        # 没有组合上下文时（净值=0），跳过仓位检查
        rules = RiskRules(max_position_pct=0.1)
        decision = check_signal(_signal("BUY"), context=RiskContext(), rules=rules)
        assert decision.passed is True

    # ---- 短路顺序 ----
    def test_blacklist_takes_priority_over_position_limit(self) -> None:
        rules = RiskRules(
            max_position_pct=0.3,
            blacklist=(BlacklistEntry("600519", "ST"),),
        )
        ctx = RiskContext(portfolio_value=1_000_000.0)
        decision = check_signal(_signal("BUY", "600519"), context=ctx, rules=rules)
        assert decision.rule == "blacklist"


# ---------------------------------------------------------------------- #
# filter_signals
# ---------------------------------------------------------------------- #
class TestFilterSignals:
    def test_empty_input(self) -> None:
        passed, blocked = filter_signals([])
        assert passed == []
        assert blocked == []

    def test_partitions_by_rule(self) -> None:
        rules = RiskRules(
            blacklist=(BlacklistEntry("000001", "ST"),),
            daily_loss_limit_pct=-3.0,
        )
        ctx = RiskContext(daily_pnl_pct=-5.0)
        signals = [
            _signal("BUY", "000001", "A"),  # blacklist
            _signal("BUY", "600519", "B"),  # daily_loss
            _signal("SELL", "600519", "B"),  # SELL 总是放行
        ]
        passed, blocked = filter_signals(signals, context=ctx, rules=rules)
        assert len(passed) == 1
        assert passed[0]["type"] == "SELL"

        assert len(blocked) == 2
        rules_hit = {b["risk_rule"] for b in blocked}
        assert rules_hit == {"blacklist", "daily_loss"}
        # 拦截信号附带 risk_reason / risk_rule 字段
        for b in blocked:
            assert "risk_reason" in b
            assert "risk_rule" in b


# ---------------------------------------------------------------------- #
# load_risk_rules
# ---------------------------------------------------------------------- #
class TestLoadRiskRules:
    def test_missing_file_returns_default(self, tmp_path: Path) -> None:
        rules = load_risk_rules(tmp_path / "missing.yaml")
        assert rules == RiskRules()

    def test_loads_full_config(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            "risk:\n"
            "  max_position_pct: 0.25\n"
            "  daily_loss_limit_pct: -2.5\n"
            "  blacklist:\n"
            '    - code: "688999"\n'
            '      reason: "ST 风险"\n'
            '    - code: "300999"\n',
            encoding="utf-8",
        )
        rules = load_risk_rules(cfg)
        assert rules.max_position_pct == 0.25
        assert rules.daily_loss_limit_pct == -2.5
        assert rules.blacklist_codes == frozenset({"688999", "300999"})
        assert rules.blacklist_reason("688999") == "ST 风险"
        # 空 reason 兜底
        assert rules.blacklist_reason("300999") == "在黑名单"

    def test_clamps_pct_to_one(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("risk:\n  max_position_pct: 5.0\n", encoding="utf-8")
        rules = load_risk_rules(cfg)
        assert rules.max_position_pct == 1.0

    def test_clamps_negative_pct_to_default(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("risk:\n  max_position_pct: -0.5\n", encoding="utf-8")
        rules = load_risk_rules(cfg)
        assert rules.max_position_pct == 1.0

    def test_string_blacklist_entries(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            "risk:\n"
            "  blacklist:\n"
            '    - "600001"\n'
            '    - "000002"\n',
            encoding="utf-8",
        )
        rules = load_risk_rules(cfg)
        assert rules.blacklist_codes == frozenset({"600001", "000002"})

    def test_no_risk_section(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("other:\n  foo: 1\n", encoding="utf-8")
        rules = load_risk_rules(cfg)
        assert rules == RiskRules()

    def test_invalid_yaml_returns_default(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("::not yaml::\n", encoding="utf-8")
        rules = load_risk_rules(cfg)
        assert rules == RiskRules()

    def test_non_dict_root(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("- 1\n- 2\n", encoding="utf-8")
        rules = load_risk_rules(cfg)
        assert rules == RiskRules()

    def test_uses_default_path_when_none(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("risk:\n  max_position_pct: 0.4\n", encoding="utf-8")
        monkeypatch.setattr(config_loader, "DEFAULT_CONFIG_PATH", cfg)
        rules = load_risk_rules()
        assert rules.max_position_pct == 0.4
