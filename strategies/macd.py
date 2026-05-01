"""MACD 策略.

经典 MACD 信号：

- ``MACD`` = EMA(close, fast) − EMA(close, slow)
- ``signal`` = EMA(MACD, signal_period)
- 当 MACD 上穿 signal 且当前 MACD < 0：底部金叉 → BUY
- 当 MACD 下穿 signal：死叉 → SELL（清仓）

A 股仅做多、不加仓。
"""

from __future__ import annotations

import logging

import backtrader as bt

logger = logging.getLogger(__name__)


class Macd(bt.Strategy):
    """MACD 双线策略.

    参数：

    - ``fast``: 快速 EMA 周期，默认 12
    - ``slow``: 慢速 EMA 周期，默认 26
    - ``signal``: signal 线 EMA 周期，默认 9
    - ``stake``: 每次买入股数，默认 100
    - ``require_below_zero``: 仅在 MACD < 0 时买入（过滤回调反弹）
    - ``log_enabled``: 是否打印交易日志
    """

    params = (
        ("fast", 12),
        ("slow", 26),
        ("signal", 9),
        ("stake", 100),
        ("require_below_zero", True),
        ("log_enabled", True),
    )

    def __init__(self) -> None:
        self.macd = bt.indicators.MACD(
            self.data.close,
            period_me1=self.p.fast,
            period_me2=self.p.slow,
            period_signal=self.p.signal,
        )
        # MACD - signal 的 cross over
        self.crossover = bt.indicators.CrossOver(
            self.macd.macd, self.macd.signal
        )

        self._pending_order: bt.Order | None = None
        self._entry_price: float | None = None

    def _log(self, msg: str) -> None:
        if not self.p.log_enabled:
            return
        dt = self.data.datetime.date(0).isoformat()
        logger.info("[Macd %s] %s", dt, msg)

    def notify_order(self, order: bt.Order) -> None:
        if order.status in (order.Submitted, order.Accepted):
            return
        if order.status == order.Completed:
            if order.isbuy():
                self._entry_price = float(order.executed.price)
                self._log(
                    f"BUY  执行 价格={order.executed.price:.2f} "
                    f"数量={order.executed.size} 成本={order.executed.value:.2f}"
                )
            elif order.issell():
                pnl = (
                    (order.executed.price - (self._entry_price or 0.0))
                    * abs(order.executed.size)
                )
                self._log(
                    f"SELL 执行 价格={order.executed.price:.2f} 毛盈亏={pnl:.2f}"
                )
                self._entry_price = None
        elif order.status in (order.Canceled, order.Margin, order.Rejected):
            self._log(f"订单异常: status={order.getstatusname()}")
        self._pending_order = None

    def next(self) -> None:
        if self._pending_order is not None:
            return

        macd_val = float(self.macd.macd[0])
        if not self.position:
            # 金叉 + (可选) MACD 仍在零轴下方
            if self.crossover > 0 and (
                not self.p.require_below_zero or macd_val < 0
            ):
                self._log(
                    f"金叉 macd={macd_val:.4f} signal={float(self.macd.signal[0]):.4f} "
                    f"-> BUY {self.p.stake}"
                )
                self._pending_order = self.buy(size=self.p.stake)
        else:
            if self.crossover < 0:
                self._log(
                    f"死叉 macd={macd_val:.4f} signal={float(self.macd.signal[0]):.4f} "
                    f"-> SELL {self.position.size}"
                )
                self._pending_order = self.close()
