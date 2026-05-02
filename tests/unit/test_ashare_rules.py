"""data.ashare_rules 单元测试."""

from __future__ import annotations

import pytest

from data.ashare_rules import (
    DEFAULT_LIMIT_PCT_GROWTH,
    DEFAULT_LIMIT_PCT_MAIN,
    DEFAULT_LIMIT_PCT_ST,
    ashare_limit_pct,
    compute_limit_prices,
    is_growth_board,
    is_sh_stock,
    is_st_stock,
    is_sz_stock,
)

pytestmark = pytest.mark.unit


class TestIsStStock:
    @pytest.mark.parametrize(
        "name",
        [
            "ST康美",
            "*ST康得",
            "st 康美",  # 小写 + 空格
            "*st 康得",
            "PIPST宝",  # 含子串也判定为 ST
            "ABC ST",
        ],
    )
    def test_st_names(self, name: str) -> None:
        assert is_st_stock(name) is True

    @pytest.mark.parametrize("name", ["平安银行", "贵州茅台", "", "  "])
    def test_non_st_names(self, name: str) -> None:
        assert is_st_stock(name) is False


class TestIsShStock:
    @pytest.mark.parametrize(
        "code",
        ["600000", "600519", "601318", "688001", "688981", "900901"],
    )
    def test_sh(self, code: str) -> None:
        assert is_sh_stock(code) is True

    @pytest.mark.parametrize(
        "code",
        ["000001", "000333", "300750", "301236", "200001", "835174"],
    )
    def test_not_sh(self, code: str) -> None:
        assert is_sh_stock(code) is False


class TestIsSzStock:
    @pytest.mark.parametrize(
        "code",
        ["000001", "000333", "002594", "300750", "301236"],
    )
    def test_sz(self, code: str) -> None:
        assert is_sz_stock(code) is True

    @pytest.mark.parametrize(
        "code",
        ["600000", "688001", "900901", "835174"],
    )
    def test_not_sz(self, code: str) -> None:
        assert is_sz_stock(code) is False


class TestIsGrowthBoard:
    @pytest.mark.parametrize(
        "code",
        ["300750", "301236", "688001", "688981", "689009"],
    )
    def test_growth(self, code: str) -> None:
        assert is_growth_board(code) is True

    @pytest.mark.parametrize(
        "code",
        ["600000", "601318", "000001", "002594", "900901"],
    )
    def test_main_board(self, code: str) -> None:
        assert is_growth_board(code) is False


class TestAshareLimitPct:
    def test_main_board_default(self) -> None:
        assert ashare_limit_pct("600000", "浦发银行") == DEFAULT_LIMIT_PCT_MAIN
        assert ashare_limit_pct("000001", "平安银行") == DEFAULT_LIMIT_PCT_MAIN

    def test_growth_board(self) -> None:
        assert ashare_limit_pct("300750", "宁德时代") == DEFAULT_LIMIT_PCT_GROWTH
        assert ashare_limit_pct("688981", "中芯国际") == DEFAULT_LIMIT_PCT_GROWTH

    def test_st_overrides_growth(self) -> None:
        # 创业板 ST 也应该按 5% 处理（ST 优先级最高）
        assert ashare_limit_pct("300003", "*ST 乐凯") == DEFAULT_LIMIT_PCT_ST

    def test_st_main_board(self) -> None:
        assert ashare_limit_pct("600001", "ST 康美") == DEFAULT_LIMIT_PCT_ST

    def test_no_name_defaults_to_code_judging(self) -> None:
        # 无 name 时不能进 ST 分支
        assert ashare_limit_pct("688001") == DEFAULT_LIMIT_PCT_GROWTH
        assert ashare_limit_pct("600000") == DEFAULT_LIMIT_PCT_MAIN

    def test_custom_pcts_override(self) -> None:
        assert (
            ashare_limit_pct("600000", "x", main_pct=0.07, growth_pct=0.15, st_pct=0.03)
            == 0.07
        )
        assert (
            ashare_limit_pct("300750", "x", main_pct=0.07, growth_pct=0.15, st_pct=0.03)
            == 0.15
        )
        assert (
            ashare_limit_pct("600001", "*ST x", main_pct=0.07, growth_pct=0.15, st_pct=0.03)
            == 0.03
        )


class TestComputeLimitPrices:
    def test_main_board_10_pct(self) -> None:
        lower, upper = compute_limit_prices(10.00, "600519", "贵州茅台")
        assert upper == 11.00
        assert lower == 9.00

    def test_growth_board_20_pct(self) -> None:
        lower, upper = compute_limit_prices(50.00, "300750", "宁德时代")
        assert upper == 60.00
        assert lower == 40.00

    def test_star_board_20_pct(self) -> None:
        lower, upper = compute_limit_prices(100.00, "688981", "中芯国际")
        assert upper == 120.00
        assert lower == 80.00

    def test_st_5_pct(self) -> None:
        lower, upper = compute_limit_prices(10.00, "600001", "ST 康美")
        assert upper == 10.50
        assert lower == 9.50

    def test_rounding_to_cent(self) -> None:
        # 7.77 × 1.10 = 8.547 → 8.55；7.77 × 0.90 = 6.993 → 6.99
        lower, upper = compute_limit_prices(7.77, "600000", "浦发银行")
        assert upper == 8.55
        assert lower == 6.99

    @pytest.mark.parametrize("bad", [0, -1.0, float("nan"), float("inf")])
    def test_invalid_prev_close_raises(self, bad: float) -> None:
        with pytest.raises(ValueError, match="prev_close"):
            compute_limit_prices(bad, "600000")

    def test_none_prev_close_raises(self) -> None:
        with pytest.raises(ValueError):
            compute_limit_prices(None, "600000")  # type: ignore[arg-type]
