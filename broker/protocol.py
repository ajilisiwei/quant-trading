"""券商接口契约.

用 :class:`typing.Protocol` 做 duck typing，不强制继承 ABC。任何"长得像 broker"的对象
都能被传给 ``daily_signal_scan`` 等流程使用，未来对接真实券商 API（华泰 PTrade /
中信 Q-API / 盈透 IB Gateway / 同花顺 EasyTrader 等）只需实现同一组方法。

主要方法：

- ``get_cash()`` 当前可用现金
- ``get_initial_cash()`` 账户初始资金（计算总收益基准）
- ``get_positions(prices)`` 持仓字典（含市值，需要外部传入收盘价）
- ``get_portfolio_value(prices)`` 组合净值 = 现金 + 总市值
- ``get_daily_pnl_pct(prices)`` 当日组合盈亏百分比（依赖 :meth:`take_snapshot`）
- ``get_risk_context(prices)`` 直接拼装为风控需要的 :class:`RiskContext`
- ``submit_order(...)`` 模拟提交并立即按 price 成交
- ``take_snapshot(prices, date)`` 当日净值快照，作为次日盈亏对比基线
- ``release_t1_locks(today)`` A 股 T+1：释放昨日及更早买入的可卖持仓
- ``list_trades(...)`` 历史成交流水

Sprint 18 (P0-0) 升级：补全 ``get_initial_cash`` / ``release_t1_locks``
两个 callers 实际依赖的方法。runtime_checkable 已开启，可用 ``isinstance``
做契约校验。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from risk.types import Position, RiskContext


# ---------------------------------------------------------------------- #
# 值对象
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class Trade:
    """单条成交记录.

    :param qty: 数量。A 股为整数（如 100 股），加密货币为浮点（如 0.0001 BTC）。
        类型 ``float`` 兼容两者；调用方应根据 :attr:`market` / :attr:`currency`
        决定显示精度。

    Sprint 18 P0-4 升级（fee_model_version=2）：
    :param stamp_tax: 印花税（仅 SELL 非 0）；旧 v1 trade 为 0
    :param transfer_fee: 过户费；旧 v1 trade 为 0
    :param slippage_pct: 滑点百分比（BUY 为正 / SELL 为负），signed；旧 v1 为 0
    :param fee_model_version: 1=旧仅佣金；2=印花税+过户费+滑点
    """

    id: int
    code: str
    name: str
    side: str               # "BUY" / "SELL"
    price: float
    qty: float              # A 股 100, 加密 0.0001 都用 float
    commission: float
    cash_delta: float       # 对现金的影响（BUY 为负、SELL 为正）
    note: str
    submitted_at: datetime
    market: str = "ASHARE"  # 默认 A 股，向后兼容
    currency: str = "RMB"   # 计价币
    # Sprint 18 P0-4
    stamp_tax: float = 0.0
    transfer_fee: float = 0.0
    slippage_pct: float = 0.0
    fee_model_version: int = 1


@dataclass(frozen=True)
class AccountSnapshot:
    """单日账户净值快照，用于计算日内盈亏."""

    date: str            # YYYY-MM-DD
    portfolio_value: float
    cash: float
    positions_value: float
    currency: str = "RMB"   # 该快照的计价币


# ---------------------------------------------------------------------- #
# Protocol
# ---------------------------------------------------------------------- #
@runtime_checkable
class BrokerProtocol(Protocol):
    """券商接口契约（同步接口）.

    所有"市值/盈亏"相关方法都需要外部提供 ``prices: dict[code, last_close]``
    —— broker 自己不做行情，由调用方（信号扫描器）从数据层拿当日收盘价传进来。
    """

    # ---- 查询 -------------------------------------------------------- #
    def get_cash(self) -> float: ...

    def get_initial_cash(self) -> float: ...

    def get_positions(self, prices: dict[str, float]) -> dict[str, Position]: ...

    def get_portfolio_value(self, prices: dict[str, float]) -> float: ...

    def get_daily_pnl_pct(self, prices: dict[str, float]) -> float: ...

    def get_risk_context(self, prices: dict[str, float]) -> RiskContext: ...

    def list_trades(self, limit: int = 50) -> list[Trade]: ...

    # ---- 写操作 ------------------------------------------------------ #
    def submit_order(
        self,
        code: str,
        name: str,
        side: str,
        price: float,
        qty: float,
        note: str = "",
        *,
        market: str = "ASHARE",
        currency: str = "RMB",
    ) -> Trade: ...

    def take_snapshot(
        self, prices: dict[str, float], date: str | None = None
    ) -> AccountSnapshot: ...

    def release_t1_locks(self, today: str | None = None) -> int:
        """A 股 T+1：把昨日及更早 BUY 的持仓数量加入 ``available_qty``.

        返回实际释放的持仓只数（仅供日志 / 报表用）。
        """
        ...


__all__ = [
    "Trade",
    "AccountSnapshot",
    "BrokerProtocol",
]
