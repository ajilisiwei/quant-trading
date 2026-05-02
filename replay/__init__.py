"""历史数据回放模式 (Sprint 11).

把整套「每日扫描信号 → 风控过滤 → 模拟下单 → 写快照」流水套上一个虚拟时钟，
让我们在历史数据上「快进式」验证策略，不必等待真实时间流逝。

核心入口：
- :class:`ReplaySession`：单次回放会话（独立账户目录、独立时钟、独立报告）
- :func:`run_replay`：函数式 API，便于脚本调用

回放与生产共享同一套策略、风控、scorer 代码 —— 这是 forward test 的精髓
（不再有 backtest vs production 的代码分叉）。
"""

from replay.runner import (
    ReplaySession,
    ReplayConfig,
    ReplayDayResult,
    ReplayReport,
    AccountConfig,
    run_replay,
)

__all__ = [
    "ReplaySession",
    "ReplayConfig",
    "ReplayDayResult",
    "ReplayReport",
    "AccountConfig",
    "run_replay",
]
