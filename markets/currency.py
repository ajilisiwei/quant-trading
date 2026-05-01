"""货币符号、价格 / 数量 格式化.

所有 UI 与日志输出层共享的金额展示规则集中在此，避免散落的硬编码 ``¥`` 符号。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Union

from markets.types import (
    CURRENCY_BTC,
    CURRENCY_ETH,
    CURRENCY_HKD,
    CURRENCY_RMB,
    CURRENCY_USD,
    CURRENCY_USDC,
    CURRENCY_USDT,
    CRYPTO_MARKETS,
    MARKET_ASHARE,
    MARKET_HK,
    MARKET_US,
)


# ---------------------------------------------------------------------- #
# 符号
# ---------------------------------------------------------------------- #
CURRENCY_SYMBOLS: dict[str, str] = {
    CURRENCY_RMB: "¥",
    "CNY": "¥",
    CURRENCY_HKD: "HK$",
    CURRENCY_USD: "$",
    CURRENCY_USDC: "$",
    CURRENCY_USDT: "₮",
    CURRENCY_BTC: "₿",
    CURRENCY_ETH: "Ξ",
    "EUR": "€",
    "JPY": "¥",
    "GBP": "£",
}

# 价格小数位（用于 UI 展示）
_PRICE_PRECISION: dict[str, int] = {
    CURRENCY_RMB: 2,
    CURRENCY_HKD: 2,
    CURRENCY_USD: 2,
    CURRENCY_USDC: 4,
    CURRENCY_USDT: 4,
    CURRENCY_BTC: 6,
    CURRENCY_ETH: 6,
}

# 数量小数位（按市场区分）
_QUANTITY_PRECISION: dict[str, int] = {
    MARKET_ASHARE: 0,         # 整股
    MARKET_HK: 0,             # 整手（暂不区分）
    MARKET_US: 4,             # 美股可拆分到小数股
    "BINANCE": 8,
    "OKX": 8,
    "COINBASE": 8,
}


Number = Union[int, float, Decimal]


# ---------------------------------------------------------------------- #
# 公共 API
# ---------------------------------------------------------------------- #
def currency_symbol(quote: str) -> str:
    """返回货币展示符号；未知 quote 返回 quote 本身（如 ``XYZ``）."""
    return CURRENCY_SYMBOLS.get(quote.upper(), quote.upper())


def price_precision(quote: str) -> int:
    """该计价币默认价格保留小数位数."""
    return _PRICE_PRECISION.get(quote.upper(), 2)


def quantity_precision(market: str) -> int:
    """该市场默认数量保留小数位数。0 表示整数（A 股 / 港股）."""
    return _QUANTITY_PRECISION.get(market.upper(), 4)


def format_amount(
    value: Number,
    quote: str = CURRENCY_RMB,
    *,
    precision: int | None = None,
    sign: bool = False,
) -> str:
    """格式化金额：``¥1,234,567.89`` / ``$0.5432`` / ``₮1.0001``.

    :param sign: 是否带正负号（用于盈亏展示）。
    """
    p = price_precision(quote) if precision is None else precision
    symbol = currency_symbol(quote)
    v = float(value)
    if sign and v != 0:
        prefix = "+" if v > 0 else "−"
        return f"{prefix}{symbol}{abs(v):,.{p}f}"
    return f"{symbol}{v:,.{p}f}"


def format_quantity(qty: Number, market: str = MARKET_ASHARE) -> str:
    """格式化数量。整股市场显示 ``1,234``；加密显示 ``0.0001234``（去尾零）."""
    p = quantity_precision(market)
    v = float(qty)
    if p == 0:
        return f"{int(round(v)):,}"
    formatted = f"{v:,.{p}f}"
    # 去除小数尾随的 0，但保留整数部分
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted or "0"


def format_percent(value: Number, *, sign: bool = True, precision: int = 2) -> str:
    """格式化百分比：``+0.27%`` / ``−3.41%``."""
    v = float(value)
    if not sign:
        return f"{v:.{precision}f}%"
    if v > 0:
        return f"+{v:.{precision}f}%"
    if v < 0:
        return f"−{abs(v):.{precision}f}%"
    return f"±{v:.{precision}f}%"


__all__ = [
    "CURRENCY_SYMBOLS",
    "currency_symbol",
    "price_precision",
    "quantity_precision",
    "format_amount",
    "format_quantity",
    "format_percent",
]
