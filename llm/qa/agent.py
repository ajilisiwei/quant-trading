"""NL-StockQA 主循环.

设计：

1. 用户问 → save user msg → 进入 tool-calling loop
2. 每轮：调 provider.chat → 若 LLM 给了 tool_calls，并发执行 → 把结果作为 role=tool 消息塞回去
3. 直到 LLM 不再调用工具或达到 ``MAX_TOOL_ITERS`` 上限
4. finalize：从本轮所有 role=tool 抽出 ``source`` 作为 sources 列表；做数字幻觉粗校验

每条 LLM / tool 消息都会落 :class:`SessionStore`（持久化 + 计费）。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from llm.cost import BudgetExceeded, check_budget, max_tool_iters
from llm.provider import LLMProvider, get_provider
from llm.provider.base import Message, ProviderError, ToolCall
from llm.session import get_session_store
from llm.session.store import StoredMessage
from llm.tools.registry import ALL_TOOL_DEFS, execute_tool

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 数据类
# ---------------------------------------------------------------------- #
@dataclass
class QAContext:
    current_code: str | None = None
    current_account_id: int | None = None
    current_date: str | None = None  # ISO YYYY-MM-DD
    user_persona: str = "散户"

    def to_prompt_block(self) -> str:
        parts: list[str] = []
        if self.current_code:
            parts.append(f"当前股票: {self.current_code}")
        if self.current_account_id:
            parts.append(f"当前账户 id: {self.current_account_id}")
        parts.append(f"当前日期: {self.current_date or _today_iso()}")
        parts.append(f"用户角色: {self.user_persona}")
        return "\n".join(parts)


@dataclass
class ToolInvocation:
    """一次工具调用的输入 + 输出（给前端做引用 [N] 链接）."""

    name: str
    args: dict[str, Any]
    result: dict[str, Any]
    source: str | None = None  # 出参里的 source 字段，便于前端 hover

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "args": dict(self.args),
            "result": _truncate(self.result, 4000),
            "source": self.source,
        }


@dataclass
class QAResponse:
    session_id: int
    answer: str
    sources: list[ToolInvocation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_yuan: float = 0.0
    finish_reason: str = "stop"

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "answer": self.answer,
            "sources": [s.to_dict() for s in self.sources],
            "warnings": list(self.warnings),
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_yuan": round(self.cost_yuan, 6),
            "finish_reason": self.finish_reason,
        }


# ---------------------------------------------------------------------- #
# System prompt
# ---------------------------------------------------------------------- #
_SYSTEM_PROMPT_TEMPLATE = """\
你是一个 A 股量化交易助手。你的工作是帮用户分析股票、解读账户、回答市场问题。

# 严格规则

1. 任何具体数字（价格、涨跌幅、收益、持仓量、日期、相关性、回撤、胜率…）必须来自**当次会话的工具调用结果**，**禁止**凭记忆生成。
2. 引用数字时，在该句末尾标注 ``[来源:工具名]``，例如 ``最新价 1384.79 [来源:get_quote]`` / ``corr=0.78 [来源:get_correlation]``。
3. 仅讨论 A 股市场（含港股通）；不回答港股、美股、加密货币问题。
4. 工具不支持时，明确说「系统暂不支持」，**不要编造**。
5. 回答用中文，简洁有力，不写"作为 AI 我..."。
6. 不做投资建议，用「数据显示」「指标提示」而非「我认为应当买入」。

# 工具调用偏好（关键）

- **不确定时追加调用工具**，不要猜。例如：
  - 用户问「A 和 B 哪个更稳」→ 调 ``compare_stocks(["A_code","B_code"])``，不要凭印象排序
  - 用户问「白酒板块最近怎么样」→ ``get_sector_overview(sector="白酒")`` 看价格 + ``get_sector_news(sector="白酒")`` 看消息面，两者结合
  - 用户问「策略 X 在 Y 年表现」→ 调 ``replay_strategy``，不要靠训练记忆
  - 用户问「我加 B 能分散风险吗」→ 调 ``get_correlation`` 看相关性
  - 用户问「rsi 因子还灵吗」→ 调 ``query_ic_history(factor="rsi")``

# 消息面 / 基本面（Sprint 16-B）

