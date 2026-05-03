"""Function calling 工具集 —— LLM 通过这些工具拿真实数据，防幻觉."""

from llm.tools.registry import ALL_TOOLS, ALL_TOOL_DEFS, execute_tool

__all__ = ["ALL_TOOLS", "ALL_TOOL_DEFS", "execute_tool"]
