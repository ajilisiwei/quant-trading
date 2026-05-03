"""OpenAI provider —— gpt-4o-mini / gpt-4o.

API 与 DeepSeek 完全兼容（OpenAI Chat Completions 协议），
直接复用 :class:`DeepSeekProvider` 的实现，仅换 base_url + 计费 key.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from llm.provider.base import ProviderError
from llm.provider.deepseek import DeepSeekConfig, DeepSeekProvider


@dataclass
class OpenAIConfig(DeepSeekConfig):
    """与 DeepSeekConfig 同形，仅默认值不同."""


class OpenAIProvider(DeepSeekProvider):
    """OpenAI gpt-4o 系列 provider —— 走 OpenAI 公开 API 兼容协议."""

    name = "openai"

    def __init__(self, config: OpenAIConfig | None = None) -> None:
        config = config or _load_config_from_env()
        if not config.api_key:
            raise ProviderError(
                "QT_OPENAI_KEY 未配置；在 .env 中设置或切到其他 provider",
                code="missing_api_key",
            )
        super().__init__(config)
        # 重写 cost 计算 key 前缀（DeepSeek 父类 _parse_response 用 "deepseek:model"，
        # 但我们走 _openai_cost wrapper —— 直接通过 model 字符串区分）
        self._provider_key = "openai"

    def _cost_provider_key(self) -> str:
        return "openai"


def _load_config_from_env() -> OpenAIConfig:
    return OpenAIConfig(
        api_key=os.getenv("QT_OPENAI_KEY", ""),
        base_url=os.getenv("QT_OPENAI_BASE_URL", "https://api.openai.com/v1"),
        model_chat=os.getenv("QT_OPENAI_MODEL_CHAT", "gpt-4o-mini"),
        model_reasoning=os.getenv("QT_OPENAI_MODEL_REASON", "gpt-4o"),
    )
