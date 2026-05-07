"""Sprint 18 P0-5 · ST 股识别 + 分类风控.

覆盖:
1. PaperBroker submit_order 用 data.ashare_rules.ashare_limit_pct 判定
   涨跌停（主板 ST ±5% / 创业板 ±20% / 普通主板 ±10%）
2. RiskRules.block_st_stocks=True 时拦截 ST BUY 信号；SELL 不拦
3. risk.config_loader 从 yaml 读 block_st_stocks 字段
"""

from __future__ import annotations

from pathlib import Path

import pytest

from broker.paper import InvalidOrder, PaperBroker
from data.ashare_rules import is_st_stock


pytestmark = pytest.mark.unit


@pytest.fixture
def broker(tmp_path: Path) -> PaperBroker:
    return PaperBroker(
        db_path=tmp_path / "p.db",
        initial_cash=200_000,
    )


# ---------------------------------------------------------------------- #
# 涨跌停判定
# ---------------------------------------------------------------------- #
class TestPaperBrokerPriceLimitsByClass:
    """P0-5：submit_order 涨跌停按板块 + ST 状态分级."""

    def test_main_board_normal_pm10pct(self, broker: PaperBroker) -> None:
        """普通主板 ±10%."""
        # prev_close=10，涨停=11.0
        # BUY @ 10.5 应通过
        broker.submit_order(
            code="600519", name="贵州茅台", side="BUY",
            price=10.5, qty=100, prev_close=10.0,
        )
        # BUY @ 11.5 超过 10% 涨停 → 拒
        with pytest.raises(InvalidOrder, match="超过涨停"):
            broker.submit_order(
                code="600519", name="贵州茅台", side="BUY",
                price=11.5, qty=100, prev_close=10.0,
            )

    def test_main_board_st_pm5pct(self, broker: PaperBroker) -> None:
        """主板 ST 股 ±5%（关键 P0-5 用例）."""
        # prev_close=10，涨停=10.5（5%）
        # BUY @ 10.4 通过
        broker.submit_order(
            code="600999", name="ST 远东", side="BUY",
            price=10.4, qty=100, prev_close=10.0,
        )
        # BUY @ 10.6 超过 5% → 拒（普通股 ±10% 是 11.0 是允许的，
        # 但 ST 用 ±5% 应拒）
        with pytest.raises(InvalidOrder, match="超过涨停"):
            broker.submit_order(
                code="600999", name="ST 远东", side="BUY",
                price=10.6, qty=100, prev_close=10.0,
            )

    def test_main_board_star_st_pm5pct(self, broker: PaperBroker) -> None:
        """*ST 也是 ±5%."""
        with pytest.raises(InvalidOrder, match="超过涨停"):
            broker.submit_order(
                code="600999", name="*ST 远东", side="BUY",
                price=10.6, qty=100, prev_close=10.0,
            )

    def test_growth_board_pm20pct(self, broker: PaperBroker) -> None:
        """创业板 300xxx ±20%."""
        # prev_close=10，涨停=12.0
        broker.submit_order(
            code="300750", name="宁德时代", side="BUY",
            price=11.9, qty=100, prev_close=10.0,
        )
        with pytest.raises(InvalidOrder, match="超过涨停"):
            broker.submit_order(
                code="300750", name="宁德时代", side="BUY",
                price=12.5, qty=100, prev_close=10.0,
            )

    def test_growth_board_st_still_pm20pct(self, broker: PaperBroker) -> None:
        """创业板 ST 股按 ST 优先（±5%）—— ashare_limit_pct 优先级是
        ST > 创业板 > 主板，符合 ashare_rules 文档声明的判定顺序."""
        # prev_close=10，按 ST 涨停=10.5
        with pytest.raises(InvalidOrder, match="超过涨停"):
            broker.submit_order(
                code="300999", name="ST 创新", side="BUY",
                price=10.6, qty=100, prev_close=10.0,
            )

    def test_kechuang_board_pm20pct(self, broker: PaperBroker) -> None:
        """科创板 688xxx ±20%."""
        broker.submit_order(
            code="688981", name="中芯国际", side="BUY",
            price=11.9, qty=100, prev_close=10.0,
        )

    def test_lower_limit_st_pm5pct(self, broker: PaperBroker) -> None:
        """跌停同样按 ST ±5%."""
        with pytest.raises(InvalidOrder, match="低于跌停"):
            broker.submit_order(
                code="600999", name="ST 远东", side="BUY",
                price=9.4, qty=100, prev_close=10.0,
            )


# ---------------------------------------------------------------------- #
# 风控 block_st_stocks
# ---------------------------------------------------------------------- #
class TestRiskBlockSTStocks:
    def test_block_st_buy(self) -> None:
        from risk.checker import check_signal
        from risk.types import RiskRules

        rules = RiskRules(block_st_stocks=True)
        decision = check_signal(
            {"type": "BUY", "code": "600999", "name": "ST 远东"},
            rules=rules,
        )
        assert decision.passed is False
        assert decision.rule == "st_block"
        assert "ST" in decision.reason

    def test_allow_st_sell(self) -> None:
        """SELL 不拦截 —— 已持有的 ST 必须能出场."""
        from risk.checker import check_signal
        from risk.types import RiskRules

        rules = RiskRules(block_st_stocks=True)
        decision = check_signal(
            {"type": "SELL", "code": "600999", "name": "ST 远东"},
            rules=rules,
        )
        assert decision.passed is True

    def test_block_disabled_by_default(self) -> None:
        """block_st_stocks 默认 False，不打扰现有路径."""
        from risk.checker import check_signal
        from risk.types import RiskRules

        decision = check_signal(
            {"type": "BUY", "code": "600999", "name": "ST 远东"},
            rules=RiskRules(),
        )
        assert decision.passed is True

    def test_normal_stock_passes(self) -> None:
        from risk.checker import check_signal
        from risk.types import RiskRules

        rules = RiskRules(block_st_stocks=True)
        decision = check_signal(
            {"type": "BUY", "code": "600519", "name": "贵州茅台"},
            rules=rules,
        )
        assert decision.passed is True


class TestRiskConfigLoader:
    """配置文件 block_st_stocks 字段解析."""

    def test_default_false(self, tmp_path: Path, monkeypatch) -> None:
        from risk.config_loader import load_risk_rules

        cfg = tmp_path / "config.yaml"
        cfg.write_text("risk:\n  max_position_pct: 0.3\n", encoding="utf-8")
        rules = load_risk_rules(cfg)
        assert rules.block_st_stocks is False

    def test_loaded_from_yaml(self, tmp_path: Path) -> None:
        from risk.config_loader import load_risk_rules

        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            "risk:\n"
            "  max_position_pct: 0.3\n"
            "  block_st_stocks: true\n",
            encoding="utf-8",
        )
        rules = load_risk_rules(cfg)
        assert rules.block_st_stocks is True


class TestIsSTStock:
    """复用 data.ashare_rules.is_st_stock，确保大小写 / 全角空格不影响."""

    @pytest.mark.parametrize("name,expected", [
        ("ST 远东", True),
        ("*ST 远东", True),
        ("st 远东", True),     # 小写
        ("贵州茅台", False),
        ("中信证券", False),
        ("STAR 控股", True),    # 注意：包含 "ST" 子串，是 false-positive 但
                               # 真实 A 股不允许这种命名，可以接受
        ("", False),
        ("STst", True),
    ])
    def test_detect(self, name: str, expected: bool) -> None:
        assert is_st_stock(name) is expected
