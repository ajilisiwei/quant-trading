"""Mock provider —— 用于单测 / 离线环境.

通过 :class:`MockProvider` 的 ``script`` 注入预设回复序列：

>>> mp = MockProvider(script=[
...     ChatResponse(content="hi", model="mock"),
...     ChatResponse(content="bye", model="mock"),
... ])
>>> mp.chat([Message(role="user", content="x")]).content
'hi'
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from llm.provider.base import (
    ChatChunk,
    ChatResponse,
    Message,
    ToolDef,
)


class MockProvider:
    """可预设响应的离线 provider."""

    name = "mock"

    def __init__(self, script: list[ChatResponse] | None = None) -> None:
        self._script = list(script or [])
        self._idx = 0
        self.call_log: list[tuple[list[Message], list[ToolDef] | None]] = []

    def push(self, response: ChatResponse) -> None:
        self._script.append(response)

    def chat(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDef] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2000,
        json_schema: dict[str, Any] | None = None,
    ) -> ChatResponse:
        self.call_log.append((list(messages), list(tools or []) or None))
        if self._idx >= len(self._script):
            return ChatResponse(content="", model="mock", finish_reason="stop")
        resp = self._script[self._idx]
        self._idx += 1
        return resp

    def chat_stream(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDef] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2000,
    ) -> Iterator[ChatChunk]:
        resp = self.chat(messages, tools=tools, temperature=temperature, max_tokens=max_tokens)
        if resp.content:
            yield ChatChunk(delta=resp.content)
        for tc in resp.tool_calls:
            yield ChatChunk(tool_call=tc)
        yield ChatChunk(done=True, finish_reason=resp.finish_reason)
