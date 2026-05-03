"""工具定义共用类型."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from llm.provider.base import ToolDef


@dataclass(frozen=True)
class ToolEntry:
    """注册到 ``ALL_TOOLS`` 的条目 —— ToolDef + handler."""

    definition: ToolDef
    handler: Callable[[dict[str, Any]], dict[str, Any]]


def make_tool(
    *,
    id: str,
    description: str,
    schema: dict[str, Any],
    handler: Callable[[dict[str, Any]], dict[str, Any]],
) -> ToolEntry:
    return ToolEntry(
        definition=ToolDef(id=id, description=description, schema=schema),
        handler=handler,
    )
