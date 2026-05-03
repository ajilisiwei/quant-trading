"""LLM 计费表 —— 单价单位「元 / 1M token」（人民币）.

价格来源（截至 2026-05）:

- DeepSeek：官网公示价
- OpenAI：换算成 1 USD = 7.20 RMB
- 千问：阿里云公示价

升级模型 / 价格变了 → 改这一个文件即可，业务层只看 ``price_per_request``。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelPricing:
    """单个模型的输入 / 输出单价.

    单价：「元 / 1M token」.
    """

    input_per_1m: float
    output_per_1m: float

    def cost_yuan(self, tokens_in: int, tokens_out: int) -> float:
        return (
            tokens_in * self.input_per_1m / 1_000_000
            + tokens_out * self.output_per_1m / 1_000_000
        )


# provider:model -> pricing
PRICING: dict[str, ModelPricing] = {
    # DeepSeek
    "deepseek:deepseek-chat": ModelPricing(input_per_1m=0.5, output_per_1m=1.5),
    "deepseek:deepseek-reasoner": ModelPricing(input_per_1m=1.0, output_per_1m=2.0),
    # OpenAI（粗略换算 7.2x）
    "openai:gpt-4o-mini": ModelPricing(input_per_1m=1.08, output_per_1m=4.32),
    "openai:gpt-4o": ModelPricing(input_per_1m=18.0, output_per_1m=72.0),
    # Qwen（境内备用）
    "qwen:qwen-plus": ModelPricing(input_per_1m=0.8, output_per_1m=2.0),
    "qwen:qwen-max": ModelPricing(input_per_1m=20.0, output_per_1m=60.0),
    # Mock —— 永远 0 元
    "mock:mock": ModelPricing(input_per_1m=0.0, output_per_1m=0.0),
}


def cost_for(provider: str, model: str, tokens_in: int, tokens_out: int) -> float:
    """按 ``provider:model`` 查表算成本（元）；未登记的模型按 0 计."""

    key = f"{provider}:{model}"
    pricing = PRICING.get(key)
    if pricing is None:
        return 0.0
    return pricing.cost_yuan(tokens_in, tokens_out)
