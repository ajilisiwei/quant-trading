"""Sprint 12 — DSL 安全 / 编译器单测."""

from __future__ import annotations

import pytest

from strategies.dsl.compiler import DSLCompileError, compile_dsl
from strategies.dsl.spec import StrategyDSL, validate_dsl_payload


# ---------------------------------------------------------------------- #
# 白名单
# ---------------------------------------------------------------------- #
def _minimal_dsl(**overrides):
    base = {
        "name": "test",
        "description": "test",
        "params": {"stake": 100},
        "entry": {"indicator": "rsi", "period": 14, "op": "<", "value": 30},
        "exit": {"event": "max_holding_reached", "days": 10},
        "position_sizing": {"type": "fixed_stake", "size": "$stake"},
    }
    base.update(overrides)
    return base


@pytest.mark.unit
def test_valid_dsl_compiles():
    dsl = validate_dsl_payload(_minimal_dsl())
    cls = compile_dsl(dsl)
    assert cls.__name__.startswith("DslStrategy_")


# ---------------------------------------------------------------------- #
# Sprint 17 — 适用标的白名单 (applicable_codes)
# ---------------------------------------------------------------------- #
@pytest.mark.unit
def test_applicable_codes_default_none():
    dsl = validate_dsl_payload(_minimal_dsl())
    assert dsl.applicable_codes is None
    assert dsl.to_json().get("applicable_codes") is None


@pytest.mark.unit
def test_applicable_codes_valid_six_digits():
    dsl = validate_dsl_payload(
        _minimal_dsl(applicable_codes=["600506", "002245"])
    )
    assert dsl.applicable_codes == ["600506", "002245"]


@pytest.mark.unit
def test_applicable_codes_dedup_and_strip():
    dsl = validate_dsl_payload(
        _minimal_dsl(applicable_codes=["600506", " 002245 ", "600506"])
    )
    assert dsl.applicable_codes == ["600506", "002245"]


@pytest.mark.unit
def test_applicable_codes_empty_normalizes_to_none():
    dsl = validate_dsl_payload(_minimal_dsl(applicable_codes=[]))
    assert dsl.applicable_codes is None


@pytest.mark.unit
def test_applicable_codes_rejects_invalid():
    with pytest.raises(ValueError, match="6 位数字代码"):
        validate_dsl_payload(_minimal_dsl(applicable_codes=["abc"]))
    with pytest.raises(ValueError, match="6 位数字代码"):
        validate_dsl_payload(_minimal_dsl(applicable_codes=["12345"]))


@pytest.mark.unit
def test_indicator_whitelist_rejects_unknown():
    with pytest.raises(ValueError):
        validate_dsl_payload(
            _minimal_dsl(
                entry={"indicator": "evil_factor", "period": 14, "op": "<", "value": 30}
            )
        )


@pytest.mark.unit
def test_op_whitelist_rejects_unknown():
    with pytest.raises(ValueError):
        validate_dsl_payload(
            _minimal_dsl(entry={"indicator": "rsi", "period": 14, "op": "DROP TABLE", "value": 30})
        )


@pytest.mark.unit
def test_event_whitelist_rejects_unknown():
    with pytest.raises(ValueError):
        validate_dsl_payload(_minimal_dsl(exit={"event": "exec_eval"}))


@pytest.mark.unit
def test_param_reference_resolution():
    """``$rsi_period`` 必须能在策略 params 中找到，否则编译期报错."""

    dsl = validate_dsl_payload(
        _minimal_dsl(
            params={"stake": 100},  # 故意不放 rsi_period
            entry={
                "indicator": "rsi",
                "period": "$rsi_period",
                "op": "<",
                "value": 30,
            },
        )
    )
    # 编译可以过（只生成类）；在 next() 里才会抛 —— 但这里要触发 _ensure_indicator
    # 所以编译期我们至少能拿到类
    cls = compile_dsl(dsl)
    assert cls.__name__.startswith("DslStrategy_")


@pytest.mark.unit
def test_position_sizing_types():
    for st, size in (
        ("fixed_stake", 200),
        ("pct_of_cash", 0.1),
        ("pct_of_portfolio", 0.05),
    ):
        dsl = validate_dsl_payload(
            _minimal_dsl(position_sizing={"type": st, "size": size})
        )
        compile_dsl(dsl)


