"""Provider 工厂 + 失败级联.

入口：

>>> provider = get_provider()                 # 单 provider，按 env 选
>>> provider = get_provider("openai")         # 强制指定
>>> chain = get_provider_chain()              # 多 provider 串联，前一个挂掉自动降级

环境变量：

- ``QT_LLM_PROVIDER``: 默认 provider 名（``deepseek`` / ``openai`` / ``qwen`` / ``mock``）
- ``QT_LLM_PROVIDER_CHAIN``: 用逗号分隔的级联顺序，覆盖默认 ``deepseek,qwen,openai``
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from typing import Any

from llm.provider.base import (
    ChatChunk,
    ChatResponse,
    LLMProvider,
    Message,
    ProviderError,
    ToolDef,
)
from llm.provider.mock import MockProvider

logger = logging.getLogger(__name__)


_PROVIDER_FACTORIES = {
    "mock": lambda: MockProvider(),
    "deepseek": lambda: _import("deepseek"),
    "openai": lambda: _import("openai"),
    "qwen": lambda: _import("qwen"),
}


def _import(name: str) -> LLMProvider:
    """惰性 import provider 模块（避免在 mock-only 环境也强制加载所有 SDK）."""

    if name == "deepseek":
        from llm.provider.deepseek import DeepSeekProvider

        return DeepSeekProvider()
    if name == "openai":
        from llm.provider.openai import OpenAIProvider

        return OpenAIProvider()
    if name == "qwen":
        from llm.provider.qwen import QwenProvider

        return QwenProvider()
    raise ProviderError(f"未知 provider: {name}", code="unknown_provider")


def get_provider(name: str | None = None) -> LLMProvider:
    """获取默认 provider.

    - 显式 ``name`` 给定 → 用该 provider（失败降级 mock）
    - 否则若 env ``QT_LLM_PROVIDER_CHAIN`` 设置 → 返回级联 :class:`_ProviderChain`
      （这是推荐的生产配置，单点失败自动降级）
    - 否则 → 单 provider（来自 ``QT_LLM_PROVIDER``，默认 ``deepseek``）
    """

    if name is None and os.getenv("QT_LLM_PROVIDER_CHAIN"):
        return get_provider_chain()

    n = (name or os.getenv("QT_LLM_PROVIDER") or "deepseek").strip().lower()
    if n not in _PROVIDER_FACTORIES:
        raise ProviderError(f"未知 provider: {n}", code="unknown_provider")
    try:
        return _PROVIDER_FACTORIES[n]()
    except ProviderError as exc:
        logger.warning("%s 初始化失败 (%s)，降级到 mock", n, exc)
        return MockProvider()


def get_provider_chain(names: list[str] | None = None) -> LLMProvider:
    """多 provider 串联：依次尝试，失败自动尝试下一个；全部失败抛.

    与 `LLMProvider` Protocol 兼容（伪装成单个 provider）.
    """

    if names is None:
        raw = os.getenv("QT_LLM_PROVIDER_CHAIN") or "deepseek,qwen,openai"
        names = [n.strip().lower() for n in raw.split(",") if n.strip()]
    return _ProviderChain(names)


class _ProviderChain:
    """级联 provider —— chat() 失败自动 try 下一个."""

    name = "chain"

    def __init__(self, names: list[str]) -> None:
        self._names = names
        self._cache: dict[str, LLMProvider] = {}

    def _get(self, name: str) -> LLMProvider | None:
        if name in self._cache:
            return self._cache[name]
        try:
            p = _PROVIDER_FACTORIES[name]()
            self._cache[name] = p
            return p
        except (ProviderError, KeyError) as exc:
            logger.info("provider %s 不可用: %s", name, exc)
            return None

    def chat(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDef] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2000,
        json_schema: dict[str, Any] | None = None,
    ) -> ChatResponse:
        last_err: Exception | None = None
        for name in self._names:
            p = self._get(name)
            if p is None:
                continue
            try:
                return p.chat(
                    messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_schema=json_schema,
                )
            except ProviderError as exc:
                last_err = exc
                logger.warning("chain provider %s 失败 (%s)，尝试下一个", name, exc)
                # 在 chain 模式下，任何 provider 错误都自动尝试下一个；
                # 业务侧错误（4xx）也可能是「这个 provider 配置 / 账户问题」，
                # 不应阻止后续尝试。只在所有 provider 都失败时才向上抛.
                continue
        raise ProviderError(
            f"所有 provider ({', '.join(self._names)}) 均不可用: {last_err}",
            code="all_failed",
        )

    def chat_stream(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDef] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2000,
    ) -> Iterator[ChatChunk]:
        last_err: Exception | None = None
        for name in self._names:
            p = self._get(name)
            if p is None:
                continue
            try:
                yield from p.chat_stream(
                    messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                return
            except ProviderError as exc:
                last_err = exc
                logger.warning("chain stream %s 失败 (%s)，尝试下一个", name, exc)
                continue
        raise ProviderError(
            f"所有 provider 流式均不可用: {last_err}",
            code="all_failed",
        )
