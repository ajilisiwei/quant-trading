"""布林带均值回归策略.

利用布林带的均值回归特性：

- 收盘价跌破下轨 → 价格相对中枢偏离过大，做多博反弹
- 收盘价回到中轨或触及上轨 → 离场获利

A 股仅做多、不加仓。
"""

from __future__ import annotations

import logging

import backtrader as bt

logger = logging.getLogger(__name__)


class MeanReversion(bt.Strategy):
    """基于布林带的均值回归策略.

    参数：

    - ``period``: 布林带均线周期，默认 20
    - ``devfactor``: 标准差倍数，默认 2.0
    - ``stake``: 每次买入股数，默认 100
    - ``log_enabled``: 是否打印交易日志，默认 True
    """

    params = (
        ("period", 20),
        ("devfactor", 2.0),
        ("stake", 100),
        ("log_enabled", True),
    )

    def __init__(self) -> None:
        self.bbands = bt.indicators.BollingerBands(
            self.data.close,
            period=self.p.period,
            devfactor=self.p.devfactor,
        )

        self._pending_order: bt.Order | None = None
        self._entry_price: float | None = None

    # ------------------------------------------------------------------ #
    # 工具
    # ------------------------------------------------------------------ #
    def _log(self, msg: str) -> None:
        if not self.p.log_enabled:
            return
        dt = self.data.datetime.date(0).isoformat()
        logger.info("[MeanReversion %s] %s", dt, msg)

    # ------------------------------------------------------------------ #
    # 事件回调
    # ------------------------------------------------------------------ #
    def notify_order(self, order: bt.Order) -> None:
        if order.status in (order.Submitted, order.Accepted):
            return

        if order.status == order.Completed:
            if order.isbuy():
                self._entry_price = float(order.executed.price)
                self._log(
                    f"BUY  执行 价格={order.executed.price:.2f} "
                    f"数量={order.executed.size} "
                    f"成本={order.executed.value:.2f} "
                    f"手续费={order.executed.comm:.2f}"
                )
            elif order.issell():
                pnl = (
                    (order.executed.price - (self._entry_price or 0.0))
                    * abs(order.executed.size)
                )
                self._log(
                    f"SELL 执行 价格={order.executed.price:.2f} "
                    f"数量={order.executed.size} "
                    f"手续费={order.executed.comm:.2f} "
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
            f"TRADE 完成 毛利={trade.pnl:.2f} "
            f"净利={trade.pnlcomm:.2f} "
            f"持仓bar数={trade.barlen}"
        )

    # ------------------------------------------------------------------ #
    # 策略主循环
    # ------------------------------------------------------------------ #
    def next(self) -> None:
        if self._pending_order is not None:
            return

        close = float(self.data.close[0])
        upper = float(self.bbands.lines.top[0])
        mid = float(self.bbands.lines.mid[0])
        lower = float(self.bbands.lines.bot[0])

        if not self.position:
            # 跌破下轨 → 买入
            if close <= lower:
                self._log(
                    f"触及下轨 close={close:.2f} lower={lower:.2f} -> BUY {self.p.stake}"
                )
                self._pending_order = self.buy(size=self.p.stake)
        else:
            # 回到中轨上方或触及上轨 → 卖出
            if close >= upper or close >= mid:
                reason = "触及上轨" if close >= upper else "回到中轨"
                self._log(
                    f"{reason} close={close:.2f} mid={mid:.2f} upper={upper:.2f} "
                    f"-> SELL {self.position.size}"
                )
                self._pending_order = self.close()
