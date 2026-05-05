"""DSL Schema —— Pydantic 模型 + 白名单常量.

设计目标：

- LLM 容易输出（小而严）
- 用户可读懂
- 编译器可机械翻译为 ``bt.Strategy``
- 表达 80% 散户常见策略 —— 不追求图灵完备
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

# ---------------------------------------------------------------------- #
# 白名单（compile / parse 双方共用）
# ---------------------------------------------------------------------- #
INDICATOR_WHITELIST = {
    "sma",
    "ema",
    "rsi",
    "macd",  # 需要在 entry / exit 引用 macd 的 dif/dea/bar
    "atr",
    "bollinger_upper",
    "bollinger_lower",
    "bias_ma5",   # close 相对 5 日均线的偏离百分比（保留兼容）
    "bias_ma",    # close 相对 N 日均线的偏离百分比（period 可调，跨股票通用）
    "volume_ratio",
    "n_day_high",
    "n_day_low",
}

EVENT_WHITELIST = {
    "macd_golden_cross",
    "macd_death_cross",
    "break_n_day_high",
    "break_n_day_low",
    "shrink_volume_pullback",
    "heavy_volume_breakout",
    "max_holding_reached",
    "ma_golden_cross",
    "ma_death_cross",
    # Sprint 13 新增 —— 持仓累计型事件，用于金字塔加仓 + 分级止盈止损
    "drawdown_from_avg_cost_pct",  # 当前价相对持仓均价的回撤（负值表示亏损）
    "total_pnl_pct",               # 当前持仓的累计未实现盈亏百分比（含已加仓）
    "nth_leg_filled",              # 第 N 腿是否已加仓
}

OP_WHITELIST = {"<", ">", "<=", ">=", "==", "!=", "crosses_above", "crosses_below"}

POSITION_SIZING_TYPES = {"fixed_stake", "pct_of_cash", "pct_of_portfolio"}
STOP_TYPES = {"atr", "pct", "none"}


# ---------------------------------------------------------------------- #
# 叶节点：indicator / event predicates
# ---------------------------------------------------------------------- #
class IndicatorPredicate(BaseModel):
    """形如 ``rsi(14) < 30`` 的叶节点."""

    indicator: str
    op: str
    value: float | int | str  # 允许 ``$param`` 引用
    period: int | str | None = None  # 允许 ``$param`` 引用
    fast: int | str | None = None
    slow: int | str | None = None
    signal: int | str | None = None

    @model_validator(mode="after")
    def _check_whitelist(self) -> "IndicatorPredicate":
        if self.indicator not in INDICATOR_WHITELIST:
            raise ValueError(
                f"indicator '{self.indicator}' 不在白名单 {sorted(INDICATOR_WHITELIST)}"
            )
        if self.op not in OP_WHITELIST:
            raise ValueError(f"op '{self.op}' 不在白名单 {sorted(OP_WHITELIST)}")
        # period 校验 —— RSI/ATR/bollinger 在 period=1 时会出现 0/0
        # ZeroDivisionError（无法计算相对强度 / std 等）。
        # SMA(1)/EMA(1)/bias_ma(1) 数学上等价当前价，是合法用法；不限制。
        # ($param 引用不在此处校验)
        period_ge2_required = {"rsi", "atr", "bollinger_upper", "bollinger_lower"}
        if (
            self.indicator in period_ge2_required
            and isinstance(self.period, int)
            and self.period < 2
        ):
            raise ValueError(
                f"indicator '{self.indicator}' 的 period 必须 ≥ 2，得到 {self.period}"
            )
        return self


class EventPredicate(BaseModel):
    """形如 ``{"event": "macd_golden_cross"}`` 的叶节点."""

    event: str
    days: int | str | None = None  # for max_holding_reached / break_n_day_high
    # Sprint 13 —— 累计型事件需要的额外参数
    op: str | None = None        # 配合 ``threshold`` 使用，如 ``op="<="``
    threshold: float | int | str | None = None  # 比较阈值（pct，0~1 或 -1~1）
    leg: int | str | None = None  # ``nth_leg_filled`` 用：第几腿（1-based）

    @model_validator(mode="after")
    def _check_event(self) -> "EventPredicate":
        if self.event not in EVENT_WHITELIST:
            raise ValueError(
                f"event '{self.event}' 不在白名单 {sorted(EVENT_WHITELIST)}"
            )
        # 累计型事件必须带 op + threshold
        if self.event in ("drawdown_from_avg_cost_pct", "total_pnl_pct"):
            if self.op is None or self.threshold is None:
                raise ValueError(
                    f"event '{self.event}' 需要 op + threshold（如 op='<=', threshold=-0.05）"
                )
            if self.op not in OP_WHITELIST:
                raise ValueError(f"op '{self.op}' 不在白名单 {sorted(OP_WHITELIST)}")
        if self.event == "nth_leg_filled" and self.leg is None:
            raise ValueError("event 'nth_leg_filled' 需要 leg 字段（1-based 腿编号）")
        return self


# ---------------------------------------------------------------------- #
# 组合节点
# ---------------------------------------------------------------------- #
class AllOf(BaseModel):
    all_of: list["Predicate"]


class AnyOf(BaseModel):
    any_of: list["Predicate"]


class Not(BaseModel):
    not_of: "Predicate" = Field(alias="not")

    model_config = {"populate_by_name": True}


Predicate = AllOf | AnyOf | Not | IndicatorPredicate | EventPredicate

AllOf.model_rebuild()
AnyOf.model_rebuild()
Not.model_rebuild()


# ---------------------------------------------------------------------- #
# 头部节点
# ---------------------------------------------------------------------- #
def _validate_pct_unit(value: float | int | str | None, *, field: str) -> float | int | str | None:
    """``pct`` / ``size`` 必须是 0~1 之间的小数（10% 写 0.10 不是 10）.

    LLM 经常把「10%」直接写成 ``10``，这里强制 0~1 让它意识到要除以 100.
    支持 ``$param`` 字符串引用（运行期再展开），不做数值校验。
    """

    if value is None or isinstance(value, str):
        return value
    v = float(value)
    if not (0 < v <= 1):
        raise ValueError(
            f"{field} = {value} 超出 0~1 范围（百分比必须写小数：10% → 0.10，不是 10）"
        )
    return value


class PositionSizing(BaseModel):
    type: Literal["fixed_stake", "pct_of_cash", "pct_of_portfolio"]
    size: float | int | str  # 100 / 0.1 / "$stake"

    @model_validator(mode="after")
    def _check_pct_unit(self) -> "PositionSizing":
        if self.type in ("pct_of_cash", "pct_of_portfolio"):
            _validate_pct_unit(self.size, field=f"position_sizing[{self.type}].size")
        elif self.type == "fixed_stake" and isinstance(self.size, (int, float)):
            if self.size <= 0:
                raise ValueError(f"fixed_stake size 必须 > 0，得到 {self.size}")
        return self


class StopLoss(BaseModel):
    type: Literal["atr", "pct", "none"]
    multiplier: float | int | str | None = None
    pct: float | int | str | None = None

    @model_validator(mode="after")
    def _check(self) -> "StopLoss":
        if self.type == "pct":
            if self.pct is None:
                raise ValueError("stop_loss.type='pct' 必须提供 pct 字段")
            _validate_pct_unit(self.pct, field="stop_loss.pct")
        elif self.type == "atr":
            if self.multiplier is None:
                raise ValueError("stop_loss.type='atr' 必须提供 multiplier 字段")
        return self


class TakeProfit(BaseModel):
    type: Literal["atr", "pct", "none"]
    multiplier: float | int | str | None = None
    pct: float | int | str | None = None

    @model_validator(mode="after")
    def _check(self) -> "TakeProfit":
        if self.type == "pct":
            if self.pct is None:
                raise ValueError("take_profit.type='pct' 必须提供 pct 字段")
            _validate_pct_unit(self.pct, field="take_profit.pct")
        elif self.type == "atr":
            if self.multiplier is None:
                raise ValueError("take_profit.type='atr' 必须提供 multiplier 字段")
        return self


# ---------------------------------------------------------------------- #
# Sprint 13 —— 多腿仓位 / 多级出场
# ---------------------------------------------------------------------- #
class Leg(BaseModel):
    """金字塔加仓的一腿.

    - ``when``: 触发条件（普通 Predicate）。可以是价格谓词、累计回撤事件等
    - ``size_pct``: 这一腿吃掉总仓位的多少（0~1，所有 leg 之和 ≤ 1.0）
    - ``label``: 给 LLM / 用户读的描述，如 ``"leg2_pyramid_-5pct"``
    """

    when: Predicate
    size_pct: float | int | str
    label: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "Leg":
        _validate_pct_unit(self.size_pct, field=f"leg[{self.label or '?'}].size_pct")
        return self


class Exit(BaseModel):
    """一个出场规则.

    - ``when``: 触发条件
    - ``fraction``: 触发后平仓多少（0~1，1.0 = 全平），默认 1.0
    - ``label``: 描述，如 ``"halve_on_-10pct"``
    """

    when: Predicate
    fraction: float | int | str = 1.0
    label: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "Exit":
        _validate_pct_unit(self.fraction, field=f"exit[{self.label or '?'}].fraction")
        return self


# ---------------------------------------------------------------------- #
# 参数元数据（给前端表单 / 文档生成用）
# ---------------------------------------------------------------------- #
class ParamMeta(BaseModel):
    """单个 param 的人类可读说明.

    - ``label``: 短标签（中文），表单字段标题，如 "首腿入场偏离阈值"
    - ``description``: 一句话作用解释；前端会以 hint / tooltip 形式显示
    - ``unit``: 显示单位（"%" / "倍" / "天" / 元）；纯展示用
    - ``min`` / ``max`` / ``step``: 表单数值约束（可选）
    - ``advanced``: 是否归类到「高级参数」组（默认折叠）
    """

    label: str = ""
    description: str = ""
    unit: str = ""
    min: float | int | None = None
    max: float | int | None = None
    step: float | int | None = None
    advanced: bool = False


# ---------------------------------------------------------------------- #
# 顶层
# ---------------------------------------------------------------------- #
class StrategyDSL(BaseModel):
    """主 schema.

    入场 / 出场支持两种写法（互斥）：

    - **旧版**（Sprint 12，单腿）：``entry: Predicate`` + ``exit: Predicate``
    - **新版**（Sprint 13，多腿 + 部分平仓）：``entries: list[Leg]`` + ``exits: list[Exit]``

    解析后老的会被自动归一化成新版，编译器只看 ``entries`` / ``exits``.
    """

    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    version: int = Field(default=1, ge=1)
    parent_id: int | None = None
    params: dict[str, float | int] = Field(default_factory=dict)
    # 参数元数据（可选，给前端表单用）：每个 param 的 label / description / unit / min / max.
    # key 必须与 ``params`` 里的字段名一致；漏配的字段前端会用 key 名兜底。
    param_meta: dict[str, ParamMeta] = Field(default_factory=dict)
    # 适用标的白名单（Sprint 17）：声明该 DSL 调参面向哪几只股票。
    # ``None`` / 空 = 无限制（任意 code 都可订阅）；非空时订阅其它 code 时
    # 前端 / 后端会发警告（软约束，不阻断）.
    # 每个 code 必须 6 位数字字符串.
    applicable_codes: list[str] | None = None

    @model_validator(mode="after")
    def _validate_applicable_codes(self) -> "StrategyDSL":
        if self.applicable_codes is None:
            return self
        cleaned: list[str] = []
        seen: set[str] = set()
        for c in self.applicable_codes:
            s = str(c).strip()
            if not s:
                continue
            if not s.isdigit() or len(s) != 6:
                raise ValueError(
                    f"applicable_codes 元素必须是 6 位数字代码，得到 {c!r}"
                )
            if s in seen:
                continue
            seen.add(s)
            cleaned.append(s)
        self.applicable_codes = cleaned or None
        return self
    # 兼容字段（任选其一）
    entry: Predicate | None = None
    exit: Predicate | None = None
    entries: list[Leg] | None = None
    exits: list[Exit] | None = None
    position_sizing: PositionSizing = Field(
        default_factory=lambda: PositionSizing(type="fixed_stake", size=100)
    )
    stop_loss: StopLoss = Field(default_factory=lambda: StopLoss(type="none"))
    take_profit: TakeProfit = Field(default_factory=lambda: TakeProfit(type="none"))

    @model_validator(mode="after")
    def _normalize(self) -> "StrategyDSL":
        # 不能同时给两套
        if self.entry is not None and self.entries:
            raise ValueError("不能同时提供 entry（旧版）和 entries（新版）—— 二选一")
        if self.exit is not None and self.exits:
            raise ValueError("不能同时提供 exit（旧版）和 exits（新版）—— 二选一")

        # 至少要有一组入场 + 出场
        if self.entry is None and not self.entries:
            raise ValueError("必须提供 entry 或 entries")
        if self.exit is None and not self.exits:
            raise ValueError("必须提供 exit 或 exits")

        # 老版本归一化：单 entry 包成 1 个 Leg（吃满仓 = position_sizing 决定），单 exit 包成 1 个 Exit (fraction=1.0)
        if self.entry is not None and not self.entries:
            self.entries = [Leg(when=self.entry, size_pct=1.0, label="legacy_entry")]
            self.entry = None
        if self.exit is not None and not self.exits:
            self.exits = [Exit(when=self.exit, fraction=1.0, label="legacy_exit")]
            self.exit = None

        # 新版校验：legs 数量 + 总比例
        assert self.entries is not None and self.exits is not None
        if len(self.entries) > 8:
            raise ValueError(f"entries 最多 8 腿，得到 {len(self.entries)}")
        if len(self.exits) > 8:
            raise ValueError(f"exits 最多 8 条，得到 {len(self.exits)}")

        # 数值型 size_pct 总和不超 1.0；含 $param 引用的那些跳过校验
        numeric_sum = sum(
            float(leg.size_pct)
            for leg in self.entries
            if isinstance(leg.size_pct, (int, float))
        )
        if numeric_sum > 1.0001:  # 浮点容差
            raise ValueError(
                f"entries[*].size_pct 总和 {numeric_sum:.3f} > 1.0；"
                "金字塔加仓总仓位不能超过 100%"
            )
        return self

    def to_json(self) -> dict[str, Any]:
        d = self.model_dump(mode="json")
        # 老字段已归一化，剔除以免落库时混淆
        d.pop("entry", None)
        d.pop("exit", None)
        return d


# ---------------------------------------------------------------------- #
# 解析入口
# ---------------------------------------------------------------------- #
def validate_dsl_payload(payload: dict[str, Any]) -> StrategyDSL:
    """把任意 JSON dict 解析成 :class:`StrategyDSL`，校验失败抛 ValueError."""

    try:
        return StrategyDSL.model_validate(payload)
    except ValidationError as exc:  # noqa: PERF203
        msg = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
        )
        raise ValueError(f"DSL 校验失败: {msg}") from exc
