"""DSL 实时评估器（pandas-based）—— 替代 EOD pipeline 里的 mini-cerebro.

设计动机
========

Sprint 12-13 的 :func:`scripts.eod_pipeline._signals_for_dsl` 每天对每只 code
跑一次 fresh ``bt.Cerebro`` 走完整段历史，**只捕获最后一根 bar 的订单**作为信号。
这种做法在多腿 DSL（金字塔加仓 / 部分平仓）下完全失败：

- 多腿状态（哪些 leg 已加仓 / 当前持仓均价 / 持仓天数）要跨日累积
- mini-cerebro 每天从空仓重新开始，状态不对应真实账户
- 大部分订单会发生在 **中间** bar，不在「今天这根」上
- 结果：5 个 AI 账户跑 16 个月没有任何交易（M1 的实测发现）

新方案
======

直接基于 :mod:`pandas` 计算指标 + 用 **真实账户的持仓 / trades 历史** 推导状态：

- ``legs_filled`` —— 数 broker 里该 code 的 BUY 笔数推导
- ``avg_cost`` / ``total_qty`` —— 直接读 broker.position
- ``holding_days`` —— 用首次 BUY 的日期和今天差算

这样 evaluator 与真实 broker 完全同步，不需额外状态表。

接口
====

>>> result = evaluate_dsl(dsl, df, today, broker_state)
>>> # result.signals 是 list[DSLSignal]，可直接转化为 EOD pipeline 信号
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date as date_t
from datetime import datetime
from typing import Any, Literal

import numpy as np
import pandas as pd

from strategies.dsl.spec import (
    AllOf,
    AnyOf,
    EventPredicate,
    Exit,
    IndicatorPredicate,
    Leg,
    Not,
    Predicate,
    StrategyDSL,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 数据结构
# ---------------------------------------------------------------------- #
@dataclass
class BrokerState:
    """从真实 broker 拉来的「当前 (account, code) 状态」.

    所有字段都是「截止昨日收盘」的快照，evaluator 用这些 + 今日 bar 决策.
    """

    in_position: bool = False
    qty: float = 0.0
    avg_cost: float = 0.0
    holding_days: int = 0
    leg_buy_count: int = 0  # 该 code 已发生的 BUY 笔数（用于推导 legs_filled）
    first_buy_date: str | None = None


@dataclass
class DSLSignal:
    """evaluator 决定要发的一条信号."""

    side: Literal["BUY", "SELL"]
    label: str
    reason: str
    # BUY 时：本笔吃掉总仓位的多少（0~1）—— 调用方按账户 cash 折算实际股数
    size_pct: float | None = None
    # SELL 时：本笔卖掉持仓的多少（0~1）—— 1.0 = 全平
    fraction: float | None = None


@dataclass
class EvalResult:
    """单次评估的产出."""

    signals: list[DSLSignal] = field(default_factory=list)
    debug: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def evaluate_dsl(
    dsl: StrategyDSL,
    df: pd.DataFrame,
    today: date_t,
    state: BrokerState,
) -> EvalResult:
    """单次评估入口.

    :param df: 含 OHLCV 的历史 DataFrame，**最后一行是 today**（含或不含 today 都可，
               函数会自动用 ``df['date'] <= today`` 过滤）
    :param today: 当前评估日
    :param state: 真实 broker 当前 (account, code) 状态
    """

    # 切片到今日（含）—— 当日 23:59:59，确保盘中 5min bar 也被纳入
    if "date" in df.columns:
        cutoff = pd.Timestamp(today) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
        d = df[pd.to_datetime(df["date"]) <= cutoff].reset_index(drop=True)
    else:
        d = df.reset_index(drop=True)

    if len(d) < 2:
        return EvalResult(debug={"skipped": "history < 2 bars"})

    # 提前算所有可能用到的指标列（pandas 一次性，比逐谓词重算快）
    cache = _compute_indicator_cache(d, dsl)

    # 数据不足以填满最大 indicator period 时，结果是 NaN → 信号永远不会触发，
    # 用户却得不到任何提示。在这里检测最大需要 period，发现 < 时记一条 warning
    # 进 debug，evaluator 仍然继续跑（不阻断）。
    needs: set[tuple[str, ...]] = set()
    _walk_predicates_for_indicators(dsl, dsl.params, needs)
    max_period = 0
    for spec in needs:
        for x in spec[1:]:
            try:
                max_period = max(max_period, int(x))
            except (TypeError, ValueError):
                pass
    insufficient = max_period > 0 and len(d) < max_period
    insufficient_msg = (
        f"history({len(d)}) < max_indicator_period({max_period}); 信号可能因 NaN 永不触发"
        if insufficient
        else None
    )
    last_idx = len(d) - 1
    ctx = _Ctx(
        df=d,
        last_idx=last_idx,
        cache=cache,
        params=dict(dsl.params),
        state=state,
    )

    # ── 持仓中：先评估 stop_loss / take_profit / exits ───────────────── #
    if state.in_position:
        if _global_stop_or_tp_hit(dsl, ctx):
            return EvalResult(
                signals=[
                    DSLSignal(
                        side="SELL",
                        fraction=1.0,
                        label="global_sl_or_tp",
                        reason="全局 stop_loss 或 take_profit 触发",
                    )
                ],
                debug={"trigger": "global_stop", **({"warning": insufficient_msg} if insufficient_msg else {})},
            )
        for ex in dsl.exits or []:
            if _eval_predicate(ex.when, ctx):
                frac = float(_resolve(ex.fraction, ctx.params))
                return EvalResult(
                    signals=[
                        DSLSignal(
                            side="SELL",
                            fraction=max(0.0, min(frac, 1.0)),
                            label=ex.label or "exit",
                            reason=f"出场 {ex.label or '-'} 触发",
                        )
                    ],
                    debug={"trigger": "exit", "label": ex.label, **({"warning": insufficient_msg} if insufficient_msg else {})},
                )

    # ── 加仓 / 首仓 ──────────────────────────────────────────────────── #
    legs = list(dsl.entries or [])
    for i, leg in enumerate(legs):
        # 推导 legs_filled[i] —— 用 broker 已发生的 BUY 数推导
        if i < state.leg_buy_count:
            continue  # 已加过这一腿
        # leg-1 (i=0)：必须空仓
        if i == 0 and state.in_position:
            continue
        # leg-2+ (i>=1)：必须已持仓
        if i > 0 and not state.in_position:
            continue
        if not _eval_predicate(leg.when, ctx):
            continue
        size_pct = float(_resolve(leg.size_pct, ctx.params))
        return EvalResult(
            signals=[
                DSLSignal(
                    side="BUY",
                    size_pct=size_pct,
                    label=leg.label or f"leg{i + 1}",
                    reason=f"加仓 {leg.label or f'leg{i + 1}'} 触发（size {size_pct:.0%}）",
                )
            ],
            debug={"trigger": "entry", "leg": i + 1, "label": leg.label, **({"warning": insufficient_msg} if insufficient_msg else {})},
        )

    return EvalResult(debug={"trigger": "none", **({"warning": insufficient_msg} if insufficient_msg else {})})


# ---------------------------------------------------------------------- #
# 求值上下文 + 指标缓存
# ---------------------------------------------------------------------- #
@dataclass
class _Ctx:
    df: pd.DataFrame
    last_idx: int
    cache: dict[str, pd.Series]
    params: dict[str, Any]
    state: BrokerState

    def cur(self, key: str) -> float:
        s = self.cache.get(key)
        if s is None:
            return float("nan")
        v = s.iloc[self.last_idx]
        return float(v) if pd.notna(v) else float("nan")

    def prev(self, key: str, lag: int = 1) -> float:
        s = self.cache.get(key)
        if s is None or self.last_idx < lag:
            return float("nan")
        v = s.iloc[self.last_idx - lag]
        return float(v) if pd.notna(v) else float("nan")


def _compute_indicator_cache(df: pd.DataFrame, dsl: StrategyDSL) -> dict[str, pd.Series]:
    """扫一遍 DSL 把所有需要的指标列预算好，存到 cache（key 与 evaluator 内一致）."""

    cache: dict[str, pd.Series] = {}
    close = df["close"]
    # high/low 缺失时不再静默回退到 close，因为 break_n_day_high 等事件在
    # 这种 fallback 下会得出错误结果。日线/分钟级 parquet 都应有 OHLC。
    if "high" not in df:
        raise ValueError("evaluator: DataFrame 缺少 'high' 列；OHLC 数据不完整")
    if "low" not in df:
        raise ValueError("evaluator: DataFrame 缺少 'low' 列；OHLC 数据不完整")
    high = df["high"]
    low = df["low"]
    volume = df["volume"] if "volume" in df else pd.Series(0, index=df.index)

    cache["close"] = close

    # 收集 DSL 中用到的所有指标 / event 描述符
    needs: set[tuple[str, ...]] = set()
    _walk_predicates_for_indicators(dsl, dsl.params, needs)

    for spec in needs:
        kind = spec[0]
        if kind == "sma":
            period = int(spec[1])
            cache[f"sma_{period}"] = close.rolling(period, min_periods=period).mean()
        elif kind == "ema":
            period = int(spec[1])
            cache[f"ema_{period}"] = close.ewm(span=period, adjust=False).mean()
        elif kind == "rsi":
            period = int(spec[1])
            cache[f"rsi_{period}"] = _rsi(close, period)
        elif kind == "atr":
            period = int(spec[1])
            cache[f"atr_{period}"] = _atr(high, low, close, period)
        elif kind == "bias_ma":
            period = int(spec[1])
            sma = close.rolling(period, min_periods=period).mean()
            cache[f"bias_ma_{period}"] = (close - sma) / sma * 100.0
        elif kind == "bias_ma5":
            sma = close.rolling(5, min_periods=5).mean()
            cache["bias_ma5"] = (close - sma) / sma * 100.0
        elif kind == "macd":
            fast, slow, signal = int(spec[1]), int(spec[2]), int(spec[3])
            macd_line, sig_line, hist = _macd(close, fast, slow, signal)
            cache[f"macd_{fast}_{slow}_{signal}"] = macd_line
            cache[f"macd_signal_{fast}_{slow}_{signal}"] = sig_line
            cache[f"macd_hist_{fast}_{slow}_{signal}"] = hist
        elif kind == "bollinger":
            period = int(spec[1])
            mid = close.rolling(period, min_periods=period).mean()
            std = close.rolling(period, min_periods=period).std()
            cache[f"boll_upper_{period}"] = mid + 2 * std
            cache[f"boll_lower_{period}"] = mid - 2 * std
        elif kind == "n_day_high":
            period = int(spec[1])
            cache[f"high_{period}"] = high.rolling(period, min_periods=period).max()
        elif kind == "n_day_low":
            period = int(spec[1])
            cache[f"low_{period}"] = low.rolling(period, min_periods=period).min()
        elif kind == "volume_ratio":
            period = int(spec[1])
            cache[f"vol_avg_{period}"] = volume.rolling(period, min_periods=period).mean()
            cache[f"volume_ratio_{period}"] = volume / cache[f"vol_avg_{period}"].replace(0, np.nan)
        elif kind == "ma_pair":
            # 用于 ma_golden_cross / ma_death_cross —— 默认 5 / 20
            cache["sma_5"] = close.rolling(5, min_periods=5).mean()
            cache["sma_20"] = close.rolling(20, min_periods=20).mean()
        elif kind == "vol_avg5":
            cache["vol_avg5"] = volume.rolling(5, min_periods=5).mean()
            cache["volume"] = volume

    return cache


def _walk_predicates_for_indicators(
    dsl: StrategyDSL,
    params: dict[str, Any],
    needs: set[tuple[str, ...]],
) -> None:
    """递归把 DSL 里所有需要的指标参数收集到 ``needs``."""

    for leg in dsl.entries or []:
        _walk_pred(leg.when, params, needs)
    for ex in dsl.exits or []:
        _walk_pred(ex.when, params, needs)


def _walk_pred(p: Predicate, params: dict[str, Any], needs: set[tuple[str, ...]]) -> None:
    if isinstance(p, AllOf):
        for q in p.all_of:
            _walk_pred(q, params, needs)
        return
    if isinstance(p, AnyOf):
        for q in p.any_of:
            _walk_pred(q, params, needs)
        return
    if isinstance(p, Not):
        _walk_pred(p.not_of, params, needs)
        return
    if isinstance(p, IndicatorPredicate):
        ind = p.indicator
        if ind == "sma":
            needs.add(("sma", _resolve_int(p.period or 14, params)))
        elif ind == "ema":
            needs.add(("ema", _resolve_int(p.period or 14, params)))
        elif ind == "rsi":
            needs.add(("rsi", _resolve_int(p.period or 14, params)))
        elif ind == "atr":
            needs.add(("atr", _resolve_int(p.period or 14, params)))
        elif ind == "bias_ma":
            needs.add(("bias_ma", _resolve_int(p.period or 20, params)))
        elif ind == "bias_ma5":
            needs.add(("bias_ma5",))
        elif ind == "macd":
            f = _resolve_int(p.fast or 12, params)
            s = _resolve_int(p.slow or 26, params)
            sig = _resolve_int(p.signal or 9, params)
            needs.add(("macd", f, s, sig))
        elif ind in ("bollinger_upper", "bollinger_lower"):
            needs.add(("bollinger", _resolve_int(p.period or 20, params)))
        elif ind == "n_day_high":
            needs.add(("n_day_high", _resolve_int(p.period or 20, params)))
        elif ind == "n_day_low":
            needs.add(("n_day_low", _resolve_int(p.period or 20, params)))
        elif ind == "volume_ratio":
            needs.add(("volume_ratio", _resolve_int(p.period or 5, params)))
        return
    if isinstance(p, EventPredicate):
        ev = p.event
        if ev in ("macd_golden_cross", "macd_death_cross"):
            needs.add(("macd", 12, 26, 9))
        elif ev in ("ma_golden_cross", "ma_death_cross"):
            needs.add(("ma_pair",))
        elif ev in ("break_n_day_high", "break_n_day_low"):
            d = _resolve_int(p.days or 20, params)
            needs.add(("n_day_high", d))
            needs.add(("n_day_low", d))
        elif ev in ("shrink_volume_pullback", "heavy_volume_breakout"):
            needs.add(("vol_avg5",))


# ---------------------------------------------------------------------- #
# 谓词求值
# ---------------------------------------------------------------------- #
def _eval_predicate(p: Predicate, ctx: _Ctx) -> bool:
    if isinstance(p, AllOf):
        return all(_eval_predicate(q, ctx) for q in p.all_of)
    if isinstance(p, AnyOf):
        return any(_eval_predicate(q, ctx) for q in p.any_of)
    if isinstance(p, Not):
        return not _eval_predicate(p.not_of, ctx)
    if isinstance(p, IndicatorPredicate):
        return _eval_indicator(p, ctx)
    if isinstance(p, EventPredicate):
        return _eval_event(p, ctx)
    return False


def _eval_indicator(p: IndicatorPredicate, ctx: _Ctx) -> bool:
    ind = p.indicator
    period = _resolve_int(p.period or 14, ctx.params)
    target = float(_resolve(p.value, ctx.params))

    if ind == "sma":
        cur = ctx.cur(f"sma_{period}")
    elif ind == "ema":
        cur = ctx.cur(f"ema_{period}")
    elif ind == "rsi":
        cur = ctx.cur(f"rsi_{period}")
    elif ind == "atr":
        cur = ctx.cur(f"atr_{period}")
    elif ind == "bias_ma":
        cur = ctx.cur(f"bias_ma_{period}")
    elif ind == "bias_ma5":
        cur = ctx.cur("bias_ma5")
    elif ind == "bollinger_upper":
        cur = ctx.cur(f"boll_upper_{period}")
    elif ind == "bollinger_lower":
        cur = ctx.cur(f"boll_lower_{period}")
    elif ind == "n_day_high":
        cur = ctx.cur(f"high_{period}")
    elif ind == "n_day_low":
        cur = ctx.cur(f"low_{period}")
    elif ind == "volume_ratio":
        cur = ctx.cur(f"volume_ratio_{period}")
    elif ind == "macd":
        f = _resolve_int(p.fast or 12, ctx.params)
        s = _resolve_int(p.slow or 26, ctx.params)
        sig = _resolve_int(p.signal or 9, ctx.params)
        cur = ctx.cur(f"macd_{f}_{s}_{sig}")
    else:
        return False

    if not np.isfinite(cur):
        return False

    op = p.op
    if op == "<":
        return cur < target
    if op == ">":
        return cur > target
    if op == "<=":
        return cur <= target
    if op == ">=":
        return cur >= target
    if op == "==":
        return cur == target
    if op == "!=":
        return cur != target
    if op == "crosses_above":
        prev_v = ctx.prev(_indicator_cache_key(p, ctx.params))
        return prev_v <= target < cur
    if op == "crosses_below":
        prev_v = ctx.prev(_indicator_cache_key(p, ctx.params))
        return prev_v >= target > cur
    return False


def _indicator_cache_key(p: IndicatorPredicate, params: dict[str, Any]) -> str:
    """缓存 key 反查（仅供 crosses 用）."""
    ind = p.indicator
    if ind == "macd":
        f = _resolve_int(p.fast or 12, params)
        s = _resolve_int(p.slow or 26, params)
        sig = _resolve_int(p.signal or 9, params)
        return f"macd_{f}_{s}_{sig}"
    if ind == "bias_ma5":
        return "bias_ma5"
    period = _resolve_int(p.period or 14, params)
    if ind == "bollinger_upper":
        return f"boll_upper_{period}"
    if ind == "bollinger_lower":
        return f"boll_lower_{period}"
    if ind in ("n_day_high",):
        return f"high_{period}"
    if ind in ("n_day_low",):
        return f"low_{period}"
    return f"{ind}_{period}"


def _eval_event(p: EventPredicate, ctx: _Ctx) -> bool:
    name = p.event

    if name == "macd_golden_cross":
        cur_macd = ctx.cur("macd_12_26_9")
        cur_sig = ctx.cur("macd_signal_12_26_9")
        prev_macd = ctx.prev("macd_12_26_9")
        prev_sig = ctx.prev("macd_signal_12_26_9")
        return cur_macd > cur_sig and prev_macd <= prev_sig
    if name == "macd_death_cross":
        cur_macd = ctx.cur("macd_12_26_9")
        cur_sig = ctx.cur("macd_signal_12_26_9")
        prev_macd = ctx.prev("macd_12_26_9")
        prev_sig = ctx.prev("macd_signal_12_26_9")
        return cur_macd < cur_sig and prev_macd >= prev_sig
    if name == "ma_golden_cross":
        cur_f = ctx.cur("sma_5")
        cur_s = ctx.cur("sma_20")
        prev_f = ctx.prev("sma_5")
        prev_s = ctx.prev("sma_20")
        return cur_f > cur_s and prev_f <= prev_s
    if name == "ma_death_cross":
        cur_f = ctx.cur("sma_5")
        cur_s = ctx.cur("sma_20")
        prev_f = ctx.prev("sma_5")
        prev_s = ctx.prev("sma_20")
        return cur_f < cur_s and prev_f >= prev_s
    if name == "break_n_day_high":
        days = _resolve_int(p.days or 20, ctx.params)
        cur_close = ctx.cur("close")
        prev_high = ctx.prev(f"high_{days}")
        return cur_close > prev_high
    if name == "break_n_day_low":
        days = _resolve_int(p.days or 20, ctx.params)
        cur_close = ctx.cur("close")
        prev_low = ctx.prev(f"low_{days}")
        return cur_close < prev_low
    if name == "max_holding_reached":
        days = _resolve_int(p.days or 10, ctx.params)
        return ctx.state.holding_days >= days
    if name == "heavy_volume_breakout":
        ratio = float(ctx.df["volume"].iloc[ctx.last_idx]) / max(ctx.cur("vol_avg5"), 1e-9)
        cur_close = ctx.cur("close")
        prev_close = ctx.prev("close")
        return ratio >= 1.5 and cur_close > prev_close
    if name == "shrink_volume_pullback":
        ratio = float(ctx.df["volume"].iloc[ctx.last_idx]) / max(ctx.cur("vol_avg5"), 1e-9)
        cur_close = ctx.cur("close")
        prev_close = ctx.prev("close")
        return ratio <= 0.7 and cur_close < prev_close
    # Sprint 13 累计型事件
    if name == "drawdown_from_avg_cost_pct":
        if not ctx.state.in_position or ctx.state.avg_cost <= 0:
            return False
        cur_close = ctx.cur("close")
        ratio = (cur_close - ctx.state.avg_cost) / ctx.state.avg_cost
        target = float(_resolve(p.threshold, ctx.params))
        return _compare(ratio, p.op or "<=", target)
    if name == "total_pnl_pct":
        if not ctx.state.in_position or ctx.state.avg_cost <= 0:
            return False
        cur_close = ctx.cur("close")
        ratio = (cur_close - ctx.state.avg_cost) / ctx.state.avg_cost
        target = float(_resolve(p.threshold, ctx.params))
        return _compare(ratio, p.op or ">=", target)
    if name == "nth_leg_filled":
        leg_idx = _resolve_int(p.leg or 1, ctx.params) - 1
        return 0 <= leg_idx < ctx.state.leg_buy_count
    return False


def _compare(left: float, op: str, right: float) -> bool:
    if op == "<":
        return left < right
    if op == ">":
        return left > right
    if op == "<=":
        return left <= right
    if op == ">=":
        return left >= right
    if op == "==":
        return left == right
    if op == "!=":
        return left != right
    return False


# ---------------------------------------------------------------------- #
# Stop loss / take profit
# ---------------------------------------------------------------------- #
def _global_stop_or_tp_hit(dsl: StrategyDSL, ctx: _Ctx) -> bool:
    """与 backtrader 编译器 :func:`_stop_hit` 等价的逻辑（基于 avg_cost）."""

    avg_cost = ctx.state.avg_cost
    if avg_cost <= 0:
        return False
    cur_close = ctx.cur("close")
    if not np.isfinite(cur_close):
        return False

    sl = dsl.stop_loss
    if sl.type == "pct" and sl.pct is not None:
        pct = float(_resolve(sl.pct, ctx.params))
        if cur_close <= avg_cost * (1 - abs(pct)):
            return True
    elif sl.type == "atr" and sl.multiplier is not None:
        atr = ctx.cur("atr_14")
        if np.isfinite(atr):
            mult = float(_resolve(sl.multiplier, ctx.params))
            if cur_close <= avg_cost - atr * mult:
                return True

    tp = dsl.take_profit
    if tp.type == "pct" and tp.pct is not None:
        pct = float(_resolve(tp.pct, ctx.params))
        if cur_close >= avg_cost * (1 + abs(pct)):
            return True
    elif tp.type == "atr" and tp.multiplier is not None:
        atr = ctx.cur("atr_14")
        if np.isfinite(atr):
            mult = float(_resolve(tp.multiplier, ctx.params))
            if cur_close >= avg_cost + atr * mult:
                return True

    return False


# ---------------------------------------------------------------------- #
# pandas 指标实现
# ---------------------------------------------------------------------- #
def _rsi(close: pd.Series, period: int) -> pd.Series:
    """Wilder 平滑 RSI（与 backtrader 默认一致）."""

    delta = close.diff()
    up = delta.clip(lower=0)
    down = -delta.clip(upper=0)
    # Wilder = EMA with alpha=1/period
    roll_up = up.ewm(alpha=1.0 / period, adjust=False).mean()
    roll_down = down.ewm(alpha=1.0 / period, adjust=False).mean()
    rs = roll_up / roll_down.replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def _atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            (high - low).abs(),
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()


def _macd(
    close: pd.Series, fast: int, slow: int, signal: int
) -> tuple[pd.Series, pd.Series, pd.Series]:
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


# ---------------------------------------------------------------------- #
# 工具
# ---------------------------------------------------------------------- #
def _resolve(value: Any, params: dict[str, Any]) -> Any:
    if isinstance(value, str) and value.startswith("$"):
        key = value[1:]
        if key not in params:
            raise ValueError(f"DSL 引用了未定义参数 ${key}")
        return params[key]
    return value


def _resolve_int(value: Any, params: dict[str, Any]) -> int:
    return int(_resolve(value, params))


# ---------------------------------------------------------------------- #
# Broker state 推导（从真实 broker 拉）
# ---------------------------------------------------------------------- #
def derive_broker_state(
    broker: Any,
    code: str,
    today: date_t,
) -> BrokerState:
    """从真实 PaperBroker 推导 (account, code) 当前状态.

    - ``in_position`` / ``qty`` / ``avg_cost`` —— 来自 ``broker.get_positions({})``
    - ``leg_buy_count`` —— 数 ``broker.list_trades(code, side='BUY', after=first_buy)``
    - ``holding_days`` —— ``today - first_buy_date``
    - ``first_buy_date`` —— 该 code 当前持仓周期内第一笔 BUY 的日期
                              （上一次清仓后的 BUY 才算）
    """

    state = BrokerState()
    try:
        positions = broker.get_positions({})
    except Exception:  # noqa: BLE001
        return state

    pos = positions.get(code)
    if pos and pos.qty > 0:
        state.in_position = True
        state.qty = float(pos.qty)
        state.avg_cost = float(pos.cost)

    # 从 trades 历史推导 leg_buy_count + first_buy_date（**当前持仓周期**）
    try:
        trades = broker.list_trades(limit=500)
    except Exception:  # noqa: BLE001
        return state

    # 按时间正序遍历，找最近一次「清仓后的第一笔 BUY」
    code_trades = [t for t in trades if getattr(t, "code", None) == code]
    code_trades.sort(key=lambda t: str(getattr(t, "filled_at", "") or getattr(t, "ts", "") or ""))

    # 若已清仓，state.in_position=False，下面跳过
    if not state.in_position:
        return state

    # 反向找最近一次「清仓事件」之后的 BUYs
    cycle_buys: list[Any] = []
    cur_qty = 0.0
    for t in code_trades:
        side = getattr(t, "side", "") or ""
        qty = float(getattr(t, "qty", 0) or 0)
        if side == "BUY":
            if cur_qty <= 0:
                cycle_buys = []  # 新一轮
            cycle_buys.append(t)
            cur_qty += qty
        elif side == "SELL":
            cur_qty -= qty
            if cur_qty <= 0:
                cycle_buys = []
                cur_qty = 0.0

    state.leg_buy_count = len(cycle_buys)
    if cycle_buys:
        first_buy = cycle_buys[0]
        d = getattr(first_buy, "filled_at", None) or getattr(first_buy, "ts", None)
        if d:
            state.first_buy_date = str(d)[:10]
            try:
                first_d = datetime.fromisoformat(state.first_buy_date).date()
                state.holding_days = max(0, (today - first_d).days)
            except ValueError:
                pass

    return state