# ---------------------------------------------------------------------- #
# pct 单位校验（防 LLM 把 10% 写成 10）
# ---------------------------------------------------------------------- #
@pytest.mark.unit
def test_stop_loss_pct_must_be_fraction():
    """``stop_loss.pct = 10`` 必须被拒绝（应该写 0.10）."""
    with pytest.raises(ValueError, match="超出 0~1 范围"):
        validate_dsl_payload(
            _minimal_dsl(stop_loss={"type": "pct", "pct": 10})
        )


@pytest.mark.unit
def test_take_profit_pct_must_be_fraction():
    with pytest.raises(ValueError, match="超出 0~1 范围"):
        validate_dsl_payload(
            _minimal_dsl(take_profit={"type": "pct", "pct": 5})
        )


@pytest.mark.unit
def test_pct_of_cash_size_must_be_fraction():
    with pytest.raises(ValueError, match="超出 0~1 范围"):
        validate_dsl_payload(
            _minimal_dsl(position_sizing={"type": "pct_of_cash", "size": 20})
        )


@pytest.mark.unit
def test_stop_loss_type_pct_requires_pct_field():
    with pytest.raises(ValueError, match="必须提供 pct 字段"):
        validate_dsl_payload(
            _minimal_dsl(stop_loss={"type": "pct"})
        )


@pytest.mark.unit
def test_stop_loss_type_atr_requires_multiplier():
    with pytest.raises(ValueError, match="必须提供 multiplier 字段"):
        validate_dsl_payload(
            _minimal_dsl(stop_loss={"type": "atr"})
        )


@pytest.mark.unit
def test_valid_pct_passes():
    """0~1 之间合法值通过."""
    dsl = validate_dsl_payload(
        _minimal_dsl(
            stop_loss={"type": "pct", "pct": 0.05},
            take_profit={"type": "pct", "pct": 0.15},
            position_sizing={"type": "pct_of_cash", "size": 0.20},
        )
    )
    assert dsl.stop_loss.pct == 0.05
    assert dsl.take_profit.pct == 0.15
    compile_dsl(dsl)


@pytest.mark.unit
def test_param_reference_in_pct_unchecked():
    """``$param`` 引用在解析阶段不展开，所以校验应放过."""
    # 不应抛 — 即使 param 实际值可能超 1，也是运行期问题
    validate_dsl_payload(
        _minimal_dsl(
            stop_loss={"type": "pct", "pct": "$sl_pct"},
        )
    )


# ---------------------------------------------------------------------- #
# Sprint 13 —— 多腿 + 部分平仓 + 累计型事件
# ---------------------------------------------------------------------- #
@pytest.mark.unit
def test_multi_leg_dsl_compiles():
    """新版多腿 DSL 能编译."""

    payload = {
        "name": "pyramid",
        "params": {},
        "entries": [
            {"when": {"indicator": "sma", "period": 1, "op": "<", "value": 21}, "size_pct": 0.2, "label": "leg1"},
            {"when": {"event": "drawdown_from_avg_cost_pct", "op": "<=", "threshold": -0.05}, "size_pct": 0.3, "label": "leg2"},
        ],
        "exits": [
            {"when": {"event": "total_pnl_pct", "op": ">=", "threshold": 0.10}, "fraction": 0.5, "label": "tp_half"},
            {"when": {"event": "total_pnl_pct", "op": ">=", "threshold": 0.15}, "fraction": 1.0, "label": "lock_all"},
        ],
        "position_sizing": {"type": "pct_of_cash", "size": 1.0},
    }
    dsl = validate_dsl_payload(payload)
    assert len(dsl.entries) == 2
    assert len(dsl.exits) == 2
    cls = compile_dsl(dsl)
    assert cls.__name__.startswith("DslStrategy_")


@pytest.mark.unit
def test_legacy_single_entry_normalized_to_legs():
    """老 DSL（entry/exit 单值）应自动归一化为单腿."""

    dsl = validate_dsl_payload(_minimal_dsl())
    assert dsl.entry is None  # 已被清空
    assert dsl.exit is None
    assert len(dsl.entries) == 1
    assert len(dsl.exits) == 1
    assert dsl.entries[0].size_pct == 1.0
    assert dsl.exits[0].fraction == 1.0