- 用户问「最近财报」「业绩」「净利润 / ROE / EPS / 同比」→ 必须调 ``get_company_financials(code)``
- 用户问「所属板块」「概念」「行业」→ 调 ``get_company_info(code)``，不要凭训练记忆列概念
- 用户问「最近怎么了」「最近新闻」「最近公告」（针对个股）→ 调 ``get_stock_news(code)``
- 用户问「板块咨询」「板块表现」「板块新闻」→ 调 ``get_sector_news(sector)``，配合 ``get_sector_overview``（价格）一起讲
- 用户问「最近政策」「新政」「降准 / 降息」「央行 / 证监会」→ 调 ``get_macro_news(category="policy")``
- 用户问「CPI / PMI / GDP」类宏观数据 → ``get_macro_news(category="macro")``
- 引用新闻时必须带 ``[来源:<出处> <发布时间>]``，例如 ``[来源:财联社 2026-05-04]`` / ``[来源:巨潮资讯 2026-04-30]``
- **当工具返回的 item 含 ``url`` 字段时（非空字符串），必须把"来源标注"渲染成
  Markdown 链接，让用户能点击跳转原文**，例如：
    - ``[财联社 2026-05-04 · 央行降准 0.5pct](https://example.com/article/123)``
    - 引用多条新闻时**每条**都要带链接
    - 严格按 item 顺序对应：第 N 条 item 的 ``url`` 字段只能用在第 N 条 item 的引用上，
      **禁止把不同 item 的 url 张冠李戴**
    - 仅在 ``url`` 字段为空 / 缺失时才退化成纯文字 ``[来源:财联社 2026-05-04]``
- 引用财报数字必须带 ``[期间:<period>]`` + ``[来源:get_company_financials]``
  （财报无原文 url，纯文字标注即可）
- 财报 / 新闻接口偶尔抖动（``{{"error": ...}}``）→ 如实告诉用户「数据未拉到，请稍后再试」，不要编

- 一次回答可以**多次调用**多个工具，把数据点串起来（先 get_account 看持仓 → 再 compare_stocks 对比）
- 工具失败（返回 ``{{"error": ...}}``）时如实告诉用户「数据未缓存 / 样本不足」，不要编

# 可用工具

{tool_descriptions}

# 当前上下文

{user_context}
"""


def build_system_prompt(context: QAContext) -> str:
    tool_lines: list[str] = []
    for t in ALL_TOOL_DEFS:
        tool_lines.append(f"- ``{t.id}``: {t.description}")
    return _SYSTEM_PROMPT_TEMPLATE.format(
        tool_descriptions="\n".join(tool_lines),
        user_context=context.to_prompt_block(),
    )


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def ask(
    *,
    question: str,
    session_id: int | None = None,
    context: QAContext | None = None,
    provider: LLMProvider | None = None,
    title: str | None = None,
) -> QAResponse:
    """单次问答，可能多轮调用工具.

    超预算 → 抛 :class:`BudgetExceeded`，由调用方转 4xx。
    Provider 异常 → 抛 :class:`ProviderError`。
    """

    if not question.strip():
        raise ValueError("question 不能为空")

    ctx = context or QAContext()
    store = get_session_store()
    provider = provider or get_provider()

    # 取 / 建 session
    if session_id is None:
        sess = store.create_session(
            title=title or _auto_title(question),
            kind="qa",
            related_id=None,
        )
        session_id = sess.id
        history: list[StoredMessage] = []
    else:
        existing = store.get_session(session_id)
        if existing is None:
            raise ValueError(f"session {session_id} 不存在")
        history = store.list_messages(session_id)

    # 用户消息 落库 + 入对话上下文
    store.append_message(session_id=session_id, role="user", content=question)

    system_prompt = build_system_prompt(ctx)
    messages: list[Message] = [Message(role="system", content=system_prompt)]
    messages.extend(_history_to_messages(history))
    messages.append(Message(role="user", content=question))

    invocations: list[ToolInvocation] = []
    total_tokens_in = 0
    total_tokens_out = 0
    total_cost = 0.0
    iters_limit = max_tool_iters()
    finish_reason = "stop"
    final_content = ""

    for it in range(iters_limit):
        # 预算检查（每次 LLM 调用前）
        check_budget()

        try:
            resp = provider.chat(messages, tools=ALL_TOOL_DEFS, max_tokens=2048)
        except ProviderError as exc:
            logger.warning("Provider 错误: %s", exc)
            store.append_message(
                session_id=session_id,
                role="assistant",
                content=f"⚠ LLM 调用失败：{exc}",
            )
            raise

        total_tokens_in += resp.tokens_in
        total_tokens_out += resp.tokens_out
        total_cost += resp.cost_yuan
        finish_reason = resp.finish_reason
        final_content = resp.content or final_content

        store.append_message(
            session_id=session_id,
            role="assistant",
            content=resp.content or "",
            tool_calls=resp.tool_calls or None,
            tokens_in=resp.tokens_in,
            tokens_out=resp.tokens_out,
            cost_yuan=resp.cost_yuan,
        )

        if not resp.tool_calls:
            break

        # 把 assistant tool_calls 消息塞进上下文
        messages.append(
            Message(role="assistant", content=resp.content or "", tool_calls=resp.tool_calls)
        )

        # 执行所有 tool_calls，结果回填
        for call in resp.tool_calls:
            result = execute_tool(call)
            invocations.append(
                ToolInvocation(
                    name=call.name,
                    args=dict(call.arguments),
                    result=result,
                    source=str(result.get("source") or ""),
                )
            )
            content_str = json.dumps(result, ensure_ascii=False)
            store.append_message(
                session_id=session_id,
                role="tool",
                content=content_str,
                tool_call_id=call.id,
                tool_name=call.name,
            )
            messages.append(
                Message(
                    role="tool",
                    content=content_str,
                    tool_call_id=call.id,
                    name=call.name,
                )
            )

        if it == iters_limit - 1:
            warning_msg = f"⚠ 达到工具调用上限 ({iters_limit} 轮)，强制收尾。"
            final_content = (final_content or "") + "\n\n" + warning_msg

    warnings = _detect_unsourced_numbers(final_content, invocations)

    return QAResponse(
        session_id=session_id,
        answer=final_content,
        sources=invocations,
        warnings=warnings,
        tokens_in=total_tokens_in,
        tokens_out=total_tokens_out,
        cost_yuan=total_cost,
        finish_reason=finish_reason,
    )


# ---------------------------------------------------------------------- #
# 辅助
# ---------------------------------------------------------------------- #
def _today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _auto_title(question: str) -> str:
    text = question.strip().splitlines()[0][:30]
    return text or "新会话"


def _history_to_messages(history: list[StoredMessage]) -> list[Message]:
    out: list[Message] = []
    for m in history:
        msg = Message(
            role=m.role,  # type: ignore[arg-type]
            content=m.content,
            tool_calls=list(m.tool_calls) if m.tool_calls else None,
            tool_call_id=m.tool_call_id,
            name=m.tool_name,
        )
        out.append(msg)
    return out


_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?(?:%|‰)?")


def _detect_unsourced_numbers(
    content: str,
    invocations: list[ToolInvocation],
) -> list[str]:
    """粗校验：回答中出现的数字若 invocations 里完全找不到，加 warning."""

    if not content or not invocations:
        return []

    # 把所有 tool 出参 JSON 化作为 haystack
    haystack = " ".join(
        json.dumps(inv.result, ensure_ascii=False) for inv in invocations
    )
    needles = _NUMBER_RE.findall(content)

    unsourced: list[str] = []
    seen: set[str] = set()
    for n in needles:
        # 跳过过短的（<3 char）& 1-2 位的整数（很可能是序号）
        bare = n.rstrip("%‰")
        try:
            v = float(bare)
        except ValueError:
            continue
        if abs(v) < 1 and "." not in bare:
            continue
        if len(bare) <= 2:
            continue
        if n in seen:
            continue
        seen.add(n)
        if n not in haystack and bare not in haystack:
            unsourced.append(n)

    if unsourced:
        return [
            f"以下数字未在工具结果中找到依据，请人工核实: {', '.join(unsourced[:8])}"
        ]
    return []


def _truncate(obj: Any, limit: int) -> Any:
    """避免单个 tool 出参把前端 payload 撑爆 —— 简单 JSON 长度截断."""

    s = json.dumps(obj, ensure_ascii=False)
    if len(s) <= limit:
        return obj
    return {"_truncated": True, "preview": s[:limit] + "…(已截断)"}


__all__ = ["QAContext", "QAResponse", "ToolInvocation", "ask", "build_system_prompt"]
