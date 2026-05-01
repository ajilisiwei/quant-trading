"""风控模块.

提供策略信号到下单之间的最后一道闸：黑名单 / 单股仓位上限 / 日亏损熔断。

典型用法::

    from risk import check_signal, filter_signals, load_risk_rules

    rules = load_risk_rules()
    passed, blocked = filter_signals(signals, context=ctx, rules=rules)
"""

from risk.checker import check_signal, filter_signals
from risk.config_loader import DEFAULT_CONFIG_PATH, load_risk_rules
from risk.types import (
    BlacklistEntry,
    Position,
    RiskContext,
    RiskDecision,
    RiskRules,
)

__all__ = [
    # types
    "BlacklistEntry",
    "Position",
    "RiskContext",
    "RiskDecision",
    "RiskRules",
    # checker
    "check_signal",
    "filter_signals",
    # config
    "load_risk_rules",
    "DEFAULT_CONFIG_PATH",
]