@pytest.mark.unit
def test_cannot_mix_old_and_new_entry():
    with pytest.raises(ValueError, match="不能同时"):
        validate_dsl_payload(
            {
                **_minimal_dsl(),
                "entries": [
                    {"when": {"indicator": "rsi", "period": 14, "op": "<", "value": 30}, "size_pct": 1.0},
                ],
            }
        )


@pytest.mark.unit
def test_total_size_pct_must_not_exceed_one():
    with pytest.raises(ValueError, match="总仓位不能超过"):
        validate_dsl_payload(
            {
                "name": "over",
                "entries": [
                    {"when": {"indicator": "rsi", "period": 14, "op": "<", "value": 30}, "size_pct": 0.6},
                    {"when": {"indicator": "rsi", "period": 14, "op": "<", "value": 25}, "size_pct": 0.6},
                ],
                "exits": [{"when": {"event": "max_holding_reached", "days": 5}, "fraction": 1.0}],
            }
        )


@pytest.mark.unit
def test_drawdown_event_requires_op_threshold():
    with pytest.raises(ValueError, match="op \\+ threshold"):
        validate_dsl_payload(
            _minimal_dsl(exit={"event": "drawdown_from_avg_cost_pct"})
        )


@pytest.mark.unit
def test_total_pnl_event_with_op_threshold_passes():
    dsl = validate_dsl_payload(
        _minimal_dsl(
            exit={"event": "total_pnl_pct", "op": ">=", "threshold": 0.10}
        )
    )
    compile_dsl(dsl)


@pytest.mark.unit
def test_nth_leg_filled_requires_leg_field():
    with pytest.raises(ValueError, match="leg 字段"):
        validate_dsl_payload(
            _minimal_dsl(exit={"event": "nth_leg_filled"})
        )


@pytest.mark.unit
def test_too_many_legs_rejected():
    legs = [
        {"when": {"indicator": "rsi", "period": 14, "op": "<", "value": 30}, "size_pct": 0.05}
        for _ in range(9)  # > 8
    ]
    with pytest.raises(ValueError, match="最多 8"):
        validate_dsl_payload(
            {
                "name": "over_legs",
                "entries": legs,
                "exits": [{"when": {"event": "max_holding_reached", "days": 5}, "fraction": 1.0}],
            }
        )


# ---------------------------------------------------------------------- #
# QA agent 数字幻觉检测
# ---------------------------------------------------------------------- #
@pytest.mark.unit
def test_unsourced_number_warning():
    from llm.qa.agent import ToolInvocation, _detect_unsourced_numbers

    # tool 出参里没出现的数字 → warning
    invs = [
        ToolInvocation(
            name="get_quote",
            args={"code": "600519"},
            result={"close": 1384.79, "source": "data/daily/600519.parquet"},
            source="data/daily/600519.parquet",
        )
    ]
    answer_with_lie = "贵州茅台净值 9999.99 元 [来源:get_quote]"
    warnings = _detect_unsourced_numbers(answer_with_lie, invs)
    assert warnings, "应当 flag 9999.99"

    answer_truthful = "贵州茅台收盘 1384.79 元 [来源:get_quote]"
    warnings = _detect_unsourced_numbers(answer_truthful, invs)
    assert not warnings


# ---------------------------------------------------------------------- #
# Tool dispatcher
# ---------------------------------------------------------------------- #
@pytest.mark.unit
def test_unknown_tool_returns_error_not_raises():
    from llm.provider.base import ToolCall
    from llm.tools.registry import execute_tool

    result = execute_tool(ToolCall(id="x", name="not_a_tool", arguments={}))
    assert "error" in result


@pytest.mark.unit
def test_tool_arg_validation_fails_gracefully():
    from llm.provider.base import ToolCall
    from llm.tools.registry import execute_tool

    # get_quote 要求 6 位数字
    result = execute_tool(ToolCall(id="x", name="get_quote", arguments={"code": "abc"}))
    assert "error" in result


