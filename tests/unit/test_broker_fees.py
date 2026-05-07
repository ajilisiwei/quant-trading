"""Sprint 18 P0-4 · A 股真实费率 + 滑点模型 单元测试.

覆盖：
1. FeeModel.compute() — BUY 仅佣金 + 过户费；SELL 加印花税；最低 5 元收费
2. SlippageModel.fill_price() — BUY 单边正向；SELL 单边负向；ST/蓝筹分档
3. PaperBroker 集成 — fee_model_version 标记；trade 行包含新列
4. 默认行为不变（不传 fee_model 仍是 v1，零回归保证）
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from broker.fees import (
    FEE_MODEL_V1,
    FEE_MODEL_V2,
    FeeBreakdown,
    FeeModel,
    SlippageModel,
    default_fee_model,
    default_slippage_model,
    v1_fee_model,
    v2_fee_model,
)
from broker.paper import PaperBroker


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# FeeModel
# ---------------------------------------------------------------------- #
class TestFeeModel:
    def test_v2_buy_only_commission_and_transfer(self) -> None:
        m = v2_fee_model()
        # BUY 100 股 × 100 元 = 10000 元
        bd = m.compute("BUY", gross=10_000)
        # 佣金 = max(10000 * 0.025% = 2.5, 最低 5 元) = 5
        assert bd.commission == pytest.approx(5.0)
        # 印花税 BUY 不收
        assert bd.stamp_tax == pytest.approx(0.0)
        # 过户费 = 10000 * 0.001% = 0.1
        assert bd.transfer_fee == pytest.approx(0.1, abs=1e-6)
        assert bd.total == pytest.approx(5.1, abs=1e-6)

    def test_v2_sell_charges_stamp_tax(self) -> None:
        m = v2_fee_model()
        bd = m.compute("SELL", gross=10_000)
        # 印花税 = 10000 * 0.05% = 5
        assert bd.stamp_tax == pytest.approx(5.0)
        # 总费用 = 5 (commission min) + 5 (stamp) + 0.1 (transfer)
        assert bd.total == pytest.approx(10.1, abs=1e-6)

    def test_v2_min_commission_5_yuan(self) -> None:
        """小额成交也至少扣 5 元佣金."""
        m = v2_fee_model()
        bd = m.compute("BUY", gross=100)  # 0.025% = 0.025 → 触发最低 5
        assert bd.commission == pytest.approx(5.0)

    def test_v2_large_trade_uses_rate_not_minimum(self) -> None:
        """大额成交 0.025% > 5 元，按比例收."""
        m = v2_fee_model()
        bd = m.compute("BUY", gross=100_000)  # 0.025% = 25 > 5
        assert bd.commission == pytest.approx(25.0)

    def test_v1_no_min_no_stamp_no_transfer(self) -> None:
        """v1 兼容口径：仅佣金，无最低 / 无印花 / 无过户."""
        m = v1_fee_model()
        bd_buy = m.compute("BUY", gross=10_000)
        bd_sell = m.compute("SELL", gross=10_000)
        # 仅佣金 = 10000 * 0.025% = 2.5
        assert bd_buy.commission == pytest.approx(2.5)
        assert bd_buy.stamp_tax == 0.0
        assert bd_buy.transfer_fee == 0.0
        assert bd_buy.total == pytest.approx(2.5)
        assert bd_sell.stamp_tax == 0.0
        assert bd_sell.total == pytest.approx(2.5)

    def test_invalid_rates_rejected(self) -> None:
        with pytest.raises(ValueError):
            FeeModel(commission_rate=-0.1)
        with pytest.raises(ValueError):
            FeeModel(commission_rate=0.5)  # 50% 超界
        with pytest.raises(ValueError):
            FeeModel(stamp_tax_rate=0.1)
        with pytest.raises(ValueError):
            FeeModel(min_commission=-1)

    def test_default_fee_model_is_v2(self) -> None:
        assert default_fee_model().version == FEE_MODEL_V2

    def test_breakdown_as_dict(self) -> None:
        bd = FeeBreakdown(commission=5, stamp_tax=2, transfer_fee=0.1, total=7.1)
        d = bd.as_dict()
        assert d == {
            "commission": 5.0,
            "stamp_tax": 2.0,
            "transfer_fee": 0.1,
            "total": 7.1,
        }


# ---------------------------------------------------------------------- #
# SlippageModel
# ---------------------------------------------------------------------- #
class TestSlippageModel:
    def test_buy_drifts_up(self) -> None:
        m = SlippageModel(default_pct=0.01)
        rng = random.Random(42)
        filled = m.fill_price("600519", "BUY", 100.0, rng=rng)
        assert filled >= 100.0
        assert filled <= 101.0  # 最多 1% drift

    def test_sell_drifts_down(self) -> None:
        m = SlippageModel(default_pct=0.01)
        rng = random.Random(42)
        filled = m.fill_price("600519", "SELL", 100.0, rng=rng)
        assert filled <= 100.0
        assert filled >= 99.0

    def test_blue_chip_lower_slippage(self) -> None:
        m = SlippageModel(
            default_pct=0.01,
            blue_chip_pct=0.001,
            blue_chip_codes=frozenset({"600519"}),
        )
        # 用 1000 次蒙特卡洛比较平均 drift
        rng = random.Random(0)
        drifts_blue = []
        drifts_normal = []
        for _ in range(1000):
            f1, _ = m.fill_price_with_pct("600519", "BUY", 100.0, rng=rng)
            f2, _ = m.fill_price_with_pct("000999", "BUY", 100.0, rng=rng)
            drifts_blue.append((f1 - 100.0) / 100.0)
            drifts_normal.append((f2 - 100.0) / 100.0)
        # 蓝筹平均 drift ≈ 0.05% < 普通平均 ≈ 0.5%
        assert sum(drifts_blue) / 1000 < sum(drifts_normal) / 1000

    def test_st_higher_slippage(self) -> None:
        m = SlippageModel(default_pct=0.005, st_pct=0.02)
        rng = random.Random(0)
        # 名字带 ST 标识 → 走 st_pct
        drifts_st = [
            m.fill_price_with_pct("600999", "BUY", 100.0, name="ST 远东", rng=rng)[1]
            for _ in range(500)
        ]
        drifts_normal = [
            m.fill_price_with_pct("000999", "BUY", 100.0, name="普通股", rng=rng)[1]
            for _ in range(500)
        ]
        # ST 平均 drift > 普通
        assert (sum(drifts_st) / 500) > (sum(drifts_normal) / 500)

    def test_zero_pct_returns_base_price(self) -> None:
        m = SlippageModel(default_pct=0.0)
        assert m.fill_price("000001", "BUY", 100.0) == 100.0
        assert m.fill_price("000001", "SELL", 100.0) == 100.0

    def test_drift_sign_in_with_pct(self) -> None:
        m = SlippageModel(default_pct=0.01)
        rng = random.Random(7)
        _, dp_buy = m.fill_price_with_pct("000001", "BUY", 100.0, rng=rng)
        _, dp_sell = m.fill_price_with_pct("000001", "SELL", 100.0, rng=rng)
        assert dp_buy >= 0
        assert dp_sell <= 0

    def test_invalid_rates_rejected(self) -> None:
        with pytest.raises(ValueError):
            SlippageModel(default_pct=-0.01)
        with pytest.raises(ValueError):
            SlippageModel(default_pct=0.1)  # 10% 超界

    def test_default_slippage_model_no_seed(self) -> None:
        """默认无 seed → 真实随机；测试代码必须自己提供 seed."""
        m = default_slippage_model()
        assert m.seed is None


# ---------------------------------------------------------------------- #
# PaperBroker 集成
# ---------------------------------------------------------------------- #
class TestPaperBrokerWithV2Fees:
    """显式注入 v2 fee model 的端到端验证."""

    @pytest.fixture
    def broker_v2(self, tmp_path: Path) -> PaperBroker:
        return PaperBroker(
            db_path=tmp_path / "v2.db",
            initial_cash=200_000,
            fee_model=v2_fee_model(),
            slippage_model=None,  # 关闭滑点，专测 fee
        )

    def test_buy_writes_fee_v2_columns(self, broker_v2: PaperBroker) -> None:
        trade = broker_v2.submit_order(
            code="000001", name="平安银行", side="BUY",
            price=12.0, qty=100,
        )
        assert trade.fee_model_version == FEE_MODEL_V2
        # gross = 1200; commission = max(0.3, 5) = 5; transfer = 0.012
        assert trade.commission == pytest.approx(5.0)
        assert trade.stamp_tax == pytest.approx(0.0)
        assert trade.transfer_fee == pytest.approx(0.012, abs=1e-4)
        # cash_delta = -(1200 + 5 + 0.012) ≈ -1205.01
        assert trade.cash_delta == pytest.approx(-1205.012, abs=0.01)

    def test_sell_writes_stamp_tax(self, broker_v2: PaperBroker) -> None:
        # 先买 100 股以便卖
        broker_v2.submit_order(
            code="000001", name="平安银行", side="BUY",
            price=12.0, qty=100, enforce_ashare_rules=False,
        )
        trade = broker_v2.submit_order(
            code="000001", name="平安银行", side="SELL",
            price=15.0, qty=100, enforce_ashare_rules=False,
        )
        assert trade.fee_model_version == FEE_MODEL_V2
        # gross = 1500; stamp = 0.75; commission = max(0.375, 5) = 5; transfer = 0.015
        assert trade.stamp_tax == pytest.approx(0.75, abs=1e-4)
        assert trade.commission == pytest.approx(5.0)
        # cash_delta = +(1500 - 5 - 0.75 - 0.015) ≈ +1494.235
        assert trade.cash_delta == pytest.approx(1494.235, abs=0.01)

    def test_list_trades_returns_v2_columns(self, broker_v2: PaperBroker) -> None:
        broker_v2.submit_order(
            code="000001", name="平安银行", side="BUY",
            price=12.0, qty=100,
        )
        trades = broker_v2.list_trades()
        assert len(trades) == 1
        t = trades[0]
        assert t.fee_model_version == FEE_MODEL_V2
        assert t.stamp_tax == pytest.approx(0.0)
        assert t.transfer_fee > 0


class TestPaperBrokerWithSlippage:
    @pytest.fixture
    def broker_slip(self, tmp_path: Path) -> PaperBroker:
        return PaperBroker(
            db_path=tmp_path / "slip.db",
            initial_cash=200_000,
            fee_model=v2_fee_model(),
            slippage_model=SlippageModel(default_pct=0.01, seed=42),
        )

    def test_buy_fill_price_higher_than_base(self, broker_slip: PaperBroker) -> None:
        trade = broker_slip.submit_order(
            code="000999", name="某股", side="BUY",
            price=100.0, qty=100,
        )
        # base=100, BUY 滑点正向 → fill > 100
        assert trade.price >= 100.0
        assert trade.slippage_pct >= 0
        assert trade.price <= 101.0  # 滑点不超 1%

    def test_sell_fill_price_lower_than_base(self, broker_slip: PaperBroker) -> None:
        broker_slip.submit_order(
            code="000999", name="某股", side="BUY",
            price=100.0, qty=100, enforce_ashare_rules=False,
        )
        trade = broker_slip.submit_order(
            code="000999", name="某股", side="SELL",
            price=100.0, qty=100, enforce_ashare_rules=False,
        )
        # base=100, SELL 滑点负向 → fill < 100
        assert trade.price <= 100.0
        assert trade.slippage_pct <= 0


class TestBackwardCompatibility:
    """v1 路径必须保持完全兼容（零回归）."""

    def test_default_constructor_still_v1(self, tmp_path: Path) -> None:
        """不传 fee_model 时，trade.fee_model_version 必须是 1."""
        b = PaperBroker(
            db_path=tmp_path / "compat.db",
            initial_cash=100_000,
            commission=2.5e-4,
        )
        assert b.fee_model.version == FEE_MODEL_V1
        trade = b.submit_order(
            code="000001", name="平安银行", side="BUY",
            price=12.0, qty=100,
        )
        assert trade.fee_model_version == FEE_MODEL_V1
        # 仅佣金 = 1200 * 0.025% = 0.3（无最低 5 元）
        assert trade.commission == pytest.approx(0.3, abs=1e-4)
        assert trade.stamp_tax == 0.0
        assert trade.transfer_fee == 0.0

    def test_old_db_migration_keeps_v1_records(self, tmp_path: Path) -> None:
        """老 db 升级 schema 后，已有 trade 的 fee_model_version 默认 1."""
        db = tmp_path / "old.db"
        # 先用 v1（不传 fee_model）写一条 trade
        b1 = PaperBroker(
            db_path=db, initial_cash=100_000, commission=2.5e-4,
        )
        b1.submit_order(
            code="000001", name="平安银行", side="BUY",
            price=12.0, qty=100,
        )
        # 重新打开，列表应当能读出
        b2 = PaperBroker(
            db_path=db, initial_cash=999_999, commission=2.5e-4,
        )
        trades = b2.list_trades()
        assert len(trades) == 1
        assert trades[0].fee_model_version == FEE_MODEL_V1
        assert trades[0].slippage_pct == 0.0
