"""DSL → ``bt.Strategy`` 子类编译器.

**安全约束（关键）**：

- 不使用 ``exec`` / ``eval`` / ``compile``
- 不使用 ``__import__`` / 反射
- 通过 :func:`type()` 动态生成类 + 闭包持有 DSL 树
- 所有 indicator / event 必须命中白名单（spec.py），否则编译期拒绝

入口：

>>> dsl = StrategyDSL(...).model_validate(payload)
>>> StratClass = compile_dsl(dsl)
>>> # StratClass 即可直接 cerebro.addstrategy(StratClass) 使用
"""

from __future__ import annotations

import re
from typing import Any, Callable

import backtrader as bt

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


class DSLCompileError(Exception):
    """DSL 静态分析阶段拒绝（白名单 / 引用错误等）."""


_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def compile_dsl(dsl: StrategyDSL) -> type[bt.Strategy]:
    """把 :class:`StrategyDSL` 编译为 ``bt.Strategy`` 子类."""

    # 类名加 DSL 内容哈希后缀，避免 "同 name 不同版本" 编译出同名 class
    # → 信号收集 / debug 日志会把它们误认为同一个策略
    import hashlib
    import json as _json
    blob = _json.dumps(dsl.model_dump(), sort_keys=True, default=str).encode()
    short_hash = hashlib.md5(blob).hexdigest()[:8]
    cls_name = f"{_sanitize_class_name(dsl.name)}_{short_hash}"

    # 把 params 拍平成 backtrader 接受的 (name, value) 元组
    params_tuple = tuple((k, v) for k, v in dsl.params.items()) + (
        ("log_enabled", False),
    )

    # 闭包捕获 dsl
    def __init__(self: bt.Strategy) -> None:
        bt.Strategy.__init__(self)  # type: ignore[misc]
        self._dsl = dsl  # type: ignore[attr-defined]
        self._holding_days = 0  # type: ignore[attr-defined]
        # 多腿状态：每腿是否已加仓 + 累计已投入资金（用于持仓均价计算）
        self._leg_filled: list[bool] = [False] * len(dsl.entries or [])  # type: ignore[attr-defined]
        self._total_cost_basis: float = 0.0  # type: ignore[attr-defined]
        self._total_qty: float = 0.0  # type: ignore[attr-defined]
        # 每次 fill 后更新；用于 total_pnl_pct / drawdown 事件
        self._first_buy_price: float | None = None  # type: ignore[attr-defined]
        self._indicator_cache: dict[str, Any] = {}  # type: ignore[attr-defined]
        # 提前实例化所有 indicator（backtrader 要求 __init__ 阶段创建）
        for leg in dsl.entries or []:
            _build_indicators(self, leg.when)
        for ex in dsl.exits or []:
            _build_indicators(self, ex.when)
        # ATR for stop_loss / take_profit
        sl, tp = dsl.stop_loss, dsl.take_profit
        if sl.type == "atr" or tp.type == "atr":
            self._atr = bt.indicators.ATR(self.data, period=14)  # type: ignore[attr-defined]

    def notify_order(self: bt.Strategy, order: Any) -> None:
        # 每次成交更新持仓均价信息（多腿场景必需）
        if order.status != order.Completed:
            return
        if order.isbuy():
            qty = float(order.executed.size)
            price = float(order.executed.price)
            self._total_cost_basis += qty * price  # type: ignore[attr-defined]
            self._total_qty += qty  # type: ignore[attr-defined]
            if self._first_buy_price is None:  # type: ignore[attr-defined]
                self._first_buy_price = price  # type: ignore[attr-defined]
        else:
            sold = abs(float(order.executed.size))
            # 按比例摊销 cost_basis（保持持仓均价稳定）
            if self._total_qty > 0:  # type: ignore[attr-defined]
                avg_cost = self._total_cost_basis / self._total_qty  # type: ignore[attr-defined]
                self._total_cost_basis -= sold * avg_cost  # type: ignore[attr-defined]
                self._total_qty -= sold  # type: ignore[attr-defined]
            if self._total_qty <= 0:  # type: ignore[attr-defined]
                self._total_qty = 0.0  # type: ignore[attr-defined]
                self._total_cost_basis = 0.0  # type: ignore[attr-defined]
                self._first_buy_price = None  # type: ignore[attr-defined]
                self._holding_days = 0  # type: ignore[attr-defined]
                self._leg_filled = [False] * len(dsl.entries or [])  # type: ignore[attr-defined]

    def next(self: bt.Strategy) -> None:
        # 1. 持仓中：按 exits 顺序检查（命中即按 fraction 部分平仓）
        if self.position:
            self._holding_days += 1  # type: ignore[attr-defined]
            # 1a. 全局 stop_loss / take_profit 优先（覆盖所有 exits）
            if _stop_hit(self):
                self.close()
                return
            # 1b. exits 列表
            for ex in dsl.exits or []:
                if _evaluate(self, ex.when):
                    frac = float(_resolve_param(self, ex.fraction))
                    frac = max(0.0, min(frac, 1.0))
                    qty_to_sell = int(self._total_qty * frac)  # type: ignore[attr-defined]
                    qty_to_sell = (qty_to_sell // 100) * 100  # A 股 100 股整数手
                    if qty_to_sell <= 0:
                        continue
                    if qty_to_sell >= int(self._total_qty):  # type: ignore[attr-defined]
                        self.close()
                    else:
                        self.sell(size=qty_to_sell)
                    return  # 一根 bar 只触发一个 exit

        # 2. 未触发或仍可加仓：扫 entries
        for i, leg in enumerate(dsl.entries or []):
            if self._leg_filled[i]:  # type: ignore[attr-defined]
                continue
            # leg-1（首腿）必须空仓才能进；leg-2+（加仓）必须已持仓
            if i == 0 and self.position:
                continue
            if i > 0 and not self.position:
                continue
            if not _evaluate(self, leg.when):
                continue
            qty = _resolve_leg_size(self, dsl, leg)
            if qty <= 0:
                continue
            self.buy(size=qty)
            self._leg_filled[i] = True  # type: ignore[attr-defined]
            return  # 一根 bar 只加一腿，避免单日多次填仓

    cls_dict = {
        "params": params_tuple,
        "__init__": __init__,
        "next": next,
        "notify_order": notify_order,
        "__doc__": dsl.description or f"自然语言策略：{dsl.name}",
    }

    # 关键安全点：用 type() 静态创建类（无 exec）
    return type(cls_name, (bt.Strategy,), cls_dict)


# ---------------------------------------------------------------------- #
# 指标构造（backtrader 要求 __init__ 阶段创建 lines）
# ---------------------------------------------------------------------- #
def _build_indicators(strat: bt.Strategy, pred: Predicate) -> None:
    if isinstance(pred, AllOf):
        for p in pred.all_of:
            _build_indicators(strat, p)
        return
    if isinstance(pred, AnyOf):
        for p in pred.any_of:
            _build_indicators(strat, p)
        return
    if isinstance(pred, Not):
        _build_indicators(strat, pred.not_of)
        return
    if isinstance(pred, IndicatorPredicate):
        _ensure_indicator(strat, pred)
        return
    if isinstance(pred, EventPredicate):
        _ensure_event_indicator(strat, pred)
        return
    raise DSLCompileError(f"未知 predicate 类型: {type(pred).__name__}")


def _indicator_key(name: str, *args: Any) -> str:
    return f"{name}:{','.join(str(a) for a in args)}"


def _ensure_indicator(strat: bt.Strategy, pred: IndicatorPredicate) -> Any:
    period = _resolve_param(strat, pred.period or 14)
    name = pred.indicator
    key = _indicator_key(name, period, pred.fast, pred.slow, pred.signal)
    cache: dict[str, Any] = strat._indicator_cache  # type: ignore[attr-defined]
    if key in cache:
        return cache[key]

    data = strat.data
    if name == "sma":
        ind = bt.indicators.SMA(data, period=int(period))
    elif name == "ema":
        ind = bt.indicators.EMA(data, period=int(period))
    elif name == "rsi":
        ind = bt.indicators.RSI(data, period=int(period))
    elif name == "atr":
        ind = bt.indicators.ATR(data, period=int(period))
    elif name == "macd":
        f = int(_resolve_param(strat, pred.fast or 12))
        s = int(_resolve_param(strat, pred.slow or 26))
        sig = int(_resolve_param(strat, pred.signal or 9))
        ind = bt.indicators.MACD(data, period_me1=f, period_me2=s, period_signal=sig)
    elif name == "bollinger_upper":
        bb = bt.indicators.BollingerBands(data, period=int(period), devfactor=2.0)
        ind = bb.lines.top
    elif name == "bollinger_lower":
        bb = bt.indicators.BollingerBands(data, period=int(period), devfactor=2.0)
        ind = bb.lines.bot
    elif name == "bias_ma5":
        sma5 = bt.indicators.SMA(data, period=5)
        ind = (data.close - sma5) / sma5 * 100.0
    elif name == "bias_ma":
        # 通用版偏离率：(close - SMA(period)) / SMA(period) × 100
        # period 可指定任意值；常用 20 / 30 / 60
        # 用于跨股票场景：同一阈值（如 -10%）对不同价位股票都适用
        smaN = bt.indicators.SMA(data, period=int(period or 20))
        ind = (data.close - smaN) / smaN * 100.0
    elif name == "volume_ratio":
        avg = bt.indicators.SMA(data.volume, period=int(period or 5))
        ind = data.volume / avg
    elif name == "n_day_high":
        ind = bt.indicators.Highest(data.high, period=int(period or 20))
    elif name == "n_day_low":
        ind = bt.indicators.Lowest(data.low, period=int(period or 20))
    else:
        raise DSLCompileError(f"未实现的 indicator: {name}")

    cache[key] = ind
    return ind


def _ensure_event_indicator(strat: bt.Strategy, pred: EventPredicate) -> None:
    """事件用到的底层指标提前创建."""

    name = pred.event
    cache: dict[str, Any] = strat._indicator_cache  # type: ignore[attr-defined]
    data = strat.data

    if name in ("macd_golden_cross", "macd_death_cross"):
        key = _indicator_key("macd_default")
        if key not in cache:
            cache[key] = bt.indicators.MACD(data, period_me1=12, period_me2=26, period_signal=9)
        return
    if name in ("ma_golden_cross", "ma_death_cross"):
        key = _indicator_key("ma_default_pair")
        if key not in cache:
            cache[key] = (
                bt.indicators.SMA(data, period=5),
                bt.indicators.SMA(data, period=20),
            )
        return
    if name in ("break_n_day_high", "break_n_day_low"):
        days = int(_resolve_param(strat, pred.days or 20))
        cache[_indicator_key("highest", days)] = bt.indicators.Highest(data.high, period=days)
        cache[_indicator_key("lowest", days)] = bt.indicators.Lowest(data.low, period=days)
        return
    if name in ("shrink_volume_pullback", "heavy_volume_breakout"):
        cache[_indicator_key("vol_avg5")] = bt.indicators.SMA(data.volume, period=5)
        return
    if name == "max_holding_reached":
        return  # 用 strat._holding_days 即可
    # Sprint 13 —— 累计型事件不需要预建指标，直接读 strat 状态
    if name in ("drawdown_from_avg_cost_pct", "total_pnl_pct", "nth_leg_filled"):
        return
    raise DSLCompileError(f"未实现的 event: {name}")


# ---------------------------------------------------------------------- #
# 求值
# ---------------------------------------------------------------------- #
def _evaluate(strat: bt.Strategy, pred: Predicate) -> bool:
    if isinstance(pred, AllOf):
        return all(_evaluate(strat, p) for p in pred.all_of)
    if isinstance(pred, AnyOf):
        return any(_evaluate(strat, p) for p in pred.any_of)
    if isinstance(pred, Not):
        return not _evaluate(strat, pred.not_of)
    if isinstance(pred, IndicatorPredicate):
        return _eval_indicator(strat, pred)
    if isinstance(pred, EventPredicate):
        return _eval_event(strat, pred)
    raise DSLCompileError(f"未知 predicate: {type(pred).__name__}")


def _eval_indicator(strat: bt.Strategy, pred: IndicatorPredicate) -> bool:
    ind = _ensure_indicator(strat, pred)
    target = _resolve_param(strat, pred.value)
    cur = float(ind[0])
    op = pred.op

    if op == "<":
        return cur < float(target)
    if op == ">":
        return cur > float(target)
    if op == "<=":
        return cur <= float(target)
    if op == ">=":
        return cur >= float(target)
    if op == "==":
        return cur == float(target)
    if op == "!=":
        return cur != float(target)
    if op == "crosses_above":
        prev = float(ind[-1])
        return prev <= float(target) < cur
    if op == "crosses_below":
        prev = float(ind[-1])
        return prev >= float(target) > cur
    raise DSLCompileError(f"未知 op: {op}")


def _eval_event(strat: bt.Strategy, pred: EventPredicate) -> bool:
    name = pred.event
    cache: dict[str, Any] = strat._indicator_cache  # type: ignore[attr-defined]

    if name == "macd_golden_cross":
        macd = cache[_indicator_key("macd_default")]
        return float(macd.macd[0]) > float(macd.signal[0]) and float(macd.macd[-1]) <= float(
            macd.signal[-1]
        )
    if name == "macd_death_cross":
        macd = cache[_indicator_key("macd_default")]
        return float(macd.macd[0]) < float(macd.signal[0]) and float(macd.macd[-1]) >= float(
            macd.signal[-1]
        )
    if name in ("ma_golden_cross", "ma_death_cross"):
        fast, slow = cache[_indicator_key("ma_default_pair")]
        if name == "ma_golden_cross":
            return float(fast[0]) > float(slow[0]) and float(fast[-1]) <= float(slow[-1])
        return float(fast[0]) < float(slow[0]) and float(fast[-1]) >= float(slow[-1])
    if name == "break_n_day_high":
        days = int(_resolve_param(strat, pred.days or 20))
        hh = cache[_indicator_key("highest", days)]
        return float(strat.data.close[0]) > float(hh[-1])
    if name == "break_n_day_low":
        days = int(_resolve_param(strat, pred.days or 20))
        ll = cache[_indicator_key("lowest", days)]
        return float(strat.data.close[0]) < float(ll[-1])
    if name == "max_holding_reached":
        days = int(_resolve_param(strat, pred.days or 10))
        return strat._holding_days >= days  # type: ignore[attr-defined]
    if name == "heavy_volume_breakout":
        avg = cache[_indicator_key("vol_avg5")]
        ratio = float(strat.data.volume[0]) / max(float(avg[0]), 1e-9)
        return ratio >= 1.5 and float(strat.data.close[0]) > float(strat.data.close[-1])
    if name == "shrink_volume_pullback":
        avg = cache[_indicator_key("vol_avg5")]
        ratio = float(strat.data.volume[0]) / max(float(avg[0]), 1e-9)
        return ratio <= 0.7 and float(strat.data.close[0]) < float(strat.data.close[-1])
    # Sprint 13 —— 累计型事件
    if name == "drawdown_from_avg_cost_pct":
        # 当前价相对持仓均价的回撤百分比（负 = 下跌，正 = 上涨）
        avg_cost = _avg_cost(strat)
        if avg_cost <= 0:
            return False
        cur = float(strat.data.close[0])
        ratio = (cur - avg_cost) / avg_cost
        return _compare(ratio, pred.op or "<=", _resolve_param(strat, pred.threshold))
    if name == "total_pnl_pct":
        # 当前累计未实现盈亏百分比，与 drawdown 等价但语义偏正向
        avg_cost = _avg_cost(strat)
        if avg_cost <= 0:
            return False
        cur = float(strat.data.close[0])
        ratio = (cur - avg_cost) / avg_cost
        return _compare(ratio, pred.op or ">=", _resolve_param(strat, pred.threshold))
    if name == "nth_leg_filled":
        leg_idx = int(_resolve_param(strat, pred.leg or 1)) - 1
        legs: list[bool] = strat._leg_filled  # type: ignore[attr-defined]
        return 0 <= leg_idx < len(legs) and legs[leg_idx]
    raise DSLCompileError(f"未实现 event: {name}")


def _avg_cost(strat: bt.Strategy) -> float:
    """当前持仓均价（多腿加仓时）."""

    qty = float(getattr(strat, "_total_qty", 0.0))
    cost = float(getattr(strat, "_total_cost_basis", 0.0))
    return cost / qty if qty > 0 else 0.0


def _compare(left: float, op: str, right: Any) -> bool:
    r = float(right)
    if op == "<":
        return left < r
    if op == ">":
        return left > r
    if op == "<=":
        return left <= r
    if op == ">=":
        return left >= r
    if op == "==":
        return left == r
    if op == "!=":
        return left != r
    raise DSLCompileError(f"_compare: 未知 op {op}")


# ---------------------------------------------------------------------- #
# 仓位 / 止损
# ---------------------------------------------------------------------- #
def _resolve_position_size(strat: bt.Strategy, dsl: StrategyDSL) -> float:
    """单腿（旧版）的仓位计算 —— 兼容保留."""

    sizing = dsl.position_sizing
    raw = _resolve_param(strat, sizing.size)
    price = float(strat.data.close[0])
    if sizing.type == "fixed_stake":
        return float(int(raw))
    if sizing.type == "pct_of_cash":
        cash = float(strat.broker.getcash())
        return _round_lot(cash * float(raw) / max(price, 1e-9))
    if sizing.type == "pct_of_portfolio":
        value = float(strat.broker.getvalue())
        return _round_lot(value * float(raw) / max(price, 1e-9))
    raise DSLCompileError(f"未实现 sizing.type: {sizing.type}")


def _resolve_leg_size(strat: bt.Strategy, dsl: StrategyDSL, leg: Leg) -> float:
    """多腿模式下，单腿的下单股数.

    leg.size_pct 表示这一腿吃占**初始可用资金**的比例（不是当前剩余现金，
    避免后腿被前腿稀释 —— 100% 仓 + 20%腿 + 30%腿要稳定能加进去）.

    把 ``position_sizing.type`` 降为「pct_of_initial_value」语义：
    - 用 ``broker.startingcash`` (或 fallback 当前 portfolio_value) 做基准
    - leg.size_pct = 0.20 → 这一腿用 20% 的初始资金买入
    """

    pct = float(_resolve_param(strat, leg.size_pct))
    if pct <= 0:
        return 0.0
    price = float(strat.data.close[0])

    sizing = dsl.position_sizing
    if sizing.type == "fixed_stake":
        # 固定股数 × leg 占比 —— 比如 base=100 股 + leg=0.5 → 50 股
        base = float(_resolve_param(strat, sizing.size))
        return _round_lot(base * pct)

    # pct_of_cash / pct_of_portfolio：基准 = 初始资金
    try:
        base_value = float(strat.broker.startingcash)  # type: ignore[attr-defined]
    except AttributeError:
        base_value = float(strat.broker.getvalue())
    target_value = base_value * pct
    qty = target_value / max(price, 1e-9)

    # 不能超过当前可用现金
    cash = float(strat.broker.getcash())
    max_affordable = cash / max(price, 1e-9)
    qty = min(qty, max_affordable)
    return _round_lot(qty)


def _round_lot(qty: float) -> float:
    """A 股取整到 100 股."""

    return float(int(qty // 100) * 100)


def _stop_hit(strat: bt.Strategy) -> bool:
    """ATR / pct 止损 / 止盈检查 —— 用持仓**均价**作为基准（兼容多腿加仓）."""

    dsl: StrategyDSL = strat._dsl  # type: ignore[attr-defined]
    avg_cost = _avg_cost(strat)
    if avg_cost <= 0:
        return False
    cur = float(strat.data.close[0])

    sl = dsl.stop_loss
    if sl.type == "atr" and sl.multiplier is not None:
        atr = float(getattr(strat, "_atr")[0])
        mult = float(_resolve_param(strat, sl.multiplier))
        if cur <= avg_cost - atr * mult:
            return True
    elif sl.type == "pct" and sl.pct is not None:
        pct = float(_resolve_param(strat, sl.pct))
        if cur <= avg_cost * (1 - abs(pct)):
            return True

    tp = dsl.take_profit
    if tp.type == "atr" and tp.multiplier is not None:
        atr = float(getattr(strat, "_atr")[0])
        mult = float(_resolve_param(strat, tp.multiplier))
        if cur >= avg_cost + atr * mult:
            return True
    elif tp.type == "pct" and tp.pct is not None:
        pct = float(_resolve_param(strat, tp.pct))
        if cur >= avg_cost * (1 + abs(pct)):
            return True

    return False


# ---------------------------------------------------------------------- #
# 工具
# ---------------------------------------------------------------------- #
def _resolve_param(strat: bt.Strategy, value: Any) -> Any:
    """把 ``$param`` 字符串展开为 strat.params 上的对应值."""

    if isinstance(value, str) and value.startswith("$"):
        key = value[1:]
        if not hasattr(strat.params, key):
            raise DSLCompileError(f"DSL 引用了未定义参数 ${key}")
        return getattr(strat.params, key)
    return value


def _sanitize_class_name(name: str) -> str:
    """把策略名转成合法 Python 类名 ``DslStrategy_xxx``."""

    safe = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
    if not safe:
        safe = "Anon"
    if not safe[0].isalpha():
        safe = "S_" + safe
    return f"DslStrategy_{safe[:48]}"
