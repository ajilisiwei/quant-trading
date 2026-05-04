"""自然语言 → DSL → 入库 流程.

步骤：

1. 把用户描述喂给 LLM，要求 ``response_format=json_object`` + DSL schema
2. 校验 JSON schema —— 失败 → 自动 retry，最多 :data:`_MAX_RETRY` 次
3. 通过则编译一次（失败也算无效）→ 保存
4. 返回 :class:`NLStrategy`

迭代版本：传 ``parent_id``，把上一版 DSL + 用户增量指令一起喂给 LLM.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from llm.cost import check_budget
from llm.provider import LLMProvider, get_provider
from llm.provider.base import Message, ProviderError
from llm.session import get_session_store
from llm.strategy.dryrun import DryRunResult, run_dry_run
from llm.strategy.store import NLStrategy, get_strategy_store
from strategies.dsl.compiler import DSLCompileError, compile_dsl
from strategies.dsl.spec import StrategyDSL, validate_dsl_payload

logger = logging.getLogger(__name__)

_MAX_RETRY = 2  # 第 0 次 + 2 次 retry = 总共 3 次

_BUILDER_SYSTEM_PROMPT = """\
你是一个 A 股量化策略转换器。把用户的中文描述转成严格 JSON DSL。

# 白名单（不在白名单的字段编译会拒绝）

- indicator：sma | ema | rsi | macd | atr | bollinger_upper | bollinger_lower
            | bias_ma5 | volume_ratio | n_day_high | n_day_low
- event 普通：macd_golden_cross | macd_death_cross | ma_golden_cross | ma_death_cross
              | break_n_day_high | break_n_day_low
              | shrink_volume_pullback | heavy_volume_breakout | max_holding_reached
- event 累计型：drawdown_from_avg_cost_pct | total_pnl_pct | nth_leg_filled
              （这三个**只能用在持仓中的判断**，配合 ``op`` + ``threshold`` 使用）
- op：       < > <= >= == != crosses_above crosses_below
- position_sizing.type：fixed_stake | pct_of_cash | pct_of_portfolio
- stop_loss.type / take_profit.type：atr | pct | none

# 字段语义（**容易出错的关键点**）

1. **百分比一律写 0~1 的小数**，不要写整数：
   - 5%  → ``0.05``  ✗ ``5``   ✗ ``0.5``
   - 10% → ``0.10``  ✗ ``10``
   - 亏损方向用负数：「亏 10%」→ ``-0.10``
   - position_sizing.size / size_pct / stop_loss.pct / take_profit.pct / threshold / fraction 全部遵守
2. **fixed_stake.size** 是手数（以股为单位），如 ``100`` / ``200``，不是百分比
3. **params** 优先用：把所有可调数字（阈值 / 周期 / 止损比例）抽到 params，
   主体用 ``"$param_name"`` 引用
4. **不要凭空发明字段** —— 不在白名单里的 indicator/event/op，编译会拒绝并 retry
5. **必须为每个 param 写 param_meta**（用户在前端表单上看的中文说明）：
   - ``param_meta`` 是 ``params`` 的兄弟字段，结构 ``{ "<param 名>": {label, description, unit, min?, max?, step?} }``
   - ``label``: 4-8 字中文短标签，如 "首腿入场偏离" / "RSI 周期"
   - ``description``: 一句话作用解释（≤ 30 字），明确单位与方向（"小数" / "%" / "天" / "元"），
     损失方向必须明确写"小数，例 -0.10 = -10%"，避免用户误填整数 10
   - ``unit``: 简短单位 "%"、"天"、"元"、"倍"、"(小数)" 等；纯展示用
   - ``min`` / ``max`` / ``step``: 可选，前端表单数值约束
   - **所有 params 字段都要有对应 meta，漏了就少一组中文说明，体验差**

# 入场 / 出场两种写法（**根据用户描述选择**）

## A. 简单单腿（推荐用于一买一卖的简单策略）

老版字段：``entry`` + ``exit``，各放一个 Predicate（叶节点 / all_of / any_of / not）。

## B. 多腿 + 部分平仓（用户提到「分批加仓」「跌 X% 加仓」「盈利 X% 卖一半」时**必须用这个**）

新版字段：``entries`` + ``exits``，是数组。

- ``entries[i] = {"when": Predicate, "size_pct": 0~1, "label": "..."}``
  - 第一腿（i=0）在**空仓**时按 ``when`` 触发
  - 第二腿及之后在**持仓中**按 ``when`` 触发，常用 drawdown_from_avg_cost_pct
  - 所有 size_pct 加起来 ≤ 1.0
