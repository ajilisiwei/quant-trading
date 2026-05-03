"""DSL build 后的快速健康检查 —— promote 之前提醒用户检视.

设计理念：
- LLM 经常输出语法合法但语义荒诞的 DSL（如 max_holding=1 把策略降级为日内反弹）
- 编译能过 → 不抛异常，但跑出来的回测结果应该让我们能识别
- 在 watchlist 第一只标的上跑一段历史，统计胜率 / 持仓天数 / 交易频次
- 任何指标越界 → 在 ``BuildResult.warnings`` 里挂提醒，不阻断 promote

入口：:func:`run_dry_run`
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

from strategies.dsl.compiler import compile_dsl
from strategies.dsl.spec import StrategyDSL

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 阈值（命中即挂 warning）
# ---------------------------------------------------------------------- #
TRADES_PER_DAY_HIGH = 0.5      # 平均每两天交易一笔以上
AVG_HOLDING_DAYS_LOW = 2.0     # 持仓不到 2 天 → 疑似日内反弹
WIN_RATE_LOW = 0.30            # 胜率 < 30%
MAX_DRAWDOWN_HIGH = 0.30       # 回撤 > 30%
MIN_TRADES_FOR_STATS = 3       # 交易次数 < 3 时统计不可靠


@dataclass
class DryRunResult:
    sample_code: str
    sample_name: str
    start_date: str
    end_date: str
    total_trades: int = 0
    win_rate: float | None = None
    avg_holding_days: float | None = None
    total_return_pct: float | None = None
    max_drawdown_pct: float | None = None
    trades_per_day: float | None = None
    trading_days: int = 0
    error: str | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_code": self.sample_code,
            "sample_name": self.sample_name,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "total_trades": self.total_trades,
            "win_rate": self.win_rate,
            "avg_holding_days": self.avg_holding_days,
            "total_return_pct": self.total_return_pct,
            "max_drawdown_pct": self.max_drawdown_pct,
            "trades_per_day": self.trades_per_day,
            "trading_days": self.trading_days,
            "error": self.error,
            "warnings": list(self.warnings),
        }


def run_dry_run(
    dsl: StrategyDSL,
    *,
    sample_code: str | None = None,
    lookback_days: int = 180,
    initial_cash: float = 100_000,
) -> DryRunResult:
    """对 DSL 跑一次 mini-backtest，返回健康检查结果."""

    if sample_code is None:
        sample_code, sample_name = _pick_sample_from_watchlist()
    else:
        sample_name = ""

    end = _today()
    start = end - timedelta(days=lookback_days)
    result = DryRunResult(
        sample_code=sample_code,
        sample_name=sample_name,
        start_date=start.isoformat(),
        end_date=end.isoformat(),
    )

    try:
        result = _execute(dsl, result, initial_cash=initial_cash)
    except Exception as exc:  # noqa: BLE001
        logger.warning("dry-run 执行失败 (%s × %s): %s", dsl.name, sample_code, exc)
        result.error = f"dry-run 失败：{exc}"
        result.warnings.append(f"dry-run 未完成：{exc}")
        return result

    _evaluate_warnings(result)
    return result


# ---------------------------------------------------------------------- #
# 实际跑回测（直接走 backtrader，不经 API 路由层）
# ---------------------------------------------------------------------- #
def _execute(
    dsl: StrategyDSL,
    result: DryRunResult,
    *,
    initial_cash: float,
) -> DryRunResult:
    import backtrader as bt

    from data.storage import get_stock_path, load_dataframe, stock_data_exists

    if not stock_data_exists(result.sample_code):
        result.error = f"样本 {result.sample_code} 数据不存在 —— 先在行情页拉一下"
        return result

    df = load_dataframe(get_stock_path(result.sample_code))
    df = df[df["date"] >= result.start_date]
    df = df[df["date"] <= result.end_date]
    if len(df) < 30:
        result.error = f"样本数据不足 30 行（{len(df)}），跳过 dry-run"
        return result

    df = df.copy()
    df.set_index("date", inplace=True)
    result.trading_days = len(df)

    # 编译 + 跑
    klass = compile_dsl(dsl)
    fills: list[tuple[str, str, float, int]] = []  # (date, side, price, qty)

    import backtrader.utils.date as bt_dt

    class _DryRunStrat(klass):  # type: ignore[misc, valid-type]
        def notify_order(self, order: Any) -> None:
            super().notify_order(order)
            if order.status == order.Completed:
                # backtrader 的 executed.dt 是 ordinal float；转 ISO 日期
                try:
                    iso = bt_dt.num2date(float(order.executed.dt)).date().isoformat()
                except Exception:  # noqa: BLE001
                    iso = str(order.executed.dt)
                fills.append(
                    (
                        iso,
                        "BUY" if order.isbuy() else "SELL",
                        float(order.executed.price),
                        int(abs(order.executed.size)),
                    )
                )

    cerebro = bt.Cerebro(stdstats=False, runonce=True)
    cerebro.adddata(bt.feeds.PandasData(dataname=df, datetime=None))
    cerebro.broker.setcash(initial_cash)
    cerebro.broker.setcommission(commission=0.00025)
    cerebro.addstrategy(_DryRunStrat)
    cerebro.run()
    final_value = float(cerebro.broker.getvalue())

    # 统计
    trades, holding_days, wins = _stat_trades(fills)
    result.total_trades = trades
    if trades > 0:
        result.win_rate = wins / trades if trades else None
        result.avg_holding_days = (
            sum(holding_days) / len(holding_days) if holding_days else None
        )
    result.total_return_pct = (final_value - initial_cash) / initial_cash * 100.0
    result.trades_per_day = (
        trades / result.trading_days if result.trading_days else None
    )
    result.max_drawdown_pct = _approx_max_drawdown(fills, initial_cash)
    return result


def _stat_trades(fills: list[tuple[str, str, float, int]]) -> tuple[int, list[int], int]:
    """从 fill 列表里推算 (完整交易笔数, 各笔持仓天数列表, 胜笔数).

    简化：BUY 入场 → 下一次 SELL 出场算一笔（部分平仓也算）。
    持仓天数按 fill 日期差。胜判定：SELL 价 > 上一次 BUY 平均价。
    """

    trades = 0
    wins = 0
    holding_days: list[int] = []
    last_buy_date: str | None = None
    last_buy_price: float | None = None
    for d, side, px, _qty in fills:
        if side == "BUY":
            if last_buy_date is None:
                last_buy_date = d
                last_buy_price = px
        elif side == "SELL" and last_buy_date is not None:
            trades += 1
            if last_buy_price is not None and px > last_buy_price:
                wins += 1
            try:
                from datetime import date as _date

                d1 = _date.fromisoformat(last_buy_date)
                d2 = _date.fromisoformat(d)
                holding_days.append((d2 - d1).days)
            except ValueError:
                pass
            last_buy_date = None
            last_buy_price = None
    return trades, holding_days, wins


def _approx_max_drawdown(
    fills: list[tuple[str, str, float, int]],
    initial_cash: float,
) -> float | None:
    """近似最大回撤：从 fill 顺序累加 P&L，记录峰值与谷值之间的相对回撤."""

    if not fills:
        return None
    equity = initial_cash
    peak = initial_cash
    max_dd = 0.0
    pos_qty = 0
    pos_cost = 0.0
    for _d, side, px, qty in fills:
        if side == "BUY":
            pos_qty += qty
            pos_cost += qty * px
        else:
            avg = pos_cost / pos_qty if pos_qty else 0.0
            pnl = (px - avg) * qty
            equity += pnl
            pos_qty -= qty
            if pos_qty <= 0:
                pos_qty = 0
                pos_cost = 0.0
            else:
                pos_cost -= qty * avg
            if equity > peak:
                peak = equity
            if peak > 0:
                dd = (peak - equity) / peak
                if dd > max_dd:
                    max_dd = dd
    return max_dd * 100.0 if max_dd > 0 else 0.0


# ---------------------------------------------------------------------- #
# 警告判定
# ---------------------------------------------------------------------- #
def _evaluate_warnings(result: DryRunResult) -> None:
    if result.error:
        return  # 已经有错误信息

    if result.total_trades == 0:
        result.warnings.append("dry-run 期间未触发任何交易；建议放宽入场条件或延长 lookback")
        return

    if result.total_trades < MIN_TRADES_FOR_STATS:
        result.warnings.append(
            f"交易笔数过少（{result.total_trades}），统计不可靠；"
            "建议人工 review 后再 promote"
        )

    if (
        result.trades_per_day is not None
        and result.trades_per_day > TRADES_PER_DAY_HIGH
    ):
        result.warnings.append(
            f"⚠ 交易频次过高（{result.trades_per_day:.2f} 笔 / 天）"
            "—— 入场条件过松或 max_holding 太短，可能是日内反弹陷阱"
        )

    if (
        result.avg_holding_days is not None
        and result.avg_holding_days < AVG_HOLDING_DAYS_LOW
    ):
        result.warnings.append(
            f"⚠ 平均持仓时间过短（{result.avg_holding_days:.1f} 天）"
            "—— 多数策略持仓 5+ 天才合理，请检查 exit 规则"
        )

    if (
        result.win_rate is not None
        and result.win_rate < WIN_RATE_LOW
        and result.total_trades >= MIN_TRADES_FOR_STATS
    ):
        result.warnings.append(
            f"⚠ 胜率偏低（{result.win_rate * 100:.1f}%）—— 建议复核入场条件 / 止盈位"
        )

    if (
        result.max_drawdown_pct is not None
        and result.max_drawdown_pct > MAX_DRAWDOWN_HIGH * 100
    ):
        result.warnings.append(
            f"⚠ 回撤过深（{result.max_drawdown_pct:.1f}%）—— 建议加 stop_loss 或紧凑 take_profit"
        )


# ---------------------------------------------------------------------- #
# 辅助
# ---------------------------------------------------------------------- #
def _today() -> date:
    from utils.clock import today as _t

    return _t()


def _pick_sample_from_watchlist() -> tuple[str, str]:
    """从 config.yaml watchlist 取第一只可用 code (有缓存数据)."""

    from data.storage import stock_data_exists

    cfg_path = Path("config/config.yaml")
    if cfg_path.exists():
        cfg = yaml.safe_load(cfg_path.read_text("utf-8")) or {}
        wl = (cfg.get("portfolio") or {}).get("watchlist") or []
        for item in wl:
            code = str(item.get("code") or "")
            if code and stock_data_exists(code):
                return code, str(item.get("name") or "")
    # fallback：常见的招商银行
    return "600036", "招商银行"
