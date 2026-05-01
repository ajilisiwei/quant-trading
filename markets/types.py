"""市场与代码抽象.

未来扩展加密货币、港股、美股时，所有"代码"通过 :class:`Symbol` 统一表达。
当前 A 股阶段，绝大多数代码仍直接用裸 ``code: str``，``Symbol`` 用作类型边界
和向新市场扩展时的承接点。
"""

from __future__ import annotations

from dataclasses import dataclass


# ---------------------------------------------------------------------- #
# 市场标识（已知列表，可扩展）
# ---------------------------------------------------------------------- #
MARKET_ASHARE = "ASHARE"      # A 股（沪深北）
MARKET_HK = "HK"              # 港股
MARKET_US = "US"              # 美股
MARKET_BINANCE = "BINANCE"    # 加密 - Binance
MARKET_OKX = "OKX"            # 加密 - OKX
MARKET_COINBASE = "COINBASE"  # 加密 - Coinbase

KNOWN_MARKETS: frozenset[str] = frozenset(
    {
        MARKET_ASHARE,
        MARKET_HK,
        MARKET_US,
        MARKET_BINANCE,
        MARKET_OKX,
        MARKET_COINBASE,
    }
)

# 所有"加密类"市场，用于 24/7 日历推断等场景
CRYPTO_MARKETS: frozenset[str] = frozenset(
    {MARKET_BINANCE, MARKET_OKX, MARKET_COINBASE}
)


# ---------------------------------------------------------------------- #
# 计价币（quote currency）
# ---------------------------------------------------------------------- #
CURRENCY_RMB = "RMB"     # 人民币（A 股、港股通可用）
CURRENCY_HKD = "HKD"     # 港币
CURRENCY_USD = "USD"     # 美元
CURRENCY_USDT = "USDT"   # 泰达
CURRENCY_USDC = "USDC"   # USDC
CURRENCY_BTC = "BTC"     # 比特币（少数交易对会以 BTC 计价）
CURRENCY_ETH = "ETH"     # 以太币


# ---------------------------------------------------------------------- #
# 默认 quote 推断
# ---------------------------------------------------------------------- #
_MARKET_DEFAULT_QUOTE: dict[str, str] = {
    MARKET_ASHARE: CURRENCY_RMB,
    MARKET_HK: CURRENCY_HKD,
    MARKET_US: CURRENCY_USD,
    MARKET_BINANCE: CURRENCY_USDT,
    MARKET_OKX: CURRENCY_USDT,
    MARKET_COINBASE: CURRENCY_USD,
}


def default_quote_for(market: str) -> str:
    """市场默认计价币；未知市场返回 USDT."""
    return _MARKET_DEFAULT_QUOTE.get(market.upper(), CURRENCY_USDT)


# ---------------------------------------------------------------------- #
# Symbol
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class Symbol:
    """市场 + 代码 + 计价币的统一引用.

    Examples:
        >>> Symbol.ashare("600506", name="统一股份")
        Symbol(code='600506', market='ASHARE', quote='RMB', name='统一股份')

        >>> Symbol.crypto("BTC/USDT")
        Symbol(code='BTC/USDT', market='BINANCE', quote='USDT', name='')
    """

    code: str               # "600506" / "BTC/USDT" / "AAPL"
    market: str             # "ASHARE" / "BINANCE" / ...
    quote: str = CURRENCY_RMB
    name: str = ""

    def __post_init__(self) -> None:
        # 直接修改 frozen 字段必须用 object.__setattr__；这里只是规范化
        object.__setattr__(self, "code", str(self.code).strip())
        object.__setattr__(self, "market", str(self.market).upper())
        object.__setattr__(self, "quote", str(self.quote).upper())

    @property
    def is_crypto(self) -> bool:
        return self.market in CRYPTO_MARKETS

    @property
    def display(self) -> str:
        """适合 UI 展示的"短标识"."""
        if self.name:
            return f"{self.name} ({self.code})"
        return self.code

    @property
    def fq_code(self) -> str:
        """完全限定代码 ``MARKET:code``，用于跨市场唯一标识."""
        return f"{self.market}:{self.code}"

    # -- 工厂 ---------------------------------------------------------- #
    @classmethod
    def ashare(cls, code: str, name: str = "") -> Symbol:
        return cls(
            code=code,
            market=MARKET_ASHARE,
            quote=CURRENCY_RMB,
            name=name,
        )

    @classmethod
    def crypto(
        cls,
        pair: str,
        market: str = MARKET_BINANCE,
        name: str = "",
    ) -> Symbol:
        """从 ``BTC/USDT`` / ``BTC-USDT`` / ``BTCUSDT`` 任意常见格式解析."""
        normalized = pair.replace("-", "/").replace("_", "/")
        if "/" in normalized:
            quote = normalized.split("/")[1].upper()
        else:
            # 尝试切出 quote 后缀
            for suffix in (CURRENCY_USDT, CURRENCY_USDC, CURRENCY_USD,
                           CURRENCY_BTC, CURRENCY_ETH):
                if normalized.upper().endswith(suffix):
                    quote = suffix
                    break
            else:
                quote = CURRENCY_USDT
        return cls(code=normalized, market=market, quote=quote, name=name)

    @classmethod
    def from_dict(cls, data: dict) -> Symbol:
        """从 yaml/json 配置构造。``market`` 缺省时认为是 A 股."""
        return cls(
            code=str(data["code"]),
            market=str(data.get("market", MARKET_ASHARE)),
            quote=str(data.get("quote") or default_quote_for(
                data.get("market", MARKET_ASHARE)
            )),
            name=str(data.get("name", "")),
        )


__all__ = [
    # constants
    "MARKET_ASHARE", "MARKET_HK", "MARKET_US",
    "MARKET_BINANCE", "MARKET_OKX", "MARKET_COINBASE",
    "KNOWN_MARKETS", "CRYPTO_MARKETS",
    "CURRENCY_RMB", "CURRENCY_HKD", "CURRENCY_USD",
    "CURRENCY_USDT", "CURRENCY_USDC", "CURRENCY_BTC", "CURRENCY_ETH",
    # functions
    "default_quote_for",
    # types
    "Symbol",
]
