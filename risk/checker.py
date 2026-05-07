"""风控检查核心.

接受单条信号 + 账户上下文 + 风控规则，返回 :class:`RiskDecision`。

规则顺序（短路）:
    1. 黑名单（对所有方向均生效）；
    2. 日亏损熔断（仅拦截 ``BUY``，``SELL`` 总是允许止损/平仓）；
    3. 单股仓位上限（仅对 ``BUY`` 生效，参考"已持有市值 vs 组合净值 × 上限"）。

未来扩展点：
    - 单笔下单上限；
    - 总仓位上限（已持有总市值 / 组合净值）；
    - 涨跌停 / 流动性过滤（需要分钟数据）。
"""

from __future__ import annotations

import logging
from typing import Any

from risk.types import RiskContext, RiskDecision, RiskRules

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 单规则函数（保持纯函数，便于单测）
# ---------------------------------------------------------------------- #
def _check_blacklist(
    signal: dict[str, Any], rules: RiskRules
) -> RiskDecision | None:
    """命中黑名单时返回 fail 决策，否则返回 ``None`` 表示通过."""
    code = str(signal.get("code", ""))
    if code in rules.blacklist_codes:
        return RiskDecision(
            passed=False,
            rule="blacklist",
            reason=f"{code} {rules.blacklist_reason(code) or '在黑名单'}",
        )
    return None


def _check_st_block(
    signal: dict[str, Any], rules: RiskRules
) -> RiskDecision | None:
    """Sprint 18 P0-5：``block_st_stocks`` 启用时拦截所有 ST/*ST 的 BUY.

    SELL 不拦（已持有的 ST 必须能出场）。基于 signal['name'] 判定 ST。
    """
    if not rules.block_st_stocks:
        return None
    if str(signal.get("type", "")).upper() != "BUY":
        return None
    name = str(signal.get("name", "") or "")
    # 延迟 import 避免 risk 包反向依赖 data 包
    from data.ashare_rules import is_st_stock

    if is_st_stock(name):
        return RiskDecision(
            passed=False,
            rule="st_block",
            reason=f"{signal.get('code', '')} {name} 是 ST/*ST 股，"
                   f"已配置 block_st_stocks=True 拦截 BUY",
        )
    return None


def _check_daily_loss(
    signal: dict[str, Any],
    context: RiskContext,
    rules: RiskRules,
) -> RiskDecision | None:
    """日亏损熔断：组合当日亏损过深时拒绝任何 ``BUY``."""
    if rules.daily_loss_limit_pct is None:
        return None
    if str(signal.get("type", "")).upper() != "BUY":
        return None
    if context.daily_pnl_pct <= rules.daily_loss_limit_pct:
        return RiskDecision(
            passed=False,
            rule="daily_loss",
            reason=(
                f"当日组合亏损 {context.daily_pnl_pct:.2f}% "
                f"≤ 阈值 {rules.daily_loss_limit_pct:.2f}%，熔断 BUY"
            ),
        )
    return None


def _check_position_limit(
    signal: dict[str, Any],
    context: RiskContext,
    rules: RiskRules,
) -> RiskDecision | None:
    """单股仓位上限：已持仓市值不得超过 ``portfolio_value × max_position_pct``."""
    if rules.max_position_pct >= 1.0:
        return None
    if str(signal.get("type", "")).upper() != "BUY":
        return None
    if context.portfolio_value <= 0:
        return None  # 没有组合上下文，跳过该规则

    code = str(signal.get("code", ""))
    pos = context.position_of(code)
    held_value = pos.market_value if pos else 0.0
    cap = context.portfolio_value * rules.max_position_pct
    if held_value >= cap:
        return RiskDecision(
            passed=False,
            rule="position_limit",
            reason=(
                f"{code} 已持仓市值 {held_value:.2f} "
                f"≥ 单股上限 {cap:.2f} "
                f"（组合净值 {context.portfolio_value:.2f} × "
                f"{rules.max_position_pct:.0%}）"
            ),
        )
    return None


def _check_daily_trade_count(
    signal: dict[str, Any],
    context: RiskContext,
    rules: RiskRules,
) -> RiskDecision | None:
    """单日最大成交笔数：达到上限后拒绝任何 BUY。

    SELL 信号（止损/平仓）不计入此约束——熔断/回撤场景必须能继续平仓。
    """
    if rules.max_daily_trades is None:
        return None
    if str(signal.get("type", "")).upper() != "BUY":
        return None
    if context.todays_trade_count < rules.max_daily_trades:
        return None
    return RiskDecision(
        passed=False,
        rule="max_daily_trades",
        reason=(
            f"今日已成交 {context.todays_trade_count} 笔 "
            f"≥ 上限 {rules.max_daily_trades}，拒绝 BUY"
        ),
    )


