"""LLM 预算 / 成本检查 —— 阻止失控烧钱.

环境变量：

- ``QT_LLM_DAILY_BUDGET_YUAN``: 每日预算上限（元），默认 5.0
- ``QT_LLM_MAX_TOOL_ITERS``: 单轮最多工具调用次数，默认 5
"""

from __future__ import annotations

import logging
import os
from datetime import date

from llm.session import get_session_store

logger = logging.getLogger(__name__)


class BudgetExceeded(Exception):
    """超出每日预算 —— 上层捕获后返回友好错误."""

    def __init__(self, *, used: float, limit: float) -> None:
        super().__init__(f"今日 LLM 预算已耗尽 ({used:.3f} / {limit:.3f} 元)")
        self.used = used
        self.limit = limit


def daily_budget_yuan() -> float:
    raw = os.getenv("QT_LLM_DAILY_BUDGET_YUAN")
    try:
        return float(raw) if raw else 5.0
    except ValueError:
        return 5.0


def max_tool_iters() -> int:
    raw = os.getenv("QT_LLM_MAX_TOOL_ITERS")
    try:
        return max(1, int(raw)) if raw else 5
    except ValueError:
        return 5


def check_budget(the_date: date | None = None) -> tuple[float, float]:
    """检查今日成本是否超 ``QT_LLM_DAILY_BUDGET_YUAN``.

    返回 ``(used, limit)``；超限抛 :class:`BudgetExceeded`。
    """

    store = get_session_store()
    used = store.daily_cost_yuan(the_date)
    limit = daily_budget_yuan()
    if used >= limit:
        raise BudgetExceeded(used=used, limit=limit)
    return used, limit


def usage_today() -> dict[str, float | int]:
    """提供给 ``/api/llm/usage/today`` 的数据."""

    store = get_session_store()
    stats = store.daily_token_stats()
    limit = daily_budget_yuan()
    return {
        **stats,
        "budget_yuan": limit,
        "budget_remaining_yuan": max(0.0, limit - float(stats["cost_yuan"])),
    }
