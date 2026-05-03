"""Strategy DSL —— 自然语言策略的中间表示.

子模块：

- :mod:`strategies.dsl.spec`     —— Pydantic schema (StrategyDSL)
- :mod:`strategies.dsl.compiler` —— DSL → ``bt.Strategy`` 子类（无 exec/eval）
- :mod:`strategies.dsl.registry` —— 把动态策略接入 ``_STRATEGY_REGISTRY``
"""

from strategies.dsl.compiler import DSLCompileError, compile_dsl
from strategies.dsl.spec import StrategyDSL, validate_dsl_payload
from strategies.dsl.registry import promote_dsl, registered_dsl_names, unregister_dsl

__all__ = [
    "DSLCompileError",
    "StrategyDSL",
    "compile_dsl",
    "promote_dsl",
    "registered_dsl_names",
    "unregister_dsl",
    "validate_dsl_payload",
]
