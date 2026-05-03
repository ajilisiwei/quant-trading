"""工具注册表 —— LLM 看到的「白名单」.

每个工具：

- ``id`` —— LLM 调用名（也是 dispatcher key）
- ``description`` —— 给 LLM 看的：何时该调用
- ``schema`` —— JSON Schema，**严格** validate 后才进入 handler
- ``handler`` —— 失败兜底，永远不抛异常
"""

from __future__ import annotations

import logging
from typing import Any

from llm.provider.base import ToolCall, ToolDef
from llm.tools import handlers as h
from llm.tools.types import ToolEntry, make_tool

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 注册表
# ---------------------------------------------------------------------- #
ALL_TOOLS: dict[str, ToolEntry] = {
    "get_quote": make_tool(
        id="get_quote",
        description=(
            "拉取单只 A 股的最新行情快照（最新交易日 OHLCV + 涨跌幅）。"
            "用于回答「现在多少钱」「今天涨了多少」等价格类问题。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "pattern": "^[0-9]{6}$",
                    "description": "6 位股票代码（如 600519、000001）",
                },
            },
            "required": ["code"],
            "additionalProperties": False,
        },
        handler=h.get_quote,
    ),
    "get_kline": make_tool(
        id="get_kline",
        description=(
            "拉取单只 A 股最近 N 天日 K 线（OHLCV 数组）。"
            "用于回答「最近一段走势」「N 天涨了多少」类问题。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {"type": "string", "pattern": "^[0-9]{6}$"},
                "days": {
                    "type": "integer",
                    "minimum": 5,
                    "maximum": 720,
                    "default": 60,
                },
            },
            "required": ["code"],
            "additionalProperties": False,
        },
        handler=h.get_kline,
    ),
    "score_stock": make_tool(
        id="score_stock",
        description=(
            "对一只 A 股代码运行多因子研究分（趋势 / 动量 / RSI / 量价 / 乖离 / 结构），"
            "返回 0-100 综合分 + STRONG_BUY/BUY/HOLD/WAIT/SELL/STRONG_SELL 信号 + 中文 reasons / risks。"
            "用于回答「这只股现在怎么样」「值不值得买」「为什么不买」。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {"type": "string", "pattern": "^[0-9]{6}$"},
                "name": {"type": "string"},
            },
            "required": ["code"],
            "additionalProperties": False,
        },
        handler=h.score_stock,
    ),
    "list_signals_today": make_tool(
        id="list_signals_today",
        description=(
            "列出今日扫描产生的信号（passed = 已放行 / blocked = 风控拦截）。"
            "用于「今天有什么信号」「今天买了什么」等问题。"
        ),
        schema={
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["BUY", "SELL"],
                    "description": "可选，按方向过滤；省略=全部",
                },
            },
            "additionalProperties": False,
        },
        handler=h.list_signals_today,
    ),
    "list_signals_history": make_tool(
        id="list_signals_history",
        description=(
            "查询历史信号记录（最近 N 条 / 按 code / 按起始日）。"
            "用于「上次 600519 有什么信号」「最近一周买了哪些」。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {"type": "string", "pattern": "^[0-9]{6}$"},
                "since": {
                    "type": "string",
                    "description": "起始日期 YYYY-MM-DD（含）",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
            },
            "additionalProperties": False,
        },
        handler=h.list_signals_history,
    ),
    "list_playbooks": make_tool(
        id="list_playbooks",
        description=(
            "列出所有交易剧本（人类可读策略手册：触发 / 持有 / 离场 / 止损）。"
            "用于「有哪些策略」「XXX 策略怎么用」类问题。"
        ),
        schema={
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "可选剧本 id；省略=全部"},
            },
            "additionalProperties": False,
        },
        handler=h.list_playbooks,
    ),
    "get_account": make_tool(
        id="get_account",
        description=(
            "查询某个 paper 账户的持仓 / 现金 / 净值 / 累计收益。"
            "省略 account_id 时取第一个活跃账户。"
        ),
        schema={
            "type": "object",
            "properties": {
                "account_id": {"type": "integer", "minimum": 1},
            },
            "additionalProperties": False,
        },
        handler=h.get_account,
    ),
    "list_trades": make_tool(
        id="list_trades",
        description=(
            "查询账户的成交流水（最近 N 笔 / 按起始日）。"
            "用于「我买过什么」「上次成交在啥时候」。"
        ),
        schema={
            "type": "object",
            "properties": {
                "account_id": {"type": "integer", "minimum": 1},
                "since": {"type": "string", "description": "起始日期 YYYY-MM-DD"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
            },
            "required": ["account_id"],
            "additionalProperties": False,
        },
        handler=h.list_trades,
    ),
    "get_watchlist": make_tool(
        id="get_watchlist",
        description=(
            "返回我的自选股列表（config.yaml/portfolio.watchlist）。"
            "用于「我关注哪些股」「watchlist 里有 600519 吗」。"
        ),
        schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        handler=h.get_watchlist,
    ),
    "compare_accounts": make_tool(
        id="compare_accounts",
        description=(
            "对比多个账户的净值 / 累计收益 / 持仓数；用于「保守和进攻账户哪个表现好」。"
        ),
        schema={
            "type": "object",
            "properties": {
                "account_ids": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1},
                    "minItems": 2,
                    "maxItems": 10,
                },
            },
            "required": ["account_ids"],
            "additionalProperties": False,
        },
        handler=h.compare_accounts,
    ),
}