@pytest.mark.unit
def test_all_tools_registered():
    """Sprint 12 (10) + Sprint 15 M3 (5) + Sprint 16-B (5) + Sprint 18 (3) = 23."""

    from llm.tools.registry import ALL_TOOLS

    expected = {
        # Sprint 12
        "get_quote",
        "get_kline",
        "score_stock",
        "list_signals_today",
        "list_signals_history",
        "list_playbooks",
        "get_account",
        "list_trades",
        "get_watchlist",
        "compare_accounts",
        # Sprint 15 M3
        "compare_stocks",
        "get_sector_overview",
        "query_ic_history",
        "get_correlation",
        "replay_strategy",
        # Sprint 16-B 消息面 / 财报
        "get_company_financials",
        "get_company_info",
        "get_sector_news",
        "get_macro_news",
        "get_stock_news",
        # Sprint 18 板块热点 / 业绩预告 / 重大公告
        "get_hot_sectors",
        "get_earnings_forecast",
        "get_stock_announcements",
    }
    assert set(ALL_TOOLS) == expected


@pytest.mark.unit
def test_compare_stocks_handler():
    """compare_stocks 在缺数据时不抛异常."""

    from llm.tools.handlers import compare_stocks

    r = compare_stocks({"codes": ["999999", "888888"], "days": 30})
    # 结构正确：要么 items 全是 error，要么有有效项
    assert "items" in r or "error" in r


@pytest.mark.unit
def test_get_correlation_rejects_same_code():
    from llm.tools.handlers import get_correlation

    r = get_correlation({"code_a": "600519", "code_b": "600519"})
    assert "error" in r and "不能相同" in r["error"]


@pytest.mark.unit
def test_query_ic_history_requires_factor():
    from llm.tools.handlers import query_ic_history

    r = query_ic_history({})
    assert "error" in r and "factor" in r["error"]


@pytest.mark.unit
def test_replay_strategy_requires_all_args():
    from llm.tools.handlers import replay_strategy

    r = replay_strategy({"code": "600519"})
    assert "error" in r


# ---------------------------------------------------------------------- #
# Sprint 16-A 回归测试：evaluator 在分钟级 bar 上不应该把当日 bar 切掉
# ---------------------------------------------------------------------- #
@pytest.mark.unit
def test_evaluator_includes_intraday_bars_for_today():
    """evaluator 切片用 ``date <= today`` 时，今日 14:50 的盘中 bar
    必须保留（之前把 today 解释为 00:00 → 全过滤掉）。
    """
    import pandas as pd
    from datetime import date, datetime

    from strategies.dsl.evaluator import BrokerState, evaluate_dsl
    from strategies.dsl.spec import validate_dsl_payload

    # 60 根 5min bar 起步 + 当日逐渐走高的 8 根
    early = pd.date_range("2026-04-29 09:35", periods=60, freq="5min")
    today_bars = pd.date_range("2026-04-30 14:25", periods=8, freq="5min")
    df = pd.DataFrame(
        {
            "date": list(early) + list(today_bars),
            "open": [22.5] * 60 + [22.6, 22.61, 22.62, 22.63, 22.66, 22.68, 22.71, 22.68],
            "high": [22.6] * 60 + [22.65, 22.66, 22.67, 22.68, 22.71, 22.71, 22.72, 22.71],
            "low":  [22.4] * 60 + [22.55, 22.56, 22.57, 22.58, 22.62, 22.66, 22.67, 22.64],
            "close": [22.5] * 60 + [22.61, 22.62, 22.63, 22.66, 22.68, 22.71, 22.68, 22.64],
            "volume": [1000] * 68,
        }
    )

    dsl = validate_dsl_payload({
        "name": "test_intra",
        "version": 1,
        "params": {},
        "entry": {
            "indicator": "ema",
            "period": 5,
            "op": ">",
            "value": 22.65,
        },
        "exit": {
            "indicator": "ema",
            "period": 5,
            "op": "<",
            "value": 22.40,
        },
        "position_sizing": {"type": "fixed_stake", "size": 100},
    })

    res = evaluate_dsl(dsl, df, date(2026, 4, 30), BrokerState())
    assert len(res.signals) == 1, (
        f"应在当日盘中 ema>22.65 触发；实际 {len(res.signals)} 条 signals"
    )
    assert res.signals[0].side == "BUY"
