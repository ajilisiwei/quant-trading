"""通义千问 provider —— 阿里云 DashScope 兼容 OpenAI 协议."""

from __future__ import annotations

import os
from dataclasses import dataclass

from llm.provider.base import ProviderError
from llm.provider.deepseek import DeepSeekConfig, DeepSeekProvider


@dataclass
class QwenConfig(DeepSeekConfig):
    pass


class QwenProvider(DeepSeekProvider):
    """阿里通义千问 provider（境内备用）."""

    name = "qwen"

    def __init__(self, config: QwenConfig | None = None) -> None:
        config = config or _load_config_from_env()
        if not config.api_key:
            raise ProviderError(
                "QT_QWEN_KEY 未配置",
                code="missing_api_key",
            )
        super().__init__(config)
        self._provider_key = "qwen"


def _load_config_from_env() -> QwenConfig:
    return QwenConfig(
        api_key=os.getenv("QT_QWEN_KEY", ""),
        # DashScope OpenAI 兼容入口
        base_url=os.getenv(
            "QT_QWEN_BASE_URL",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
        ),
        model_chat=os.getenv("QT_QWEN_MODEL_CHAT", "qwen-plus"),
        model_reasoning=os.getenv("QT_QWEN_MODEL_REASON", "qwen-max"),
    )