# 序列化版本（直接喂给 provider.chat(tools=...)）
ALL_TOOL_DEFS: list[ToolDef] = [t.definition for t in ALL_TOOLS.values()]


# ---------------------------------------------------------------------- #
# Dispatcher
# ---------------------------------------------------------------------- #
def execute_tool(call: ToolCall) -> dict[str, Any]:
    """根据 :class:`ToolCall` 执行对应 handler.

    永远不抛异常 —— 失败用 ``{"error": "...", "source": "..."}`` 返回，
    LLM 可以读到错误并自我纠正（or 用户可见）。
    """

    name = call.name
    entry = ALL_TOOLS.get(name)
    if entry is None:
        return {
            "error": f"未知工具: {name}",
            "source": "tool_registry",
            "available": list(ALL_TOOLS),
        }

    args = dict(call.arguments or {})

    # JSON Schema 校验（轻量）
    err = _validate_schema(args, entry.definition.schema)
    if err:
        return {"error": f"参数校验失败: {err}", "source": f"tool/{name}"}

    try:
        return entry.handler(args)
    except Exception as exc:  # noqa: BLE001
        logger.exception("工具 %s handler 抛异常", name)
        return {"error": f"工具内部异常: {exc!s}", "source": f"tool/{name}"}


# ---------------------------------------------------------------------- #
# 极简 JSON Schema 校验 —— 只做最关键的 type / required / pattern / enum
# ---------------------------------------------------------------------- #
def _validate_schema(args: dict[str, Any], schema: dict[str, Any]) -> str | None:
    """返回错误描述；通过返回 None.

    我们故意没引第三方 jsonschema 包：tool schema 受控、复杂度低，
    业务 handler 内部会再做一次类型转换 + 兜底，重复校验意义不大。
    """

    if schema.get("type") != "object":
        return None

    required = schema.get("required") or []
    for r in required:
        if r not in args:
            return f"缺少必填字段 {r}"

    props: dict[str, Any] = schema.get("properties") or {}
    for key, val in args.items():
        prop = props.get(key)
        if prop is None and not schema.get("additionalProperties", True):
            return f"未识别字段 {key}"
        if prop is None:
            continue
        t = prop.get("type")
        if t == "string" and not isinstance(val, str):
            return f"{key} 期望字符串，得到 {type(val).__name__}"
        if t == "integer" and not isinstance(val, int):
            return f"{key} 期望整数"
        if t == "array" and not isinstance(val, list):
            return f"{key} 期望数组"
        if t == "string" and prop.get("pattern"):
            import re

            if not re.match(prop["pattern"], val):
                return f"{key} 不匹配格式 {prop['pattern']}"
        if "enum" in prop and val not in prop["enum"]:
            return f"{key} 必须是 {prop['enum']} 之一"
    return None