- ``exits[i] = {"when": Predicate, "fraction": 0~1, "label": "..."}``
  - 持仓中按顺序检查，命中即按 ``fraction`` 部分平仓（1.0 = 全平）

# Example 1（简单单腿） — 用户："RSI < 30 买入，> 70 或持仓 10 天卖出，5% 止损"

```json
{
  "name": "RSI 超卖反弹",
  "description": "震荡市低吸高抛",
  "version": 1,
  "params": {
    "rsi_period": 14, "rsi_oversold": 30, "rsi_overbought": 70,
    "max_holding_days": 10, "stake_pct": 0.20
  },
  "param_meta": {
    "rsi_period":       {"label": "RSI 周期",     "description": "RSI 平滑周期，常用 14",                "unit": "天", "min": 5,    "max": 30},
    "rsi_oversold":     {"label": "超卖阈值",     "description": "RSI < 此值视为超卖，触发买入",        "unit": "",   "min": 10,   "max": 40},
    "rsi_overbought":   {"label": "超买阈值",     "description": "RSI > 此值视为超买，触发卖出",        "unit": "",   "min": 60,   "max": 90},
    "max_holding_days": {"label": "最大持仓天数", "description": "持仓超过该天数强制清仓，防止套牢",   "unit": "天", "min": 1,    "max": 60},
    "stake_pct":        {"label": "每笔仓位占比", "description": "占可用现金的比例；小数，例 0.20 = 20%", "unit": "(小数)", "min": 0.05, "max": 1.0, "step": 0.05}
  },
  "entry": {
    "all_of": [
      {"indicator": "rsi", "period": "$rsi_period", "op": "<", "value": "$rsi_oversold"}
    ]
  },
  "exit": {
    "any_of": [
      {"indicator": "rsi", "period": "$rsi_period", "op": ">", "value": "$rsi_overbought"},
      {"event": "max_holding_reached", "days": "$max_holding_days"}
    ]
  },
  "position_sizing": {"type": "pct_of_cash", "size": "$stake_pct"},
  "stop_loss": {"type": "pct", "pct": 0.05},
  "take_profit": {"type": "none"}
}
```

# Example 2（多腿金字塔） — 用户："股价 < 21 买 2 成仓，跌 5% 加仓 2 成，再跌 5% 加 6 成；总盈 10% 卖半，再盈 5% 清仓；总亏 10% 减半仓"

```json
{
  "name": "金字塔加仓 + 分级止盈",
  "description": "分批入场摊低成本，分级出场锁定利润",
  "version": 1,
  "params": {
    "buy_threshold": 21,
    "leg2_drawdown": -0.05,
    "leg3_drawdown": -0.10,
    "half_loss": -0.10,
    "half_profit": 0.10,
    "full_profit": 0.15
  },
  "param_meta": {
    "buy_threshold":  {"label": "首腿入场价",   "description": "股价 ≤ 此值时首次买入",                          "unit": "元",      "min": 0,    "step": 0.01},
    "leg2_drawdown":  {"label": "二腿加仓回撤", "description": "持仓相对成本均价跌幅达此阈值时加仓；小数，例 -0.05 = -5%", "unit": "(小数)", "min": -0.5, "max": 0,    "step": 0.01},
    "leg3_drawdown":  {"label": "三腿重补回撤", "description": "持仓相对成本均价跌幅达此阈值时大额补仓；小数",       "unit": "(小数)", "min": -0.5, "max": 0,    "step": 0.01},
    "half_loss":      {"label": "半仓止损阈值", "description": "整体盈亏 ≤ 此值时砍掉一半；小数，例 -0.10 = -10%",    "unit": "(小数)", "min": -0.5, "max": 0,    "step": 0.01},
    "half_profit":    {"label": "半仓止盈阈值", "description": "整体盈亏 ≥ 此值时落袋一半；小数",                   "unit": "(小数)", "min": 0,    "max": 1.0,  "step": 0.01},
    "full_profit":    {"label": "全仓锁利阈值", "description": "整体盈亏 ≥ 此值时清仓；应大于 half_profit",        "unit": "(小数)", "min": 0,    "max": 2.0,  "step": 0.01}
  },
  "entries": [
    {"when": {"indicator": "sma", "period": 1, "op": "<", "value": "$buy_threshold"},
     "size_pct": 0.20, "label": "leg1_initial"},
    {"when": {"event": "drawdown_from_avg_cost_pct", "op": "<=", "threshold": "$leg2_drawdown"},
     "size_pct": 0.20, "label": "leg2_pyramid_-5pct"},
    {"when": {"event": "drawdown_from_avg_cost_pct", "op": "<=", "threshold": "$leg3_drawdown"},
     "size_pct": 0.60, "label": "leg3_pyramid_-10pct"}
  ],
  "exits": [
    {"when": {"event": "total_pnl_pct", "op": "<=", "threshold": "$half_loss"},
     "fraction": 0.5, "label": "cut_half_on_-10pct"},
    {"when": {"event": "total_pnl_pct", "op": ">=", "threshold": "$half_profit"},
     "fraction": 0.5, "label": "tp_half_on_+10pct"},
    {"when": {"event": "total_pnl_pct", "op": ">=", "threshold": "$full_profit"},
     "fraction": 1.0, "label": "lock_all_on_+15pct"}
  ],
  "position_sizing": {"type": "pct_of_cash", "size": 1.0},
  "stop_loss": {"type": "none"},
  "take_profit": {"type": "none"}
}
```

