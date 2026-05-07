"""风控数据结构.

所有结构均使用 ``@dataclass(frozen=True)``，保证不可变性，便于在多线程/缓存中安全传递。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Position:
    """单只标的的当前持仓快照.

    :param qty: 数量。A 股为整数（如 100 股），加密货币为浮点（如 0.0001 BTC）。
    :param available_qty: 可卖数量。A 股 T+1 限制下，当日买入的部分进 ``qty`` 但
        ``available_qty`` 仍按昨日为准；次日开盘前 ``broker.release_t1_locks`` 释放。
        默认 = ``qty``（非 A 股或加密币种不区分）。
    """

    code: str
    name: str
    qty: float               # A 股 100 股 / 加密 0.0001 BTC 都用 float
    cost: float              # 平均成本价
    market_value: float      # 当前市值（最近收盘价 × qty）
    market: str = "ASHARE"
    currency: str = "RMB"
    available_qty: float = 0.0


@dataclass(frozen=True)
class RiskContext:
    """风控决策所需的账户上下文.

    在没有真实账户接入前（即纯信号扫描场景），可以传入一个零持仓、零亏损的"空仓上下文"，
    仍能让黑名单与（未来）入场资金检查生效。
    """

    portfolio_value: float = 0.0          # 组合当前净值
    daily_pnl_pct: float = 0.0            # 当日组合盈亏百分比（-3.0 表示亏 3%）
    positions: dict[str, Position] = field(default_factory=dict)
    todays_trade_count: int = 0           # 今日已成交笔数（用于 max_daily_trades 风控）

    def position_of(self, code: str) -> Position | None:
        return self.positions.get(code)


@dataclass(frozen=True)
class BlacklistEntry:
    """黑名单条目."""

    code: str
    reason: str = ""


@dataclass(frozen=True)
class RiskRules:
    """风控规则集合.

    - ``max_position_pct``: 单股最大仓位占比 (0~1)。0 = 不允许任何持仓；1 = 不限制。
    - ``daily_loss_limit_pct``: 日亏损上限（负百分比）。低于此阈值后熔断 BUY 信号。
      为 ``None`` 表示不启用熔断。
    - ``blacklist``: 代码黑名单。
    - ``max_sector_pct``: 单行业最大集中度 (0~1)。0 = 不允许任何行业敞口；
      1 = 不限制（默认）。需要 ``sectors`` 提供 code → sector 映射才会生效。
    - ``sectors``: 代码 → 行业 映射；用于 ``max_sector_pct`` 与组合分析。
    """

    max_position_pct: float = 1.0
    daily_loss_limit_pct: float | None = None
    blacklist: tuple[BlacklistEntry, ...] = ()
    max_sector_pct: float = 1.0
    sectors: dict[str, str] = field(default_factory=dict)
    max_daily_trades: int | None = None  # 单日最大成交笔数，None=不限制
    # Sprint 18 P0-5：ST 股一键拦截。True 时所有名字含 "ST" 的 BUY 信号
    # 都会被风控拦截（理由：A 股 ST 股流动性差、退市风险大、滑点高，
    # 散户量化策略默认不参与）。SELL 信号不拦（已持仓的 ST 还要能卖）。
    block_st_stocks: bool = False

    @property
    def blacklist_codes(self) -> frozenset[str]:
        return frozenset(b.code for b in self.blacklist)

    def blacklist_reason(self, code: str) -> str | None:
        for entry in self.blacklist:
            if entry.code == code:
                return entry.reason or "在黑名单"
        return None

    def sector_of(self, code: str) -> str | None:
        """返回代码所属行业；未配置时返回 ``None``。"""
        return self.sectors.get(code)


@dataclass(frozen=True)
class RiskDecision:
    """单条信号的风控决策结果."""

    passed: bool
    reason: str = ""           # 拦截原因；passed=True 时为空
    rule: str = ""             # 触发的规则名（blacklist / position_limit / daily_loss）


__all__ = [
    "Position",
    "RiskContext",
    "BlacklistEntry",
    "RiskRules",
    "RiskDecision",
]
