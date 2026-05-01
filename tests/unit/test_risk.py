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

    def test_loads_max_sector_pct(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            "risk:\n  max_sector_pct: 0.4\n",
            encoding="utf-8",
        )
        rules = load_risk_rules(cfg)
        assert rules.max_sector_pct == 0.4

    def test_clamps_sector_pct(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            "risk:\n  max_sector_pct: 5.0\n",
            encoding="utf-8",
        )
        rules = load_risk_rules(cfg)
        assert rules.max_sector_pct == 1.0

    def test_loads_sectors_from_watchlist(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            "portfolio:\n"
            "  watchlist:\n"
            "    - code: '600519'\n"
            "      name: '茅台'\n"
            "      sector: '食品饮料'\n"
            "    - code: '000001'\n"
            "      name: '平安'\n"
            "      sector: '银行'\n",
            encoding="utf-8",
        )
        rules = load_risk_rules(cfg)
        assert rules.sectors == {"600519": "食品饮料", "000001": "银行"}
        assert rules.sector_of("600519") == "食品饮料"
        assert rules.sector_of("999999") is None

    def test_risk_sectors_overrides_watchlist(self, tmp_path: Path) -> None:
        # risk.sectors 优先级高于 portfolio.watchlist[*].sector
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            "portfolio:\n"
            "  watchlist:\n"
            "    - code: '600519'\n"
            "      sector: 'A'\n"
            "risk:\n"
            "  sectors:\n"
            "    '600519': 'B'\n"
            "    '600036': '银行'\n",
            encoding="utf-8",
        )
        rules = load_risk_rules(cfg)
        assert rules.sector_of("600519") == "B"
        assert rules.sector_of("600036") == "银行"

    def test_invalid_sector_entries_skipped(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            "risk:\n"
            "  sectors:\n"
            "    '600519': '食品饮料'\n"
            "    '000001': ''\n"
            "    '300750': null\n",
            encoding="utf-8",
        )
        rules = load_risk_rules(cfg)
        # 空字符串 / null 被跳过
        assert rules.sectors == {"600519": "食品饮料"}


