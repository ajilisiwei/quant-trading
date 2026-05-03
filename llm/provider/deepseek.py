"""DeepSeek provider —— 调用 DeepSeek-Chat / DeepSeek-Reasoner.

DeepSeek API 与 OpenAI Chat Completions 协议完全兼容，所以这一层很薄：
- 直接走 ``httpx`` POST `/chat/completions`
- 工具调用、stream 两端格式与 OpenAI 一致

为了避免硬绑 ``openai`` SDK，这里手写 HTTP（保留 mock 测试空间）。
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx

from llm.provider.base import (
    ChatChunk,
    ChatResponse,
    Message,
    ProviderError,
    ToolCall,
    ToolDef,
)
from llm.provider.pricing import cost_for

logger = logging.getLogger(__name__)


@dataclass
class DeepSeekConfig:
    api_key: str
    base_url: str = "https://api.deepseek.com"
    model_chat: str = "deepseek-chat"
    model_reasoning: str = "deepseek-reasoner"
    timeout_seconds: float = 60.0


class DeepSeekProvider:
    """DeepSeek 实现 —— 同时作为 OpenAI / Qwen 的基类（协议同源）."""

    name = "deepseek"

    def __init__(self, config: DeepSeekConfig | None = None) -> None:
        self.config = config or _load_config_from_env()
        if not self.config.api_key:
            raise ProviderError(
                "QT_DEEPSEEK_KEY 未配置；在 .env 中设置或切到 mock provider",
                code="missing_api_key",
            )
        # 子类可覆盖此 key 用于计费表查找
        self._provider_key = "deepseek"
        # 优先信任环境变量代理（mac 开发机普遍走 SOCKS5 / HTTP 代理出墙）；
        # 若 socksio 未安装导致 SOCKS 代理无法初始化，自动降级 trust_env=False。
        try:
            self._client = httpx.Client(timeout=self.config.timeout_seconds)
        except ImportError as exc:
            logger.warning(
                "httpx 代理初始化失败 (%s)；回退到 trust_env=False",
                exc,
            )
            self._client = httpx.Client(
                timeout=self.config.timeout_seconds,
                trust_env=False,
            )

    # ------------------------------------------------------------------ #
    # chat
    # ------------------------------------------------------------------ #
    def chat(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDef] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2000,
        json_schema: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> ChatResponse:
        model_name = model or self.config.model_chat
        body: dict[str, Any] = {
            "model": model_name,
            "messages": [m.to_provider_dict() for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools:
            body["tools"] = [t.to_openai_tool() for t in tools]
            body["tool_choice"] = "auto"
        if json_schema is not None:
            body["response_format"] = {"type": "json_object"}

        try:
            r = self._client.post(
                f"{self.config.base_url}/chat/completions",
                headers=self._auth_headers(),
                json=body,
            )
            r.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ProviderError(
                f"{self.name} HTTP {exc.response.status_code}: {exc.response.text[:200]}",
                code="http_error",
                retryable=exc.response.status_code in (429, 500, 502, 503, 504),
            ) from exc
        except httpx.RequestError as exc:  # 网络异常
            raise ProviderError(
                f"{self.name} 网络异常: {exc}", code="network", retryable=True,
            ) from exc

        data = r.json()
        return _parse_response(data, model_name, provider_key=self._provider_key)

    # ------------------------------------------------------------------ #
    # stream
    # ------------------------------------------------------------------ #
    def chat_stream(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDef] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2000,
        model: str | None = None,
    ) -> Iterator[ChatChunk]:
        model_name = model or self.config.model_chat
        body: dict[str, Any] = {
            "model": model_name,
            "messages": [m.to_provider_dict() for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            body["tools"] = [t.to_openai_tool() for t in tools]
            body["tool_choice"] = "auto"

        # 累积 tool_call（DeepSeek / OpenAI 流式按 index 切片发）
        partial_calls: dict[int, dict[str, Any]] = {}
        finish_reason: str | None = None

        try:
            with self._client.stream(
                "POST",
                f"{self.config.base_url}/chat/completions",
                headers=self._auth_headers(),
                json=body,
            ) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    fr = choices[0].get("finish_reason")
                    if fr:
                        finish_reason = fr

                    if "content" in delta and delta["content"]:
                        yield ChatChunk(delta=delta["content"])

                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index", 0)
                        slot = partial_calls.setdefault(
                            idx, {"id": "", "name": "", "arguments": ""}
                        )
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] = fn["name"]
                        if fn.get("arguments"):
                            slot["arguments"] += fn["arguments"]
        except httpx.HTTPStatusError as exc:
            raise ProviderError(
                f"{self.name} stream HTTP {exc.response.status_code}",
                code="http_error",
                retryable=exc.response.status_code in (429, 500, 502, 503, 504),
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderError(
                f"{self.name} stream 网络异常: {exc}", code="network", retryable=True,
            ) from exc

        # 把累积的工具调用一次性 emit
        for slot in partial_calls.values():
            try:
                args = json.loads(slot["arguments"]) if slot["arguments"] else {}
            except json.JSONDecodeError:
                args = {"_raw": slot["arguments"]}
            yield ChatChunk(
                tool_call=ToolCall(id=slot["id"], name=slot["name"], arguments=args)
            )
        yield ChatChunk(done=True, finish_reason=finish_reason)

    # ------------------------------------------------------------------ #
    # 内部
    # ------------------------------------------------------------------ #
    def _auth_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }


# ---------------------------------------------------------------------- #
# 辅助
# ---------------------------------------------------------------------- #
def _load_config_from_env() -> DeepSeekConfig:
    return DeepSeekConfig(
        api_key=os.getenv("QT_DEEPSEEK_KEY", ""),
        base_url=os.getenv("QT_DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        model_chat=os.getenv("QT_DEEPSEEK_MODEL_CHAT", "deepseek-chat"),
        model_reasoning=os.getenv("QT_DEEPSEEK_MODEL_REASON", "deepseek-reasoner"),
    )


def _parse_response(
    data: dict[str, Any], model: str, *, provider_key: str = "deepseek"
) -> ChatResponse:
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError("DeepSeek 返回 choices 为空", code="empty_response")
    msg = choices[0].get("message") or {}
    content = msg.get("content") or ""
    finish_reason = choices[0].get("finish_reason") or "stop"

    raw_tool_calls = msg.get("tool_calls") or []
    tool_calls: list[ToolCall] = []
    for tc in raw_tool_calls:
        fn = tc.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {"_raw": fn.get("arguments")}
        tool_calls.append(
            ToolCall(id=str(tc.get("id") or ""), name=str(fn.get("name") or ""), arguments=args)
        )

    usage = data.get("usage") or {}
    tokens_in = int(usage.get("prompt_tokens") or 0)
    tokens_out = int(usage.get("completion_tokens") or 0)
    cost = cost_for(provider_key, model, tokens_in, tokens_out)

    return ChatResponse(
        content=content,
        tool_calls=tool_calls,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_yuan=cost,
        model=model,
        finish_reason=finish_reason,
    )
