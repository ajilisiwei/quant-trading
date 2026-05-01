"""选股 / 研究模块 — 多因子打分 + 策略手册 + 批量扫描.

设计目标：把"对标的研究"从「跑回测」拆出来，作为日内 / 周末选股工具：

- :mod:`research.factors`：MA / MACD / RSI / 量价 / 支撑阻力等纯函数；
- :mod:`research.scorer`：把多因子合成为 0–100 综合分 + 信号 + 原因 + 风险；
- :mod:`research.playbooks`：内置 11 套交易剧本（多头趋势 / 缠论 / 龙头 …），
  仅作为人类可读说明 + 是否启用各因子的开关；
- :mod:`research.scanner`：把上述工具打到 watchlist 全量，得到排名表。

参考开源项目 daily_stock_analysis 的 ``src/stock_analyzer.py`` 思路，但全部
重写为纯函数、显式权重、可测试，不依赖 LLM。
"""

from research.factors import (
    BiasState,
    MaAlignment,
    MacdState,
    RsiState,
    VolumeState,
    bias_state,
    compute_indicators,
    ma_alignment,
    macd_state,
    rsi_state,
    support_resistance,
    volume_state,
)
from research.playbooks import Playbook, list_playbooks
from research.scanner import ScanRow, scan_codes
from research.scorer import (
    DEFAULT_WEIGHTS,
    ResearchScore,
    Signal,
    score_dataframe,
)

__all__ = [
    # factors
    "BiasState",
    "MaAlignment",
    "MacdState",
    "RsiState",
    "VolumeState",
    "bias_state",
    "compute_indicators",
    "ma_alignment",
    "macd_state",
    "rsi_state",
    "support_resistance",
    "volume_state",
    # scorer
    "DEFAULT_WEIGHTS",
    "ResearchScore",
    "Signal",
    "score_dataframe",
    # playbooks
    "Playbook",
    "list_playbooks",
    # scanner
    "ScanRow",
    "scan_codes",
]