# 决策准则

- 用户说「买入」「卖出」单一动作 → 用 Example 1 的 entry/exit
- 用户说「分批」「加仓」「卖一半」「卖半仓」「跌 X% 再加」「盈利 X% 卖部分」→ **必须**用 Example 2 的 entries/exits
- 不确定时倾向用 entries/exits（更通用）

# 输出格式（严格遵守）

```
__DSL__
<JSON 对象，能直接 json.loads，没有 markdown 围栏>
__EXPLAIN__
<≤80 字中文解释，说明各腿入场 + 各级出场 + 风险点>
```
"""

_ITERATE_SYSTEM_PROMPT = _BUILDER_SYSTEM_PROMPT + """

注意：本次是迭代修改，前一版 DSL 已附在用户消息中。请在保留原结构基础上，按用户增量要求改动；
未提及的字段不要乱改。version 字段固定填 1（后端会重写）。
"""


@dataclass
class BuildResult:
    """build / iterate 的统一返回."""

    strategy: NLStrategy
    explanation: str
    raw_text: str = ""
    warnings: list[str] = field(default_factory=list)
    dry_run: DryRunResult | None = None


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def build_from_text(
    description: str,
    *,
    name: str | None = None,
    provider: LLMProvider | None = None,
) -> BuildResult:
    """从自然语言生成 DSL 并落库（新策略）."""

    if not description.strip():
        raise ValueError("description 不能为空")

    p = provider or get_provider()
    session = get_session_store().create_session(
        title=name or _auto_title(description),
        kind="strategy_build",
    )
    user_prompt = f"用户需求：\n{description}\n\n请按 schema 输出 DSL。"
    dsl, explanation, raw, warnings = _generate_with_retry(
        p,
        system=_BUILDER_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        session_id=session.id,
    )
    final_name = name or dsl.name or _auto_title(description)
    store = get_strategy_store()
    record = store.save_new(
        name=final_name,
        description=description,
        dsl=dsl.to_json(),
        explanation=explanation,
        llm_session_id=session.id,
    )
    dry = _safe_dry_run(dsl)
    if dry:
        store.save_dry_run(record.id, dry.to_dict())
        record.dry_run = dry.to_dict()
        if dry.warnings:
            warnings.extend(dry.warnings)
    return BuildResult(
        strategy=record, explanation=explanation, raw_text=raw, warnings=warnings, dry_run=dry,
    )


def iterate_strategy(
    parent_id: int,
    instruction: str,
    *,
    provider: LLMProvider | None = None,
) -> BuildResult:
    """基于现有版本迭代 —— 自动建新版本号."""

    if not instruction.strip():
        raise ValueError("instruction 不能为空")
    store = get_strategy_store()
    parent = store.get(parent_id)
    if parent is None:
        raise ValueError(f"strategy {parent_id} 不存在")

    p = provider or get_provider()
    session = get_session_store().create_session(
        title=f"迭代 {parent.name} v{parent.version + 1}",
        kind="strategy_build",
        related_id=parent_id,
    )
    user_prompt = (
        f"上一版 DSL：\n```json\n{json.dumps(parent.dsl, ensure_ascii=False, indent=2)}\n```\n\n"
        f"用户新需求：\n{instruction}\n\n"
        "请按 schema 输出新版本的 DSL。"
    )
    dsl, explanation, raw, warnings = _generate_with_retry(
        p,
        system=_ITERATE_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        session_id=session.id,
    )
    record = store.save_new(
        name=parent.name,
        description=parent.description + "\n\n[迭代] " + instruction,
        dsl=dsl.to_json(),
        explanation=explanation,
        llm_session_id=session.id,
        parent_id=parent.id,
    )
    dry = _safe_dry_run(dsl)
    if dry:
        store.save_dry_run(record.id, dry.to_dict())
        record.dry_run = dry.to_dict()
        if dry.warnings:
            warnings.extend(dry.warnings)
    return BuildResult(
        strategy=record, explanation=explanation, raw_text=raw, warnings=warnings, dry_run=dry,
    )


def _safe_dry_run(dsl: StrategyDSL) -> DryRunResult | None:
    """跑一次 dry-run，失败永远不抛（不应阻断 build / iterate 主流程）."""

    try:
        return run_dry_run(dsl)
    except Exception as exc:  # noqa: BLE001
        logger.warning("dry-run 失败 (%s): %s", dsl.name, exc)
        return None


# ---------------------------------------------------------------------- #
# 内部：retry 循环
# ---------------------------------------------------------------------- #
def _generate_with_retry(
    provider: LLMProvider,
    *,
    system: str,
    user_prompt: str,
    session_id: int,
) -> tuple[StrategyDSL, str, str, list[str]]:
    """喂给 LLM，最多 ``_MAX_RETRY`` 次重试.

    每次失败把错误信息回喂给 LLM 让它修正.
    """

    store = get_session_store()
    store.append_message(session_id=session_id, role="user", content=user_prompt)

    messages: list[Message] = [
        Message(role="system", content=system),
        Message(role="user", content=user_prompt),
    ]
    last_err: str | None = None
    warnings: list[str] = []

    for attempt in range(_MAX_RETRY + 1):
        check_budget()

        if last_err:
            messages.append(
                Message(
                    role="user",
                    content=(
                        f"上一次输出无法解析：{last_err}\n请再试一次，严格遵守 schema。"
                    ),
                )
            )
        try:
            resp = provider.chat(messages, max_tokens=2048, temperature=0.0)
        except ProviderError as exc:
            store.append_message(
                session_id=session_id,
                role="assistant",
                content=f"⚠ LLM 调用失败：{exc}",
            )
            raise

        store.append_message(
            session_id=session_id,
            role="assistant",
            content=resp.content or "",
            tokens_in=resp.tokens_in,
            tokens_out=resp.tokens_out,
            cost_yuan=resp.cost_yuan,
        )

        try:
            dsl_dict, explanation = _split_output(resp.content or "")
            dsl = validate_dsl_payload(dsl_dict)
            # 试着编译一次（捕获白名单 / 引用错误）
            compile_dsl(dsl)
            return dsl, explanation, resp.content or "", warnings
        except (ValueError, DSLCompileError, json.JSONDecodeError) as exc:
            last_err = str(exc)[:300]
            warnings.append(f"第 {attempt + 1} 次解析失败: {last_err}")
            messages.append(Message(role="assistant", content=resp.content or ""))
            logger.info("DSL 第 %d 次生成失败: %s", attempt + 1, last_err)

    raise ValueError(f"LLM 连续 {_MAX_RETRY + 1} 次输出无法解析为合法 DSL，最后错误: {last_err}")


# ---------------------------------------------------------------------- #
# 文本切分
# ---------------------------------------------------------------------- #
_DSL_MARK = "__DSL__"
_EXPLAIN_MARK = "__EXPLAIN__"


def _split_output(text: str) -> tuple[dict[str, Any], str]:
    """从 ``__DSL__\\n{...}\\n__EXPLAIN__\\n...`` 分离 JSON + 中文解释.

    宽松：去掉可能的 markdown ``` 包装；如果只给 JSON 没给 explain，explain 视为空字符串.
    """

    cleaned = text.strip()
    # 去掉 ``` 围栏
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned[3:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()

    if _DSL_MARK in cleaned:
        body = cleaned.split(_DSL_MARK, 1)[1]
        if _EXPLAIN_MARK in body:
            json_part, explain = body.split(_EXPLAIN_MARK, 1)
        else:
            json_part, explain = body, ""
        json_part = _strip_codefence(json_part).strip()
        explain = explain.strip()
    else:
        json_part = cleaned
        explain = ""

    if not json_part:
        raise ValueError("LLM 输出为空")
    return json.loads(json_part), explain


def _strip_codefence(s: str) -> str:
    s = s.strip()
    if s.startswith("```json"):
        s = s[7:]
    elif s.startswith("```"):
        s = s[3:]
    if s.endswith("```"):
        s = s[:-3]
    return s.strip()


def _auto_title(description: str) -> str:
    head = description.strip().splitlines()[0][:30]
    return head or "未命名策略"