class TestSectorConcentration:
    """风控规则：单行业集中度上限."""

    def test_blocks_buy_when_sector_already_at_cap(self) -> None:
        # 银行 sector 已持仓 40%，cap = 40%
        rules = RiskRules(
            max_sector_pct=0.4,
            sectors={"600036": "银行", "000001": "银行"},
        )
        ctx = RiskContext(
            portfolio_value=100_000.0,
            positions={
                "600036": Position(
                    code="600036",
                    name="招商银行",
                    qty=100,
                    cost=400.0,
                    market_value=40_000.0,
                ),
            },
        )
        sig = {"type": "BUY", "code": "000001", "name": "平安银行", "price": 12.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is False
        assert decision.rule == "sector_concentration"
        assert "银行" in decision.reason

    def test_passes_when_sector_below_cap(self) -> None:
        rules = RiskRules(
            max_sector_pct=0.4,
            sectors={"600036": "银行", "000001": "银行"},
        )
        ctx = RiskContext(
            portfolio_value=100_000.0,
            positions={
                "600036": Position(
                    code="600036",
                    name="招商银行",
                    qty=100,
                    cost=200.0,
                    market_value=20_000.0,  # 仅占 20%
                ),
            },
        )
        sig = {"type": "BUY", "code": "000001", "name": "平安银行", "price": 12.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is True

    def test_disabled_when_pct_one(self) -> None:
        rules = RiskRules(
            max_sector_pct=1.0,  # 不限制
            sectors={"600036": "银行", "000001": "银行"},
        )
        ctx = RiskContext(
            portfolio_value=100_000.0,
            positions={
                "600036": Position(
                    code="600036",
                    name="招商银行",
                    qty=100,
                    cost=900.0,
                    market_value=90_000.0,
                ),
            },
        )
        sig = {"type": "BUY", "code": "000001", "price": 12.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is True

    def test_skipped_for_sell(self) -> None:
        rules = RiskRules(
            max_sector_pct=0.1,  # 故意设很低
            sectors={"600036": "银行", "000001": "银行"},
        )
        ctx = RiskContext(
            portfolio_value=100_000.0,
            positions={
                "600036": Position(
                    "600036", "X", 100, 800.0, 80_000.0
                ),
            },
        )
        sig = {"type": "SELL", "code": "000001", "price": 12.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is True

    def test_skipped_when_no_sector_mapping(self) -> None:
        # 信号代码没在 sectors 里 → 跳过该规则（不阻塞）
        rules = RiskRules(
            max_sector_pct=0.4,
            sectors={"600036": "银行"},  # 没有 999999
        )
        ctx = RiskContext(
            portfolio_value=100_000.0,
            positions={
                "600036": Position("600036", "X", 100, 500.0, 50_000.0),
            },
        )
        sig = {"type": "BUY", "code": "999999", "price": 12.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is True

    def test_only_sums_same_sector_positions(self) -> None:
        # 银行 + 食品饮料 各 30%，cap 40%；BUY 银行应被拦截 (30% > ?)
        # 等等，30% < 40%，应该放行
        rules = RiskRules(
            max_sector_pct=0.4,
            sectors={
                "600036": "银行",
                "000001": "银行",
                "600519": "食品饮料",
            },
        )
        ctx = RiskContext(
            portfolio_value=100_000.0,
            positions={
                "600036": Position("600036", "X", 100, 250.0, 25_000.0),
                "600519": Position("600519", "Y", 100, 500.0, 50_000.0),
            },
        )
        # 银行行业当前 25%，可以再买银行
        sig = {"type": "BUY", "code": "000001", "price": 12.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is True

        # 但 cap 改为 0.2 → 银行 25% > 20% 应拦截
        rules_strict = RiskRules(
            max_sector_pct=0.2,
            sectors=rules.sectors,
        )
        decision_strict = check_signal(sig, context=ctx, rules=rules_strict)
        assert decision_strict.passed is False
        assert decision_strict.rule == "sector_concentration"

    def test_position_limit_takes_priority(self) -> None:
        # 同时违反 position_limit 和 sector_concentration → 应优先报 position_limit
        rules = RiskRules(
            max_position_pct=0.3,
            max_sector_pct=0.3,
            sectors={"600036": "银行"},
        )
        ctx = RiskContext(
            portfolio_value=100_000.0,
            positions={
                "600036": Position(
                    "600036", "招商银行", 100, 400.0, 40_000.0
                ),
            },
        )
        sig = {"type": "BUY", "code": "600036", "price": 400.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is False
        assert decision.rule == "position_limit"


class TestMaxDailyTrades:
    """风控规则：单日最大成交笔数."""

    def test_blocks_buy_when_at_cap(self) -> None:
        rules = RiskRules(max_daily_trades=3)
        ctx = RiskContext(todays_trade_count=3)
        sig = {"type": "BUY", "code": "600519", "price": 1700.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is False
        assert decision.rule == "max_daily_trades"

    def test_blocks_when_over_cap(self) -> None:
        rules = RiskRules(max_daily_trades=3)
        ctx = RiskContext(todays_trade_count=10)
        sig = {"type": "BUY", "code": "600519", "price": 1700.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is False

    def test_passes_below_cap(self) -> None:
        rules = RiskRules(max_daily_trades=3)
        ctx = RiskContext(todays_trade_count=2)
        sig = {"type": "BUY", "code": "600519", "price": 1700.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is True

    def test_disabled_when_none(self) -> None:
        rules = RiskRules(max_daily_trades=None)
        ctx = RiskContext(todays_trade_count=999)
        sig = {"type": "BUY", "code": "600519", "price": 1700.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is True

    def test_skipped_for_sell(self) -> None:
        # SELL 信号（止损/平仓）必须能继续走，即便达到上限
        rules = RiskRules(max_daily_trades=3)
        ctx = RiskContext(todays_trade_count=10)
        sig = {"type": "SELL", "code": "600519", "price": 1700.0}
        decision = check_signal(sig, context=ctx, rules=rules)
        assert decision.passed is True

    def test_loaded_from_config(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("risk:\n  max_daily_trades: 5\n", encoding="utf-8")
        rules = load_risk_rules(cfg)
        assert rules.max_daily_trades == 5

    def test_invalid_value_in_config_falls_back_to_none(
        self, tmp_path: Path
    ) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            "risk:\n  max_daily_trades: not-a-number\n", encoding="utf-8"
        )
        rules = load_risk_rules(cfg)
        assert rules.max_daily_trades is None

    def test_zero_or_negative_value_is_disabled(
        self, tmp_path: Path
    ) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("risk:\n  max_daily_trades: 0\n", encoding="utf-8")
        rules = load_risk_rules(cfg)
        assert rules.max_daily_trades is None
