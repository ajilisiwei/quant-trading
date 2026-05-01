"""唐奇安通道（Donchian Channel）突破策略.

经典 turtle 系交易思路：

- 当收盘价创出 ``entry_period`` 日新高（且当前未持仓） → BUY 突破
- 当收盘价跌破 ``exit_period`` 日新低（已持仓） → SELL 止盈/止损

A 股仅做多、不加仓。
"""

from __future__ import annotations

import logging

import backtrader as bt

logger = logging.getLogger(__name__)


class _DonchianHigh(bt.Indicator):
    """N 日最高价（不含当前 bar）。"""

    lines = ("level",)
    params = (("period", 20),)

    def __init__(self) -> None:
        # Highest of period bars, shift by 1 so current bar 比较时不含自身
        self.lines.level = bt.indicators.Highest(self.data.high(-1), period=self.p.period)


class _DonchianLow(bt.Indicator):
    """N 日最低价（不含当前 bar）。"""

    lines = ("level",)
    params = (("period", 10),)

    def __init__(self) -> None:
        self.lines.level = bt.indicators.Lowest(self.data.low(-1), period=self.p.period)


class DonchianBreakout(bt.Strategy):
    """唐奇安通道突破策略.

    参数：

    - ``entry_period``: 入场窗口（默认 20 日新高）
    - ``exit_period``: 出场窗口（默认 10 日新低）
    - ``stake``: 每次买入股数
    - ``log_enabled``: 是否打印交易日志
    """

    params = (
        ("entry_period", 20),
        ("exit_period", 10),
        ("stake", 100),
        ("log_enabled", True),
    )

    def __init__(self) -> None:
        self.high_band = _DonchianHigh(self.data, period=self.p.entry_period)
        self.low_band = _DonchianLow(self.data, period=self.p.exit_period)
        self._pending_order: bt.Order | None = None
        self._entry_price: float | None = None

    def _log(self, msg: str) -> None:
        if not self.p.log_enabled:
            return
        dt = self.data.datetime.date(0).isoformat()
        logger.info("[Donchian %s] %s", dt, msg)

    def notify_order(self, order: bt.Order) -> None:
        if order.status in (order.Submitted, order.Accepted):
            return
        if order.status == order.Completed:
            if order.isbuy():
                self._entry_price = float(order.executed.price)
                self._log(
                    f"BUY 突破 价格={order.executed.price:.2f} 数量={order.executed.size}"
                )
            elif order.issell():
                pnl = (
                    (order.executed.price - (self._entry_price or 0.0))
                    * abs(order.executed.size)
                )
                self._log(
                    f"SELL 跌破 价格={order.executed.price:.2f} 毛盈亏={pnl:.2f}"
                )
                self._entry_price = None
        elif order.status in (order.Canceled, order.Margin, order.Rejected):
            self._log(f"订单异常: status={order.getstatusname()}")
        self._pending_order = None

    def next(self) -> None:
        if self._pending_order is not None:
            return
        # 等到指标稳定（有效 highest/lowest 数据）
        if len(self.data) < max(self.p.entry_period, self.p.exit_period) + 1:
            return

        close = float(self.data.close[0])
        high_lvl = float(self.high_band.level[0])
        low_lvl = float(self.low_band.level[0])

        if not self.position:
            # 收盘价创新高 → 突破买入
            if close > high_lvl:
                self._log(
                    f"突破上轨 close={close:.2f} entry_high={high_lvl:.2f} "
                    f"-> BUY {self.p.stake}"
                )
                self._pending_order = self.buy(size=self.p.stake)
        else:
            # 收盘价跌破下轨 → 出场
            if close < low_lvl:
                self._log(
                    f"跌破下轨 close={close:.2f} exit_low={low_lvl:.2f} "
                    f"-> SELL {self.position.size}"
                )
                self._pending_order = self.close()
