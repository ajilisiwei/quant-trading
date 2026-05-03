"""DSL 策略注册到全局 backtest 注册表.

把 :func:`compile_dsl` 编译出的类挂到 ``api.routers.backtest._STRATEGY_REGISTRY``
里，让 ``/api/backtest/single`` 等端点可以直接用 ``strategy_id="dsl_xxx"`` 调用.

Promote 是单向的（不可降级）：用户在 UI 点 [Promote] 确认后才接入主回测流。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def _backtest_registry() -> dict[str, Any]:
    """惰性 import —— 避免循环依赖."""

    from api.routers import backtest

    return backtest._STRATEGY_REGISTRY  # noqa: SLF001


def promote_dsl(strategy_id: str, klass: type) -> None:
    """把 DSL 编译后的类登记到全局策略表（已存在则覆盖最新版本）."""

    if not strategy_id or not strategy_id.startswith("dsl_"):
        raise ValueError(f"DSL strategy_id 必须以 'dsl_' 开头，得到 {strategy_id!r}")
    reg = _backtest_registry()
    reg[strategy_id] = klass
    logger.info("Promoted DSL strategy %s → %s", strategy_id, klass.__name__)


def unregister_dsl(strategy_id: str) -> None:
    reg = _backtest_registry()
    reg.pop(strategy_id, None)


def registered_dsl_names() -> list[str]:
    return [k for k in _backtest_registry() if k.startswith("dsl_")]


def get_dsl_class(strategy_id: str) -> type | None:
    return _backtest_registry().get(strategy_id)
