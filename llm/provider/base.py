"""LLM Provider 抽象 —— 定义 :class:`LLMProvider` Protocol 和共享数据类型.

这一层故意做得很薄：
- 只定义 chat / chat_stream + 工具调用 schema
- 不绑死任何 provider 的字段（OpenAI / DeepSeek / 千问的入参出参 90% 一样）
- ChatResponse 里直接把成本算好，业务层不用关心模型与价格
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


# ---------------------------------------------------------------------- #
# 异常
# ---------------------------------------------------------------------- #
class ProviderError(Exception):
    """Provider 调用失败的统一异常 —— 上层根据 ``code`` 区分降级策略."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "provider_error",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


# ---------------------------------------------------------------------- #
# 工具调用
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class ToolCall:
    """LLM 决定调用某工具时返回的 call descriptor.

    与 OpenAI 的 ``tool_calls[*]`` 对齐：

    - ``id``: provider 给的唯一 id，回填工具结果时必填
    - ``name``: 工具 id（与 :class:`ToolDef.id` 对应）
    - ``arguments``: 工具入参（已解析为 dict；provider 给的是字符串 JSON 时本层负责 ``json.loads``）
    """

    id: str
    name: str
    arguments: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "arguments": dict(self.arguments)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ToolCall:
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            arguments=dict(data.get("arguments") or {}),
        )


@dataclass(frozen=True)
class ToolDef:
    """工具定义 —— 注册到 registry 后由 provider 序列化交给 LLM."""

    id: str
    description: str
    schema: dict[str, Any]  # JSON Schema (object)

    def to_openai_tool(self) -> dict[str, Any]:
        """转成 OpenAI / DeepSeek 期望的 ``tools=[...]`` 入参格式."""

        return {
            "type": "function",
            "function": {
                "name": self.id,
                "description": self.description,
                "parameters": self.schema,
            },
        }


# ---------------------------------------------------------------------- #
# 消息
# ---------------------------------------------------------------------- #
Role = Literal["system", "user", "assistant", "tool"]


@dataclass
class Message:
    """对话消息 —— 与 OpenAI Chat Completions 一致.

    role='tool' 必须填 ``tool_call_id`` 和 ``name``；
    role='assistant' 触发工具时 ``tool_calls`` 非空；
    其它情况这两组字段为空。
    """

    role: Role
    content: str
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None

    def to_provider_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            out["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {
                        "name": c.name,
                        "arguments": json.dumps(c.arguments, ensure_ascii=False),
                    },
                }
                for c in self.tool_calls
            ]
        if self.tool_call_id:
            out["tool_call_id"] = self.tool_call_id
        if self.name:
            out["name"] = self.name
        return out


# ---------------------------------------------------------------------- #
# 响应
# ---------------------------------------------------------------------- #
@dataclass
class ChatResponse:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_yuan: float = 0.0
    model: str = ""
    finish_reason: str = "stop"  # stop | tool_calls | length | content_filter | error


@dataclass
class ChatChunk:
    """流式输出 chunk —— 三种类型择一非空."""

    delta: str = ""  # 文本增量
    tool_call: ToolCall | None = None  # 完整的工具调用（流式拼好后才发）
    done: bool = False
    finish_reason: str | None = None


# ---------------------------------------------------------------------- #
# Protocol
# ---------------------------------------------------------------------- #
class LLMProvider(Protocol):
    """所有 provider 必须实现的接口."""

    name: str
    """Provider 短名（``deepseek`` / ``openai`` / ``mock``）—— 用于日志、计费."""

    def chat(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDef] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2000,
        json_schema: dict[str, Any] | None = None,
    ) -> ChatResponse: ...

    def chat_stream(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDef] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2000,
    ) -> Iterator[ChatChunk]: ...
