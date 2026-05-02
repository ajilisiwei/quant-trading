"""data.liquidity 单元测试."""

from __future__ import annotations

import math

import pytest

from data.liquidity import (
    DEFAULT_LIQUIDITY_PCT,
    LOT_SIZE,
    REASON_OK,
    REASON_TOO_LOW,
    REASON_TRUNCATED,
    compute_max_qty,
    truncate_qty,
)

pytestmark = pytest.mark.unit


class TestComputeMaxQty:
    def test_basic_1pct(self) -> None:
        # 5 日均额 1 亿，1% = 100 万；price=10 → 10 万股 → 整 100 手
        max_qty = compute_max_qty("600000", 10.0, 100_000_000)
        assert max_qty == 100_000
        assert max_qty % LOT_SIZE == 0

    def test_floor_to_lot(self) -> None:
        # max_amount = 10000 * 0.01 = 100；price=3 → 33.33 股 → 0
        # 必须向下取整到 100 手
        assert compute_max_qty("600000", 3.0, 10_000) == 0

    def test_floor_to_lot_partial(self) -> None:
        # max_amount = 100_000 * 0.01 = 1000；price=3 → 333.33 → 300
        assert compute_max_qty("600000", 3.0, 100_000) == 300

    def test_custom_pct(self) -> None:
        # liquidity_pct = 0.05 → 5 倍于默认
        result = compute_max_qty("600000", 10.0, 100_000_000, liquidity_pct=0.05)
        assert result == 500_000

    def test_default_pct_used(self) -> None:
        # 未传 liquidity_pct 时使用默认 1%
        with_default = compute_max_qty("600000", 10.0, 100_000_000)
        with_explicit = compute_max_qty(
            "600000", 10.0, 100_000_000, liquidity_pct=DEFAULT_LIQUIDITY_PCT
        )
        assert with_default == with_explicit

    def test_zero_avg_amount(self) -> None:
        assert compute_max_qty("600000", 10.0, 0) == 0

    @pytest.mark.parametrize("price", [0, -1.0, math.nan, math.inf])
    def test_invalid_price_raises(self, price: float) -> None:
        with pytest.raises(ValueError, match="target_price"):
            compute_max_qty("600000", price, 100_000_000)

    @pytest.mark.parametrize("amt", [-1.0, math.nan, math.inf])
    def test_invalid_amount_raises(self, amt: float) -> None:
        with pytest.raises(ValueError, match="avg_5d_amount"):
            compute_max_qty("600000", 10.0, amt)

    def test_invalid_pct_raises(self) -> None:
        with pytest.raises(ValueError, match="liquidity_pct"):
            compute_max_qty("600000", 10.0, 100_000_000, liquidity_pct=-0.1)

    def test_invalid_lot_size_raises(self) -> None:
        with pytest.raises(ValueError, match="lot_size"):
            compute_max_qty("600000", 10.0, 100_000_000, lot_size=0)


class TestTruncateQty:
    def test_under_max_returns_requested(self) -> None:
        actual, reason = truncate_qty(1_000, 10_000)
        assert actual == 1_000
        assert reason == REASON_OK

    def test_equal_to_max_returns_requested(self) -> None:
        actual, reason = truncate_qty(10_000, 10_000)
        assert actual == 10_000
        assert reason == REASON_OK

    def test_over_max_truncates(self) -> None:
        actual, reason = truncate_qty(50_000, 10_000)
        assert actual == 10_000
        assert reason == REASON_TRUNCATED

    def test_too_low_returns_zero(self) -> None:
        # max_qty < 1 手 → 整体作废
        actual, reason = truncate_qty(1_000, 50)
        assert actual == 0
        assert reason == REASON_TOO_LOW

    def test_too_low_zero_max(self) -> None:
        actual, reason = truncate_qty(1_000, 0)
        assert actual == 0
        assert reason == REASON_TOO_LOW

    def test_negative_requested_raises(self) -> None:
        with pytest.raises(ValueError, match="requested_qty"):
            truncate_qty(-1, 10_000)

    def test_negative_max_raises(self) -> None:
        with pytest.raises(ValueError, match="max_qty"):
            truncate_qty(1_000, -1)

    def test_invalid_lot_size_raises(self) -> None:
        with pytest.raises(ValueError, match="lot_size"):
            truncate_qty(1_000, 10_000, lot_size=0)

    def test_custom_lot_size(self) -> None:
        # 港股 1 手不一定 100，验证可注入
        actual, reason = truncate_qty(1_000, 50, lot_size=100)
        assert actual == 0
        assert reason == REASON_TOO_LOW


class TestEndToEnd:
    """compute_max_qty + truncate_qty 串联."""

    def test_truncates_when_over_capacity(self) -> None:
        # 5 日均额 1000 万，1% = 10 万；price=10 → 1 万股
        max_qty = compute_max_qty("600000", 10.0, 10_000_000)
        assert max_qty == 10_000
        actual, reason = truncate_qty(50_000, max_qty)
        assert actual == 10_000
        assert reason == REASON_TRUNCATED

    def test_passes_when_within_capacity(self) -> None:
        max_qty = compute_max_qty("600000", 10.0, 10_000_000)
        actual, reason = truncate_qty(5_000, max_qty)
        assert actual == 5_000
        assert reason == REASON_OK
