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
    # ─── Sprint 15 M3 —— 5 个分析 / 对比类工具 ────────────────────────── #
    "compare_stocks": make_tool(
        id="compare_stocks",
        description=(
            "对比 2~10 只股票同区间表现（return / vol / max_dd / sharpe，按收益排序）。"
            "用户问「A 和 B 哪个更稳 / 谁回撤大 / 表现更好」时**必须**调，不要猜。"
        ),
        schema={
            "type": "object",
            "properties": {
                "codes": {
                    "type": "array",
                    "items": {"type": "string", "pattern": "^[0-9]{6}$"},
                    "minItems": 2,
                    "maxItems": 10,
                    "description": "≥2 只 6 位 A 股代码",
                },
                "days": {
                    "type": "integer",
                    "minimum": 20,
                    "maximum": 500,
                    "default": 60,
                    "description": "回看天数；默认 60",
                },
            },
            "required": ["codes"],
            "additionalProperties": False,
        },
        handler=h.compare_stocks,
    ),
    "get_sector_overview": make_tool(
        id="get_sector_overview",
        description=(
            "watchlist 里各行业近 N 日表现汇总（avg return + 龙头 / 落后股）。"
            "用户问「白酒板块怎么样 / 哪个行业最强 / xx 板块龙头是谁」时调。"
            "传入 ``sector`` 可只看该行业；不传则全部行业按平均收益降序。"
        ),
        schema={
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 5, "maximum": 250, "default": 30},
                "sector": {"type": "string", "description": "可选：仅看该行业（如「电池」「白酒」）"},
            },
            "additionalProperties": False,
        },
        handler=h.get_sector_overview,
    ),
    "query_ic_history": make_tool(
        id="query_ic_history",
        description=(
            "查单个因子的 IC 历史时序，回答「这个因子最近还灵不灵」。"
            "verdict 直接给「有效 / 边际 / 失效」结论。"
            "用户问「rsi 因子还能用吗 / 趋势因子最近表现」时必须调，不要凭印象。"
        ),
        schema={
            "type": "object",
            "properties": {
                "factor": {
                    "type": "string",
                    "description": "因子名（trend / rsi / macd / volume / bias / structure 等）",
                },
                "last_n_periods": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 24,
                    "default": 6,
                    "description": "看最近 N 期（默认 6 期 ≈ 半年）",
                },
            },
            "required": ["factor"],
            "additionalProperties": False,
        },
        handler=h.query_ic_history,
    ),
    "get_correlation": make_tool(
        id="get_correlation",
        description=(
            "两只股票最近 N 天日收益的相关系数 + beta_a_on_b（A 对 B 的回归系数）。"
            "verdict 给「高度相关 / 中度 / 低 / 无关 / 负相关」分级。"
            "用户问「A 和 B 走势像不像 / 加 B 能分散风险吗 / 对冲价值」时调。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code_a": {"type": "string", "pattern": "^[0-9]{6}$"},
                "code_b": {"type": "string", "pattern": "^[0-9]{6}$"},
                "days": {"type": "integer", "minimum": 20, "maximum": 500, "default": 60},
            },
            "required": ["code_a", "code_b"],
            "additionalProperties": False,
        },
        handler=h.get_correlation,
    ),
    "replay_strategy": make_tool(
        id="replay_strategy",
        description=(
            "对话里直接跑一段 mini-backtest：``code × strategy_id × [start, end]``，"
            "返回 total_return / vs Buy&Hold alpha / 胜率 / 前后各 5 笔成交。"
            "用户问「sma_cross 在 600519 上 2025 年表现」「dsl_5 在 002245 跑过吗」时调，"
            "不要凭训练数据回答。strategy_id 可用 ``/api/strategies`` 取（含 sma_cross / mean_reversion / "
            "rsi_reversal / macd / donchian / dsl_<id>）。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {"type": "string", "pattern": "^[0-9]{6}$"},
                "strategy_id": {"type": "string"},
                "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                "end_date": {"type": "string", "description": "YYYY-MM-DD"},
                "initial_cash": {
                    "type": "integer",
                    "minimum": 10000,
                    "maximum": 10000000,
                    "default": 100000,
                },
            },
            "required": ["code", "strategy_id", "start_date", "end_date"],
            "additionalProperties": False,
        },
        handler=h.replay_strategy,
    ),
    # ─── Sprint 16-B  消息面 / 财报类工具 (5 个) ──────────────────────── #
    "get_company_financials": make_tool(
        id="get_company_financials",
        description=(
            "获取一只 A 股最近 4 期财报核心指标（营收 / 净利润 / EPS / ROE / 毛利率 / 净利率 + 同比增速）。"
            "用户问「茅台最近一份财报」「002594 的业绩」「ROE 多少」时**必须调用**，禁止凭训练记忆。"
            "返回字段带 ``period`` (YYYY-MM-DD) + ``source``，回答时引用要标注期间."
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "pattern": "^[0-9]{6}$",
                    "description": "6 位股票代码",
                },
            },
            "required": ["code"],
            "additionalProperties": False,
        },
        handler=h.get_company_financials,
    ),
    "get_company_info": make_tool(
        id="get_company_info",
        description=(
            "获取一只 A 股的基本资料（行业 / 上市日 / 总市值 / 总股本）+ 所属概念板块列表。"
            "用户问「002245 蔚蓝锂芯所属概念有哪些」「茅台属于什么行业」时调用，"
            "不要凭训练记忆列举板块（板块名称 / 成分会变化）。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "pattern": "^[0-9]{6}$",
                    "description": "6 位股票代码",
                },
            },
            "required": ["code"],
            "additionalProperties": False,
        },
        handler=h.get_company_info,
    ),
    "get_sector_news": make_tool(
        id="get_sector_news",
        description=(
            "拉某个行业 / 板块 / 概念 最近 N 天的新闻资讯。"
            "用户问「白酒板块最近怎么样」「电池板块有什么新闻」时**必须调用**。"
            "结合 ``get_sector_overview``（价格表现）+ 本工具（消息面）一起回答，更全面。"
        ),
        schema={
            "type": "object",
            "properties": {
                "sector": {
                    "type": "string",
                    "description": "板块 / 概念名（如 \"白酒\" / \"锂电池\" / \"光伏\"）",
                },
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 30,
                    "default": 7,
                    "description": "回看天数；默认 7 天",
                },
            },
            "required": ["sector"],
            "additionalProperties": False,
        },
        handler=h.get_sector_news,
    ),
    "get_macro_news": make_tool(
        id="get_macro_news",
        description=(
            "拉宏观 / 政策 / 行业 类最近 N 天财经头条（财联社主流）。"
            "category 取 ``policy`` / ``macro`` / ``industry``：政策（央行降准 / 财政刺激）/ "
            "宏观数据（GDP / CPI / PMI）/ 行业政策（白皮书 / 规划）。"
            "用户问「最近有什么新政」「央行最近怎么了」「最近 CPI 多少」时调用。"
        ),
        schema={
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": ["policy", "macro", "industry"],
                    "default": "policy",
                    "description": "类别：policy 政策 / macro 宏观数据 / industry 行业政策",
                },
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 30,
                    "default": 7,
                },
            },
            "additionalProperties": False,
        },
        handler=h.get_macro_news,
    ),
    "get_stock_news": make_tool(
        id="get_stock_news",
        description=(
            "拉某只 A 股最近 N 天的资讯 + 公告（个股新闻 + 巨潮公告）。"
            "用户问「600519 最近怎么了」「002594 有什么新闻」「最近公告」时**必须调用**，"
            "禁止凭训练记忆列举新闻 / 公告（时间会过期）。每条带 ``publish_at`` + ``source`` + 可选 ``url``。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "pattern": "^[0-9]{6}$",
                    "description": "6 位股票代码",
                },
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 30,
                    "default": 7,
                },
            },
            "required": ["code"],
            "additionalProperties": False,
        },
        handler=h.get_stock_news,
    ),
    # ------------------------------------------------------------------ #
    # Sprint 18 · 板块热点 / 业绩预告 / 重大公告
    # ------------------------------------------------------------------ #
    "get_hot_sectors": make_tool(
        id="get_hot_sectors",
        description=(
            "**全市场**板块涨跌排行 + 资金流入榜（行业 + 概念两类）。"
            "用户问「今天哪些板块涨得好」「热门概念」「机构在炒什么」时**必须调用**，"
            "返回 top N 涨幅、bottom N 跌幅、领涨股、净流入资金。"
            "禁止凭训练记忆回答板块行情，必须当场拉。"
        ),
        schema={
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["industry", "concept", "both"],
                    "default": "both",
                    "description": "industry=行业板块；concept=概念板块；both=两个都拉",
                },
                "top": {
                    "type": "integer",
                    "minimum": 3,
                    "maximum": 30,
                    "default": 10,
                    "description": "每类返回 top N 涨幅 + bottom N 跌幅",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
        handler=h.get_hot_sectors,
    ),
    "get_earnings_forecast": make_tool(
        id="get_earnings_forecast",
        description=(
            "拉取**最近一期**业绩预告 + 业绩快报。"
            "用户问「业绩预增」「净利润同比」「业绩预告」「这家公司业绩怎么样」时调用。"
            "传 code = 单股；不传 = 全市场最新一批（披露季节非常有用）。"
            "返回 预告类型（预增/预减/扭亏/首亏/续亏）+ 变动幅度 + 原因摘要。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "pattern": "^[0-9]{6}$",
                    "description": "6 位股票代码（可选；不传 = 全市场）",
                },
                "period": {
                    "type": "string",
                    "pattern": "^[0-9]{8}$",
                    "description": (
                        "YYYYMMDD 季度末（可选；不传 = 自动推断最近一期，"
                        "如 20260331 = 一季报、20260630 = 半年报）"
                    ),
                },
            },
            "required": [],
            "additionalProperties": False,
        },
        handler=h.get_earnings_forecast,
    ),
    "get_stock_announcements": make_tool(
        id="get_stock_announcements",
        description=(
            "近 N 天单只股票**重大公告**，按 7 大类聚合："
            "财报 / 分红配股 / 股东变动 / 重大事项（停复牌/ST/收购/控股权）/ "
            "人事变动 / 调研活动 / 其他。"
            "用户问「最近有什么公告」「股东减持没」「收购重组」「有没有 ST 风险」时调用，"
            "覆盖比 ``get_stock_news`` 的合并视图更结构化（每条带 ``category`` 字段）。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "pattern": "^[0-9]{6}$",
                    "description": "6 位股票代码",
                },
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 180,
                    "default": 30,
                },
                "category": {
                    "type": "string",
                    "enum": [
                        "财报", "分红配股", "股东变动", "重大事项",
                        "人事变动", "调研活动", "其他",
                    ],
                    "description": "可选；只看某一类（不传 = 全部）",
                },
            },
            "required": ["code"],
            "additionalProperties": False,
        },
        handler=h.get_stock_announcements,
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
