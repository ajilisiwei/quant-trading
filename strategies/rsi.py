"""RSI 超买超卖策略.

补足"震荡市"短板（双均线擅长趋势市，均值回归适合震荡区间，RSI 适合
轻微震荡 + 短期超买/超卖反转）。

逻辑：

- RSI 跌破 ``oversold`` 阈值（默认 30）→ 视为超卖反弹机会，BUY
- RSI 涨破 ``overbought`` 阈值（默认 70）→ 视为超买回落，SELL 持仓

A 股仅做多、不做空、不加仓。
"""

from __future__ import annotations

import logging

import backtrader as bt

logger = logging.getLogger(__name__)


class RsiReversal(bt.Strategy):
    """RSI 超买超卖反转策略.

    参数：

    - ``period``: RSI 周期，默认 14
    - ``oversold``: 超卖阈值，默认 30（跌破即 BUY）
    - ``overbought``: 超买阈值，默认 70（涨破即 SELL）
    - ``stake``: 每次买入手数（A 股以股为单位），默认 100 股
    - ``log_enabled``: 是否打印交易日志，默认 True
    """

    params = (
        ("period", 14),
        ("oversold", 30.0),
        ("overbought", 70.0),
        ("stake", 100),
        ("log_enabled", True),
    )

    def __init__(self) -> None:
        if self.p.oversold >= self.p.overbought:
            raise ValueError(
                f"oversold ({self.p.oversold}) 必须 < overbought ({self.p.overbought})"
            )
        self.rsi = bt.indicators.RSI_SMA(self.data.close, period=self.p.period)
        self._pending_order: bt.Order | None = None
        self._entry_price: float | None = None

    def _log(self, msg: str) -> None:
        if not self.p.log_enabled:
            return
        dt = self.data.datetime.date(0).isoformat()
        logger.info("[RsiReversal %s] %s", dt, msg)

    def notify_order(self, order: bt.Order) -> None:
        if order.status in (order.Submitted, order.Accepted):
            return
        if order.status == order.Completed:
            if order.isbuy():
                self._entry_price = float(order.executed.price)
                self._log(
                    f"BUY  执行 价格={order.executed.price:.2f} "
                    f"数量={order.executed.size} 手续费={order.executed.comm:.2f}"
                )
            elif order.issell():
                pnl = (
                    (order.executed.price - (self._entry_price or 0.0))
                    * abs(order.executed.size)
                )
                self._log(
                    f"SELL 执行 价格={order.executed.price:.2f} "
                    f"数量={order.executed.size} 手续费={order.executed.comm:.2f} "
                    f"本笔毛盈亏={pnl:.2f}"
                )
                self._entry_price = None
        elif order.status in (order.Canceled, order.Margin, order.Rejected):
            self._log(f"订单异常: status={order.getstatusname()}")
        self._pending_order = None

    def notify_trade(self, trade: bt.Trade) -> None:
        if not trade.isclosed:
            return
        self._log(
            f"TRADE 完成 毛利={trade.pnl:.2f} 净利={trade.pnlcomm:.2f} "
            f"持仓bar数={trade.barlen}"
        )

    def next(self) -> None:
        if self._pending_order is not None:
            return
        rsi_now = float(self.rsi[0])
        if not self.position:
            if rsi_now < self.p.oversold:
                self._log(
                    f"超卖信号 close={self.data.close[0]:.2f} RSI={rsi_now:.2f} "
                    f"< {self.p.oversold} -> BUY {self.p.stake}"
                )
                self._pending_order = self.buy(size=self.p.stake)
        else:
            if rsi_now > self.p.overbought:
                self._log(
                    f"超买信号 close={self.data.close[0]:.2f} RSI={rsi_now:.2f} "
                    f"> {self.p.overbought} -> SELL {self.position.size}"
                )
                self._pending_order = self.close()