def _check_sector_concentration(
    signal: dict[str, Any],
    context: RiskContext,
    rules: RiskRules,
) -> RiskDecision | None:
    """单行业集中度上限：已持仓中同行业的总市值占比不得超过 ``max_sector_pct``.

    设计上与单股上限保持一致——只要已持仓的行业敞口 ≥ 阈值，就拒绝该行业的新 BUY；
    实际买入金额未纳入预测（与 position_limit 一致）。

    需要 ``rules.sectors`` 提供 code → sector 映射；信号代码或当前持仓代码缺失行业
    分类时会跳过该笔的检查（不阻塞主流程）。
    """
    if rules.max_sector_pct >= 1.0:
        return None
    if not rules.sectors:
        return None
    if str(signal.get("type", "")).upper() != "BUY":
        return None
    if context.portfolio_value <= 0:
        return None

    code = str(signal.get("code", ""))
    sector = rules.sector_of(code)
    if not sector:
        return None  # 未配置行业映射 → 跳过

    sector_value = sum(
        p.market_value
        for p in context.positions.values()
        if rules.sector_of(p.code) == sector
    )
    cap = context.portfolio_value * rules.max_sector_pct
    if sector_value >= cap:
        return RiskDecision(
            passed=False,
            rule="sector_concentration",
            reason=(
                f"{sector} 行业已持仓 {sector_value:.2f} "
                f"≥ 行业上限 {cap:.2f} "
                f"（组合净值 {context.portfolio_value:.2f} × "
                f"{rules.max_sector_pct:.0%}）"
            ),
        )
    return None


# ---------------------------------------------------------------------- #
# 对外入口
# ---------------------------------------------------------------------- #
def check_signal(
    signal: dict[str, Any],
    context: RiskContext | None = None,
    rules: RiskRules | None = None,
) -> RiskDecision:
    """对单条信号做完整风控检查.

    :param signal: 信号 dict，至少包含 ``type`` 和 ``code`` 字段。
    :param context: 账户上下文；为 ``None`` 时使用零持仓零亏损的空仓上下文。
    :param rules: 风控规则；为 ``None`` 时使用默认（不限制）规则。
    :returns: :class:`RiskDecision`，``passed=True`` 时表示放行。
    """
    ctx = context if context is not None else RiskContext()
    rs = rules if rules is not None else RiskRules()

    for fn in (
        lambda: _check_blacklist(signal, rs),
        lambda: _check_st_block(signal, rs),
        lambda: _check_daily_loss(signal, ctx, rs),
        lambda: _check_daily_trade_count(signal, ctx, rs),
        lambda: _check_position_limit(signal, ctx, rs),
        lambda: _check_sector_concentration(signal, ctx, rs),
    ):
        decision = fn()
        if decision is not None:
            return decision

    return RiskDecision(passed=True)


def filter_signals(
    signals: list[dict[str, Any]],
    context: RiskContext | None = None,
    rules: RiskRules | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """批量过滤信号，返回 (放行列表, 拦截列表).

    被拦截的信号会附加 ``risk_reason`` 与 ``risk_rule`` 两个字段，便于推送展示。

    .. note::
       ``context=None`` 会让所有依赖持仓状态的规则（position_limit / daily_loss）
       自动跳过 —— 这是合理 fallback（无账户上下文也能过其余规则），但 caller
       通常应传 context；漏传会导致风控盲区。本函数会发一条 logger.warning 提示。
    """
    if context is None and signals:
        logger.warning(
            "filter_signals: context=None，position_limit/daily_loss 规则将被跳过 "
            "(收到 %d 条信号)", len(signals)
        )
    passed: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for sig in signals:
        decision = check_signal(sig, context=context, rules=rules)
        if decision.passed:
            passed.append(sig)
        else:
            enriched = dict(sig)
            enriched["risk_reason"] = decision.reason
            enriched["risk_rule"] = decision.rule
            blocked.append(enriched)
            logger.info(
                "风控拦截 %s %s(%s): [%s] %s",
                sig.get("type"),
                sig.get("name"),
                sig.get("code"),
                decision.rule,
                decision.reason,
            )
    return passed, blocked


__all__ = [
    "check_signal",
    "filter_signals",
]
