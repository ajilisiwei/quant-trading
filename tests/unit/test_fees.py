"""data.fees 单元测试."""

from __future__ import annotations

import math

import pytest

from data.fees import (
    DEFAULT_FEE_MODEL,
    FeeModel,
    compute_fees,
    total_fee,
)

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# FeeModel 校验
# ---------------------------------------------------------------------- #
class TestFeeModelValidation:
    def test_default_values(self) -> None:
        m = FeeModel()
        assert m.commission_rate == pytest.approx(2.5e-4)
        assert m.stamp_duty_rate == pytest.approx(5e-4)
        assert m.transfer_fee_rate == pytest.approx(1e-5)
        assert m.min_commission == pytest.approx(5.0)

    def test_frozen(self) -> None:
        m = FeeModel()
        with pytest.raises(Exception):  # FrozenInstanceError 是 dataclasses 内部
            m.commission_rate = 0.001  # type: ignore[misc]

    @pytest.mark.parametrize(
        "field,value",
        [
            ("commission_rate", -0.001),
            ("stamp_duty_rate", -1e-9),
            ("transfer_fee_rate", -1e-9),
            ("min_commission", -1.0),
        ],
    )
    def test_negative_rejected(self, field: str, value: float) -> None:
        with pytest.raises(ValueError, match=field):
            FeeModel(**{field: value})

    @pytest.mark.parametrize(
        "field",
        ["commission_rate", "stamp_duty_rate", "transfer_fee_rate"],
    )
    def test_rate_above_one_rejected(self, field: str) -> None:
        with pytest.raises(ValueError, match=field):
            FeeModel(**{field: 1.1})

    def test_nan_rejected(self) -> None:
        with pytest.raises(ValueError):
            FeeModel(commission_rate=math.nan)


# ---------------------------------------------------------------------- #
# compute_fees / total_fee
# ---------------------------------------------------------------------- #
class TestComputeFees:
    def test_sh_buy_basic(self) -> None:
        # 600519 沪市，price=100，qty=1000 → gross=100_000
        # commission = 100_000 * 2.5e-4 = 25 (高于 min 5)
        # stamp_duty = 0 (BUY)
        # transfer_fee = 100_000 * 1e-5 = 1.0 (沪市)
        out = compute_fees("BUY", "600519", 100.0, 1000)
        assert out["commission"] == pytest.approx(25.0)
        assert out["stamp_duty"] == 0.0
        assert out["transfer_fee"] == pytest.approx(1.0)
        assert out["total"] == pytest.approx(26.0)

    def test_sh_sell_full_fees(self) -> None:
        # SELL 沪市同仓位
        # stamp_duty = 100_000 * 5e-4 = 50
        # 其他不变
        out = compute_fees("SELL", "600519", 100.0, 1000)
        assert out["commission"] == pytest.approx(25.0)
        assert out["stamp_duty"] == pytest.approx(50.0)
        assert out["transfer_fee"] == pytest.approx(1.0)
        assert out["total"] == pytest.approx(76.0)

    def test_sz_buy_no_transfer_fee(self) -> None:
        # 000001 深市 → 无过户费
        out = compute_fees("BUY", "000001", 10.0, 1000)
        assert out["commission"] == pytest.approx(5.0)  # min commission 触发
        assert out["stamp_duty"] == 0.0
        assert out["transfer_fee"] == 0.0
        assert out["total"] == pytest.approx(5.0)

    def test_sz_sell_no_transfer_fee(self) -> None:
        # 300750 深市创业板，SELL 仅佣金 + 印花
        out = compute_fees("SELL", "300750", 100.0, 1000)
        # commission = 25, stamp_duty = 50, transfer_fee = 0
        assert out["transfer_fee"] == 0.0
        assert out["stamp_duty"] == pytest.approx(50.0)
        assert out["commission"] == pytest.approx(25.0)
        assert out["total"] == pytest.approx(75.0)

    def test_min_commission_floor(self) -> None:
        # 极小金额触发最低佣金
        # gross = 10 * 100 = 1000，1000 * 2.5e-4 = 0.25 < min(5)
        out = compute_fees("BUY", "600000", 10.0, 100)
        assert out["commission"] == pytest.approx(5.0)

    def test_custom_model(self) -> None:
        # 全部费率为 0 + 最低佣金 0 → total = 0
        zero_model = FeeModel(
            commission_rate=0.0,
            stamp_duty_rate=0.0,
            transfer_fee_rate=0.0,
            min_commission=0.0,
        )
        out = compute_fees("SELL", "600519", 100.0, 1000, zero_model)
        assert out["total"] == 0.0
        assert out["commission"] == 0.0

    def test_sell_lowercase_normalized(self) -> None:
        out = compute_fees("sell", "600519", 100.0, 1000)
        assert out["stamp_duty"] > 0  # 已识别为 SELL

    def test_invalid_side_raises(self) -> None:
        with pytest.raises(ValueError, match="side"):
            compute_fees("HOLD", "600519", 100.0, 1000)

    @pytest.mark.parametrize("price", [0, -1.0, math.nan, math.inf])
    def test_invalid_price_raises(self, price: float) -> None:
        with pytest.raises(ValueError, match="price"):
            compute_fees("BUY", "600519", price, 1000)

    @pytest.mark.parametrize("qty", [0, -100, math.nan])
    def test_invalid_qty_raises(self, qty: float) -> None:
        with pytest.raises(ValueError, match="qty"):
            compute_fees("BUY", "600519", 10.0, qty)

    def test_default_model_is_default_fee_model(self) -> None:
        # compute_fees 不传 model 时应使用 DEFAULT_FEE_MODEL
        out_default = compute_fees("BUY", "600519", 100.0, 1000)
        out_explicit = compute_fees("BUY", "600519", 100.0, 1000, DEFAULT_FEE_MODEL)
        assert out_default == out_explicit


class TestTotalFee:
    def test_returns_float_total(self) -> None:
        t = total_fee("SELL", "600519", 100.0, 1000)
        assert isinstance(t, float)
        # 与 compute_fees total 一致
        assert t == pytest.approx(compute_fees("SELL", "600519", 100.0, 1000)["total"])

    def test_uses_provided_model(self) -> None:
        m = FeeModel(commission_rate=0.0, stamp_duty_rate=0.0, transfer_fee_rate=0.0, min_commission=0.0)
        assert total_fee("BUY", "600519", 100.0, 1000, m) == 0.0
