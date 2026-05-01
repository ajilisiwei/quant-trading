"""双均线交叉策略 (SMA Crossover).

逻辑非常经典：用一快一慢两条简单移动均线判断趋势：

- ``fast`` 上穿 ``slow``（金叉）：买入开多
- ``fast`` 下穿 ``slow``（死叉）：清仓离场

A 股仅做多、不做空、不加仓。
"""

from __future__ import annotations

import logging

import backtrader as bt

logger = logging.getLogger(__name__)


class SmaCross(bt.Strategy):
    """简单的双均线交叉策略.

    参数：

    - ``fast``: 快速均线周期，默认 5 日
    - ``slow``: 慢速均线周期，默认 20 日
    - ``stake``: 每次买入手数（A 股以股为单位），默认 100 股
    - ``log_enabled``: 是否打印交易日志，默认 True
    """

    params = (
        ("fast", 5),
        ("slow", 20),
        ("stake", 100),
        ("log_enabled", True),
    )

    def __init__(self) -> None:
        self.sma_fast = bt.indicators.SMA(self.data.close, period=self.p.fast)
        self.sma_slow = bt.indicators.SMA(self.data.close, period=self.p.slow)
        self.crossover = bt.indicators.CrossOver(self.sma_fast, self.sma_slow)

        # 跟踪在途订单 + 上一次入场价格，便于打印盈亏
        self._pending_order: bt.Order | None = None
        self._entry_price: float | None = None
        self._entry_dt: str | None = None

    # ------------------------------------------------------------------ #
    # 工具
    # ------------------------------------------------------------------ #
    def _log(self, msg: str) -> None:
        if not self.p.log_enabled:
            return
        dt = self.data.datetime.date(0).isoformat()
        logger.info("[SmaCross %s] %s", dt, msg)

    # ------------------------------------------------------------------ #
    # 事件回调
    # ------------------------------------------------------------------ #
    def notify_order(self, order: bt.Order) -> None:
        if order.status in (order.Submitted, order.Accepted):
            return

        if order.status == order.Completed:
            if order.isbuy():
                self._entry_price = float(order.executed.price)
                self._entry_dt = self.data.datetime.date(0).isoformat()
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
                self._entry_dt = None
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
            return  # 等订单完结再决策

        if not self.position:
            if self.crossover > 0:  # 金叉
                self._log(
                    f"金叉信号 close={self.data.close[0]:.2f} "
                    f"fast={self.sma_fast[0]:.2f} slow={self.sma_slow[0]:.2f} "
                    f"-> BUY {self.p.stake}"
                )
                self._pending_order = self.buy(size=self.p.stake)
        else:
            if self.crossover < 0:  # 死叉
                self._log(
                    f"死叉信号 close={self.data.close[0]:.2f} "
                    f"fast={self.sma_fast[0]:.2f} slow={self.sma_slow[0]:.2f} "
                    f"-> SELL {self.position.size}"
                )
                self._pending_order = self.close()
