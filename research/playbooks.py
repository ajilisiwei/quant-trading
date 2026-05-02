"""交易剧本目录 — 11 套人类可读的"什么市况用什么打法".

灵感来自 daily_stock_analysis 的 strategies/*.yaml；这里把每套剧本压缩为
易扫读的 dataclass，包括：使用前提（regime）、核心信号、典型仓位、风险点。

定位：这是 **研究阶段的查阅手册**，不是回测策略代码 —— 后者已在 strategies/。
两边通过 ``backtest_id`` 字段做软链接（已有可回测时填，否则为空字符串）。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Playbook:
    """单套交易剧本元信息."""

    id: str
    name: str
    regime: str               # 市况 / 适用环境
    summary: str              # 一句话总结
    entry_signals: tuple[str, ...]
    exit_signals: tuple[str, ...]
    position_sizing: str
    risks: tuple[str, ...]
    backtest_id: str = ""     # 可回测时对应 _STRATEGY_REGISTRY 里的 id

    def __post_init__(self) -> None:
        # 防御 `risks=("xx")` 这种缺失逗号的单元素"伪元组" — Python 会
        # 静默把它解析成 str 而不报错。这里强制类型断言。
        for field_name in ("entry_signals", "exit_signals", "risks"):
            value = getattr(self, field_name)
            if not isinstance(value, tuple):
                raise TypeError(
                    f"Playbook.{field_name} 必须是 tuple[str, ...]，"
                    f"got {type(value).__name__} (id={self.id!r})"
                )

    def to_dict(self) -> dict[str, object]:
        # 显式把 tuple 序列化为 list，下游 (JSON / 前端 .map()) 行为一致。
        return {
            "id": self.id,
            "name": self.name,
            "regime": self.regime,
            "summary": self.summary,
            "entry_signals": list(self.entry_signals),
            "exit_signals": list(self.exit_signals),
            "position_sizing": self.position_sizing,
            "risks": list(self.risks),
            "backtest_id": self.backtest_id,
        }


_PLAYBOOKS: tuple[Playbook, ...] = (
    Playbook(
        id="bull_trend",
        name="多头趋势跟随",
        regime="指数走多 + 行业轮动确立",
        summary="MA5/10/20 多头排列、回踩不破均线，沿均线持仓直到趋势破坏",
        entry_signals=(
            "MA5 上穿 MA20",
            "回踩 MA10 不破，缩量企稳",
            "MACD 金叉且零轴上方",
        ),
        exit_signals=(
            "MA5 下穿 MA10",
            "MACD 死叉",
            "向上跳空缺口被回补",
        ),
        position_sizing="单股 ≤ 30%，行业总仓 ≤ 40%",
        risks=("追高乖离>5% 再入场容易被打回", "缩量阴线累积时主动减仓"),
        backtest_id="sma_cross",
    ),
    Playbook(
        id="ma_golden_cross",
        name="均线金叉启动",
        regime="震荡末期 → 趋势启动",
        summary="慢线由跌转平 + 快线金叉慢线，作为新趋势第一买点",
        entry_signals=(
            "MA20 由下行转平",
            "MA5 金叉 MA20 同日放量",
            "金叉日 K 线收阳",
        ),
        exit_signals=(
            "金叉后 5 日内未上行 5%",
            "MA5 重新跌破 MA20",
        ),
        position_sizing="试仓 ⅓，确认走多后加仓到 ⅔",
        risks=("假金叉：金叉次日缩量走弱 → 立刻止损",),
        backtest_id="sma_cross",
    ),
    Playbook(
        id="shrink_pullback",
        name="缩量回踩 (洗盘买点)",
        regime="多头趋势中段",
        summary="价稳量缩、持仓没人卖 → 主力洗盘结束的低吸点",
        entry_signals=(
            "MA20 上行",
            "回踩 MA5 / MA10 缩量（量比≤0.7）",
            "RSI(14) 落入 50–60",
        ),
        exit_signals=(
            "回踩破 MA20",
            "再次放量但收阴",
        ),
        position_sizing="3 日均匀分仓",
        risks=("假洗盘：缩量后无放量反包 → 离场",),
        backtest_id="sma_cross",
    ),
    Playbook(
        id="volume_breakout",
        name="放量突破前高",
        regime="箱体震荡末端",
        summary="箱体上沿被显著成交量打穿，跟进做新一波趋势",
        entry_signals=(
            "突破日量比 ≥ 1.5",
            "突破收盘价 > 箱顶 1%",
            "MACD 红柱扩张",
        ),
        exit_signals=(
            "回到箱体内 → 视作假突破",
            "突破后 3 日内未续涨 → 减仓",
        ),
        position_sizing="单股 20%，止损放在箱顶下方 3%",
        risks=("放量长上影 / 收阴 → 极可能为出货，宁错不入",),
        backtest_id="donchian",
    ),
    Playbook(
        id="bottom_volume",
        name="底部放量启动",
        regime="长期下跌或横盘整理后",
        summary="股价位于历史低位 + 突现放量阳线，可能为筹码集中买入",
        entry_signals=(
            "近 60 日 RSI 至少触及 30 一次",
            "出现量比 ≥ 2 的阳线",
            "次日不跌破阳线半位",
        ),
        exit_signals=(
            "10 日内未走出箱体 → 视为骗线",
            "RSI 进入超买（>75）",
        ),
        position_sizing="试仓 ⅓，确认后加仓",
        risks=("低位放量也常见于诱多 → 必须严格止损",),
        backtest_id="",
    ),
    Playbook(
        id="box_oscillation",
        name="箱体高抛低吸",
        regime="无趋势市场（指数横盘）",
        summary="在明确箱体内做 T，不参与方向判断",
        entry_signals=(
            "近 20 日 high/low 形成稳定箱体（振幅 ≤ 15%）",
            "回到箱底 1.5% 以内 + RSI<35",
        ),
        exit_signals=(
            "触及箱顶（涨幅 ≥ 90% 箱高）",
            "突破或跌破箱体边界 1.5% 以上",
        ),
        position_sizing="≤ 50%，预留弹药应对突破",
        risks=("行情突然转趋势 → 高抛后追不回",),
        backtest_id="mean_reversion",
    ),
    Playbook(
        id="emotion_cycle",
        name="情绪周期波段",
        regime="题材炒作 / 涨停潮",
        summary="跟随市场情绪冰点 / 高潮做反向操作",
        entry_signals=(
            "连续多日跌停 + 板块情绪冰点（人气榜跌入末位）",
            "收 T 字板或十字星止跌",
        ),
        exit_signals=(
            "进入连板情绪高潮（≥ 3 板）",
            "板块换手率 > 25%",
        ),
        position_sizing="≤ 15%，纯情绪面交易",
        risks=("情绪难量化，易主观；只在熟悉的板块做",),
        backtest_id="",
    ),
    Playbook(
        id="dragon_head",
        name="龙头战法",
        regime="单一题材主升浪",
        summary="只买板块第一名，不接力第二第三",
        entry_signals=(
            "板块涨幅榜前 1 + 涨停板数最多",
            "首板时分歧不大（封单 > 流通市值 5%）",
        ),
        exit_signals=(
            "首阴亏损当日离场",
            "板块龙头切换",
        ),
        position_sizing="单只占行业仓位 80% 以上",
        risks=("一旦看错龙头切换 → 一日损失 7%+",),
        backtest_id="",
    ),
    Playbook(
        id="one_yang_three_yin",
        name="一阳吞三阴",
        regime="超跌反弹起点",
        summary="经过 3 根连续阴线后出现一根放量大阳线吞没全部三阴",
        entry_signals=(
            "近 3 根 K 全为阴",
            "今日大阳实体 ≥ 3 阴跌幅之和",
            "成交量为前 3 日均量的 1.5 倍以上",
        ),
        exit_signals=(
            "次日跌破阳线开盘 → 离场",
            "RSI 触及 70",
        ),
        position_sizing="≤ 20%，超跌反弹仓位有限",
        risks=("仅适合超跌后，强势中出现反而是诱多",),
        backtest_id="",
    ),
    Playbook(
        id="chan_theory",
        name="缠论 1 买 / 2 买",
        regime="任意级别趋势末端",
        summary="使用 30/60 分钟级别中枢识别一类、二类买点",
        entry_signals=(
            "下跌中枢被向上突破后回踩中枢上沿（一买）",
            "突破后第一次回调结束（二买）",
        ),
        exit_signals=(
            "趋势 MACD 顶背驰",
            "进入新一级中枢的中沿震荡",
        ),
        position_sizing="一买 ⅓ 仓试仓，二买加 ⅓",
        risks=("中枢识别有主观性 → 多周期共振",),
        backtest_id="",
    ),
    Playbook(
        id="wave_theory",
        name="波浪理论 (3 浪 / 5 浪)",
        regime="主升浪 / 末段调整",
        summary="按 5 浪结构定位当前位置，避开 4 浪反弹陷阱",
        entry_signals=(
            "1 浪结构清晰且 2 浪回调不超过 1 浪 ⅔",
            "突破 1 浪高点 → 进入 3 浪",
        ),
        exit_signals=(
            "5 浪冲高滞涨 / 顶背驰",
            "破 4 浪低点",
        ),
        position_sizing="3 浪满仓，5 浪逐步减仓",
        risks=("浪型识别后验性强；需用 ATR 止损兜底",),
        backtest_id="",
    ),
)


def list_playbooks() -> tuple[Playbook, ...]:
    return _PLAYBOOKS


def get_playbook(playbook_id: str) -> Playbook | None:
    for p in _PLAYBOOKS:
        if p.id == playbook_id:
            return p
    return None
