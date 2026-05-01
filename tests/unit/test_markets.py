"""markets 模块单元测试 (types / currency / calendar)."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from markets import (
    AlwaysOpenCalendar,
    AShareCalendar,
    CRYPTO_MARKETS,
    CURRENCY_RMB,
    CURRENCY_USDT,
    MARKET_ASHARE,
    MARKET_BINANCE,
    Symbol,
    currency_symbol,
    default_quote_for,
    format_amount,
    format_percent,
    format_quantity,
    get_calendar,
    price_precision,
    quantity_precision,
    register_calendar,
)


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# Symbol
# ---------------------------------------------------------------------- #
class TestSymbol:
    def test_ashare_factory(self) -> None:
        s = Symbol.ashare("600506", "统一股份")
        assert s.code == "600506"
        assert s.market == "ASHARE"
        assert s.quote == "RMB"
        assert s.name == "统一股份"
        assert s.is_crypto is False

    def test_crypto_factory_with_slash(self) -> None:
        s = Symbol.crypto("BTC/USDT")
        assert s.code == "BTC/USDT"
        assert s.market == "BINANCE"
        assert s.quote == "USDT"
        assert s.is_crypto is True

    def test_crypto_factory_with_dash(self) -> None:
        s = Symbol.crypto("ETH-USDC", market="OKX")
        assert s.code == "ETH/USDC"
        assert s.quote == "USDC"
        assert s.market == "OKX"

    def test_crypto_factory_concatenated(self) -> None:
        s = Symbol.crypto("BTCUSDT")
        assert s.quote == "USDT"

    def test_normalization(self) -> None:
        s = Symbol(code="  600506  ", market="ashare", quote="rmb")
        assert s.code == "600506"
        assert s.market == "ASHARE"
        assert s.quote == "RMB"

    def test_fq_code_unique_across_markets(self) -> None:
        ashare = Symbol.ashare("600506")
        crypto = Symbol(code="600506", market="BINANCE")
        assert ashare.fq_code != crypto.fq_code
        assert ashare.fq_code == "ASHARE:600506"
        assert crypto.fq_code == "BINANCE:600506"

    def test_display_with_name(self) -> None:
        assert Symbol.ashare("600506", "统一").display == "统一 (600506)"

    def test_display_without_name(self) -> None:
        assert Symbol.ashare("600506").display == "600506"

    def test_from_dict_old_format(self) -> None:
        # 兼容旧 watchlist 配置（无 market 字段）
        s = Symbol.from_dict({"code": "600506", "name": "统一股份"})
        assert s.market == "ASHARE"
        assert s.quote == "RMB"

    def test_from_dict_new_format(self) -> None:
        s = Symbol.from_dict(
            {"code": "BTC/USDT", "name": "Bitcoin", "market": "binance"}
        )
        assert s.market == "BINANCE"
        assert s.quote == "USDT"  # 自动从 market 推断


class TestDefaultQuote:
    @pytest.mark.parametrize(
        "market, quote",
        [
            (MARKET_ASHARE, CURRENCY_RMB),
            (MARKET_BINANCE, CURRENCY_USDT),
            ("HK", "HKD"),
            ("US", "USD"),
        ],
    )
    def test_known_markets(self, market: str, quote: str) -> None:
        assert default_quote_for(market) == quote

    def test_unknown_market_defaults_to_usdt(self) -> None:
        assert default_quote_for("MARS") == "USDT"


# ---------------------------------------------------------------------- #
# Currency
# ---------------------------------------------------------------------- #
class TestCurrencySymbol:
    def test_known(self) -> None:
        assert currency_symbol("RMB") == "¥"
        assert currency_symbol("USDT") == "₮"
        assert currency_symbol("USD") == "$"
        assert currency_symbol("BTC") == "₿"

    def test_unknown_returns_uppercase(self) -> None:
        assert currency_symbol("XYZ") == "XYZ"

    def test_case_insensitive(self) -> None:
        assert currency_symbol("rmb") == "¥"


class TestFormatAmount:
    def test_rmb(self) -> None:
        assert format_amount(1234567.89, "RMB") == "¥1,234,567.89"

    def test_usdt_4_decimals(self) -> None:
        assert format_amount(0.005432, "USDT") == "₮0.0054"

    def test_signed_positive(self) -> None:
        assert format_amount(100.5, "RMB", sign=True) == "+¥100.50"

    def test_signed_negative(self) -> None:
        assert format_amount(-100.5, "RMB", sign=True) == "−¥100.50"

    def test_signed_zero_no_prefix(self) -> None:
        assert format_amount(0, "RMB", sign=True) == "¥0.00"


class TestFormatQuantity:
    def test_ashare_integer(self) -> None:
        assert format_quantity(100, "ASHARE") == "100"
        assert format_quantity(1234, "ASHARE") == "1,234"

    def test_crypto_strips_trailing_zeros(self) -> None:
        assert format_quantity(0.00010000, "BINANCE") == "0.0001"

    def test_crypto_full_precision(self) -> None:
        assert format_quantity(0.00012345, "BINANCE") == "0.00012345"


class TestFormatPercent:
    def test_positive(self) -> None:
        assert format_percent(0.27) == "+0.27%"

    def test_negative(self) -> None:
        assert format_percent(-3.41) == "−3.41%"

    def test_zero(self) -> None:
        assert format_percent(0) == "±0.00%"

    def test_no_sign(self) -> None:
        assert format_percent(1.5, sign=False) == "1.50%"


class TestPrecision:
    def test_price_precision(self) -> None:
        assert price_precision("RMB") == 2
        assert price_precision("USDT") == 4
        assert price_precision("BTC") == 6

    def test_quantity_precision(self) -> None:
        assert quantity_precision("ASHARE") == 0
        assert quantity_precision("BINANCE") == 8


# ---------------------------------------------------------------------- #
# AShareCalendar
# ---------------------------------------------------------------------- #
class TestAShareCalendar:
    @pytest.fixture
    def cal(self) -> AShareCalendar:
        return AShareCalendar()

    def test_weekend_not_trading(self, cal: AShareCalendar) -> None:
        # 2026-05-02 (Sat), 2026-05-03 (Sun)
        assert cal.is_trading_day(date(2026, 5, 2)) is False
        assert cal.is_trading_day(date(2026, 5, 3)) is False

    def test_holiday_not_trading(self, cal: AShareCalendar) -> None:
        # 2026-05-01 劳动节
        assert cal.is_trading_day(date(2026, 5, 1)) is False

    def test_normal_workday_trading(self, cal: AShareCalendar) -> None:
        assert cal.is_trading_day(date(2026, 4, 30)) is True  # 周四

    def test_status_pre_market(self, cal: AShareCalendar) -> None:
        assert cal.status(datetime(2026, 4, 30, 9, 0)) == "pre"

    def test_status_open_morning(self, cal: AShareCalendar) -> None:
        assert cal.status(datetime(2026, 4, 30, 10, 0)) == "open"

    def test_status_lunch(self, cal: AShareCalendar) -> None:
        assert cal.status(datetime(2026, 4, 30, 12, 0)) == "lunch"

    def test_status_open_afternoon(self, cal: AShareCalendar) -> None:
        assert cal.status(datetime(2026, 4, 30, 14, 30)) == "open"

    def test_status_post_market(self, cal: AShareCalendar) -> None:
        assert cal.status(datetime(2026, 4, 30, 15, 30)) == "post"

    def test_status_holiday_anytime_closed(self, cal: AShareCalendar) -> None:
        assert cal.status(datetime(2026, 5, 1, 10, 0)) == "closed"

    def test_next_open_after_close_same_day(self, cal: AShareCalendar) -> None:
        # 周四 16:00 → 应该是周五 09:30
        result = cal.next_open(datetime(2026, 4, 30, 16, 0))
        # 但 5/1 是劳动节假期，下一个交易日是 5/4
        # 注意：5/4 也在 holidays 里。让我们计算实际结果
        assert result.weekday() < 5
        assert cal.is_trading_day(result.date())
        assert result.time().hour == 9

    def test_next_open_lunch_break(self, cal: AShareCalendar) -> None:
        result = cal.next_open(datetime(2026, 4, 30, 12, 0))
        assert result.date() == date(2026, 4, 30)
        assert result.hour == 13

    def test_next_open_before_market(self, cal: AShareCalendar) -> None:
        result = cal.next_open(datetime(2026, 4, 30, 8, 0))
        assert result.date() == date(2026, 4, 30)
        assert result.hour == 9
        assert result.minute == 30


# ---------------------------------------------------------------------- #
# AlwaysOpenCalendar
# ---------------------------------------------------------------------- #
class TestAlwaysOpenCalendar:
    def test_always_trading(self) -> None:
        cal = AlwaysOpenCalendar()
        assert cal.is_trading_day(date(2026, 1, 1)) is True
        assert cal.is_trading_day(date(2026, 5, 2)) is True  # 周六

    def test_always_open(self) -> None:
        cal = AlwaysOpenCalendar()
        assert cal.status(datetime(2026, 1, 1, 3, 0)) == "open"
        assert cal.status(datetime(2026, 5, 2, 23, 59)) == "open"


# ---------------------------------------------------------------------- #
# Registry
# ---------------------------------------------------------------------- #
class TestGetCalendar:
    def test_ashare_returns_ashare_cal(self) -> None:
        assert isinstance(get_calendar("ASHARE"), AShareCalendar)

    def test_binance_returns_always_open(self) -> None:
        cal = get_calendar("BINANCE")
        assert isinstance(cal, AlwaysOpenCalendar)

    def test_unknown_market_returns_always_open(self) -> None:
        cal = get_calendar("MARS")
        assert isinstance(cal, AlwaysOpenCalendar)

    def test_register_custom(self) -> None:
        custom = AlwaysOpenCalendar(market_id="CUSTOM")
        register_calendar("CUSTOM", custom)
        assert get_calendar("CUSTOM") is custom


def test_crypto_markets_constants() -> None:
    assert "BINANCE" in CRYPTO_MARKETS
    assert "OKX" in CRYPTO_MARKETS
    assert "ASHARE" not in CRYPTO_MARKETS
