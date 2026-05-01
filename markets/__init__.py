"""市场抽象层.

为后续扩展加密货币 / 港股 / 美股 等多市场而预先建立的"概念基线"。
当前阶段仅 A 股一种市场，但所有"代码 + 计价 + 日历"的判定都通过本模块发出，
未来加新市场时只需注册新的 :class:`Symbol` 工厂、:class:`TradingCalendar` 实现。

入口::

    from markets import (
        Symbol, get_calendar,
        format_amount, format_quantity, format_percent, currency_symbol,
        MARKET_ASHARE, MARKET_BINANCE, CURRENCY_RMB, CURRENCY_USDT,
    )
"""

from markets.calendar import (
    AShareCalendar,
    AlwaysOpenCalendar,
    MarketStatus,
    TradingCalendar,
    get_calendar,
    register_calendar,
)
from markets.currency import (
    CURRENCY_SYMBOLS,
    currency_symbol,
    format_amount,
    format_percent,
    format_quantity,
    price_precision,
    quantity_precision,
)
from markets.types import (
    CRYPTO_MARKETS,
    CURRENCY_BTC,
    CURRENCY_ETH,
    CURRENCY_HKD,
    CURRENCY_RMB,
    CURRENCY_USD,
    CURRENCY_USDC,
    CURRENCY_USDT,
    KNOWN_MARKETS,
    MARKET_ASHARE,
    MARKET_BINANCE,
    MARKET_COINBASE,
    MARKET_HK,
    MARKET_OKX,
    MARKET_US,
    Symbol,
    default_quote_for,
)

__all__ = [
    # types
    "Symbol",
    "default_quote_for",
    # market constants
    "MARKET_ASHARE", "MARKET_HK", "MARKET_US",
    "MARKET_BINANCE", "MARKET_OKX", "MARKET_COINBASE",
    "KNOWN_MARKETS", "CRYPTO_MARKETS",
    # currency constants
    "CURRENCY_RMB", "CURRENCY_HKD", "CURRENCY_USD",
    "CURRENCY_USDT", "CURRENCY_USDC", "CURRENCY_BTC", "CURRENCY_ETH",
    "CURRENCY_SYMBOLS",
    # currency helpers
    "currency_symbol", "format_amount", "format_quantity",
    "format_percent", "price_precision", "quantity_precision",
    # calendars
    "TradingCalendar", "AShareCalendar", "AlwaysOpenCalendar",
    "MarketStatus", "get_calendar", "register_calendar",
]
