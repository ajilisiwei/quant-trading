"""一次性脚本：为 5 个 [AI] 账户清空旧策略 + 入库 5 套针对性中短期 DSL + 绑定.

每只股票根据近 60 日特征定制：

| 代码   | 名称       | 特征摘要                              | 策略风格           |
|--------|------------|---------------------------------------|--------------------|
| 600506 | 统一股份   | 强趋势 RSI82 超买 多头排列            | 回踩 MA5 + 防超买  |
| 002245 | 蔚蓝锂芯   | 强势上涨 +31% 中波                    | 突破 MA20 回踩     |
| 002342 | 巨力索具   | 暴涨 +66% 高波动 84%                  | 高波动窄止损       |
| 601866 | 中远海发   | 横盘震荡 RSI43 接近 MA20 下方         | 均值回归           |
| 002594 | 比亚迪     | 弱调整 RSI38 大盘股低波 34%            | 超卖反弹           |

跑：
    .venv/bin/python -m scripts._setup_5account_strategies               # 全量重建
    .venv/bin/python -m scripts._setup_5account_strategies \\
        --reload-only-id dsl_55,dsl_58                                   # 只刷指定 id

幂等：
- 全量模式会归档所有 promoted DSL 再批量创建。
- ``--reload-only-id`` 模式仅归档命中的 runtime_id，保留对照组样本。
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from llm.strategy.store import get_strategy_store
from strategies.dsl.compiler import compile_dsl
from strategies.dsl.registry import promote_dsl
from strategies.dsl.spec import validate_dsl_payload

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("setup_strategies")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ACCOUNTS_DB = PROJECT_ROOT / "data" / "accounts.db"

# ---------------------------------------------------------------------- #
# 5 套 DSL（每只一套，applicable_codes 限定）
# ---------------------------------------------------------------------- #
STRATEGIES: dict[str, dict] = {
    "600506": {
        "account_id": 5,
        "name": "600506_统一股份_强势回踩",
        "description": (
            "强势趋势股策略：MA5 / MA20 多头排列 + 当前 RSI 严重超买，"
            "等回踩 MA5 ±2% 内入场，RSI<85 放宽超买上限等强势回踩；持仓 8-10 天，"
            "+12% 止盈 / -5% 止损 / RSI>80 退出。"
        ),
        "dsl": {
            "name": "600506_统一股份_强势回踩",
            "description": "强势回踩 MA5 入场，RSI 80 / +12% / 10 日 / -5% 多重退出",
            "applicable_codes": ["600506"],
            "entries": [
                {
                    "when": {
                        "all_of": [
                            # 站上 MA20（趋势仍在）
                            {"indicator": "bias_ma", "period": 20, "op": ">", "value": 0},
                            # 接近 MA5（回踩 ±2% 内）
                            {"indicator": "bias_ma", "period": 5, "op": "<=", "value": 0.02},
                            {"indicator": "bias_ma", "period": 5, "op": ">=", "value": -0.03},
                            # RSI 防追高（放宽到 85，等强势回踩）
                            {"indicator": "rsi", "period": 14, "op": "<", "value": 85},
                        ]
                    },
                    "size_pct": 0.95,
                    "label": "pullback_to_ma5",
                },
            ],
            "exits": [
                {
                    "when": {
                        "any_of": [
                            {"indicator": "rsi", "period": 14, "op": ">", "value": 80},
                            {"event": "max_holding_reached", "days": 10},
                            {"event": "total_pnl_pct", "op": ">=", "threshold": 0.12},
                        ]
                    },
                    "fraction": 1.0,
                    "label": "rsi_or_target_or_max_hold",
                },
            ],
            "position_sizing": {"type": "pct_of_cash", "size": 0.95},
            "stop_loss": {"type": "pct", "pct": 0.05},
            "take_profit": {"type": "none"},
        },
    },
    "002245": {
        "account_id": 6,
        "name": "002245_蔚蓝锂芯_突破回踩",
        "description": (
            "强势突破型：站上 MA20 但偏离 < 5%（避免追高）+ RSI 健康区间 50-70；"
            "持仓 12 天，+15% 止盈 / -6% 止损 / RSI>78 退出。"
        ),
        "dsl": {
            "name": "002245_蔚蓝锂芯_突破回踩",
            "description": "MA20 突破回踩 + RSI 50-70 健康多头",
            "applicable_codes": ["002245"],
            "entries": [
                {
                    "when": {
                        "all_of": [
                            {"indicator": "bias_ma", "period": 20, "op": ">", "value": 0},
                            {"indicator": "bias_ma", "period": 20, "op": "<", "value": 0.05},
                            {"indicator": "rsi", "period": 14, "op": ">=", "value": 50},
                            {"indicator": "rsi", "period": 14, "op": "<", "value": 70},
                        ]
                    },
                    "size_pct": 0.95,
                    "label": "ma20_breakout_pullback",
                },
            ],
            "exits": [
                {
                    "when": {
                        "any_of": [
                            {"indicator": "rsi", "period": 14, "op": ">", "value": 78},
                            {"event": "max_holding_reached", "days": 12},
                            {"event": "total_pnl_pct", "op": ">=", "threshold": 0.15},
                        ]
                    },
                    "fraction": 1.0,
                    "label": "rsi_or_target_or_max_hold",
                },
            ],
            "position_sizing": {"type": "pct_of_cash", "size": 0.95},
            "stop_loss": {"type": "pct", "pct": 0.06},
            "take_profit": {"type": "none"},
        },
    },
    "002342": {
        "account_id": 7,
        "name": "002342_巨力索具_高波震荡",
        "description": (
            "超高波动股（年化 85%）：MACD 金叉确认动量 + RSI<60 防追高；"
            "仓位降到 50%，持仓 8 天，+10% 止盈 / -5% 止损 / RSI>75 退出。"
        ),
        "dsl": {
            "name": "002342_巨力索具_高波震荡",
            "description": "MACD 金叉 + RSI<60 入场，半仓 + 窄止损 + 短持仓",
            "applicable_codes": ["002342"],
            "entries": [
                {
                    "when": {
                        "all_of": [
                            {"event": "macd_golden_cross", "days": 5},
                            {"indicator": "rsi", "period": 14, "op": "<", "value": 60},
                            {"indicator": "bias_ma", "period": 20, "op": ">", "value": -0.03},
                        ]
                    },
                    "size_pct": 0.50,
                    "label": "macd_cross_half_position",
                },
            ],
            "exits": [
                {
                    "when": {
                        "any_of": [
                            {"indicator": "rsi", "period": 14, "op": ">", "value": 75},
                            {"event": "max_holding_reached", "days": 8},
                            {"event": "total_pnl_pct", "op": ">=", "threshold": 0.10},
                        ]
                    },
                    "fraction": 1.0,
                    "label": "rsi_or_target_or_max_hold",
                },
            ],
            "position_sizing": {"type": "pct_of_cash", "size": 0.50},
            "stop_loss": {"type": "pct", "pct": 0.05},
            "take_profit": {"type": "none"},
        },
    },
    "601866": {
        "account_id": 8,
        "name": "601866_中远海发_均值回归",
        "description": (
            "横盘震荡低价股：RSI<45 偏弱 + 跌破 MA20 探底入场（放宽自原 RSI<35/bias<-2%）；"
            "持仓 10 天，+6% 止盈 / -4% 止损 / 价格回升站上 MA20 退出。"
        ),
        "dsl": {
            "name": "601866_中远海发_均值回归",
            "description": "RSI 偏弱 + 跌破 MA20 → 均值回归至 MA20 退出",
            "applicable_codes": ["601866"],
            "entries": [
                {
                    "when": {
                        "all_of": [
                            {"indicator": "rsi", "period": 14, "op": "<", "value": 45},
                            {"indicator": "bias_ma", "period": 20, "op": "<", "value": 0},
                        ]
                    },
                    "size_pct": 0.95,
                    "label": "rsi_oversold_below_ma20",
                },
            ],
            "exits": [
                {
                    "when": {
                        "any_of": [
                            # 价格回升站上 MA20（均值回归完成）
                            {"indicator": "bias_ma", "period": 20, "op": ">", "value": 0.005},
                            {"event": "max_holding_reached", "days": 10},
                            {"event": "total_pnl_pct", "op": ">=", "threshold": 0.06},
                        ]
                    },
                    "fraction": 1.0,
                    "label": "back_to_ma20_or_target",
                },
            ],
            "position_sizing": {"type": "pct_of_cash", "size": 0.95},
            "stop_loss": {"type": "pct", "pct": 0.04},
            "take_profit": {"type": "none"},
        },
    },
    "002594": {
        "account_id": 9,
        "name": "002594_比亚迪_超卖反弹",
        "description": (
            "大盘股超卖反弹：RSI<45 偏弱 + 跌破 MA60（放宽自原 RSI<35/bias<-2%）入场；"
            "持仓 15 天，+8% 止盈 / -5% 止损 / RSI>60 退出。"
        ),
        "dsl": {
            "name": "002594_比亚迪_超卖反弹",
            "description": "偏弱（RSI<45 + 跌破 MA60）→ 反弹至 RSI>60 退出",
            "applicable_codes": ["002594"],
            "entries": [
                {
                    "when": {
                        "all_of": [
                            {"indicator": "rsi", "period": 14, "op": "<", "value": 45},
                            {"indicator": "bias_ma", "period": 60, "op": "<", "value": 0},
                        ]
                    },
                    "size_pct": 0.95,
                    "label": "deep_oversold",
                },
            ],
            "exits": [
                {
                    "when": {
                        "any_of": [
                            {"indicator": "rsi", "period": 14, "op": ">", "value": 60},
                            {"event": "max_holding_reached", "days": 15},
                            {"event": "total_pnl_pct", "op": ">=", "threshold": 0.08},
                        ]
                    },
                    "fraction": 1.0,
                    "label": "rsi_or_target_or_max_hold",
                },
            ],
            "position_sizing": {"type": "pct_of_cash", "size": 0.95},
            "stop_loss": {"type": "pct", "pct": 0.05},
            "take_profit": {"type": "none"},
        },
    },
}


_RUNTIME_ID_PATTERN = re.compile(r"^dsl_\d+$")


def _parse_reload_only(raw: str | None) -> set[str] | None:
    """``--reload-only-id`` 解析：返回 runtime_id 集合，None=全量。"""

    if not raw:
        return None
    ids = {tok.strip() for tok in raw.split(",") if tok.strip()}
    bad = [i for i in ids if not _RUNTIME_ID_PATTERN.match(i)]
    if bad:
        raise SystemExit(
            f"--reload-only-id 含非法 runtime_id（期望 dsl_<int>）: {bad}"
        )
    return ids


def _select_codes_for_reload(
    only_runtime_ids: set[str] | None,
) -> dict[str, dict]:
    """根据 only_runtime_ids 过滤 STRATEGIES（None = 全量）。

    匹配规则：读 accounts 表，account_id ↔ 当前 strategy_id；命中则保留。
    这样既可按 dsl_X 指定，也确保不会误改未绑定该 id 的账户。
    """

    if only_runtime_ids is None:
        return STRATEGIES
    with closing(sqlite3.connect(ACCOUNTS_DB)) as conn:
        rows = conn.execute(
            "SELECT id, strategy_id FROM accounts WHERE archived=0"
        ).fetchall()
    aid_to_sid = {int(r[0]): str(r[1]) for r in rows}
    selected: dict[str, dict] = {}
    for code, cfg in STRATEGIES.items():
        current_sid = aid_to_sid.get(cfg["account_id"], "")
        if current_sid in only_runtime_ids:
            selected[code] = cfg
    missing = only_runtime_ids - {
        aid_to_sid.get(cfg["account_id"], "") for cfg in selected.values()
    }
    if missing:
        logger.warning(
            "--reload-only-id 含未绑定到 5 账户的 id（已忽略）：%s",
            sorted(missing),
        )
    return selected


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="setup_5account_strategies",
        description="为 5 个 AI 账户配置 DSL；可选只刷指定 runtime_id 保留对照组。",
    )
    parser.add_argument(
        "--reload-only-id",
        dest="reload_only_id",
        default=None,
        help="逗号分隔的 runtime_id 列表（如 dsl_55,dsl_58）。"
        "仅归档/重建命中的策略，其余保留不动。缺省=全量重建。",
    )
    args = parser.parse_args(argv)

    only_ids = _parse_reload_only(args.reload_only_id)
    targets = _select_codes_for_reload(only_ids)

    if only_ids is not None and not targets:
        logger.warning(
            "--reload-only-id=%s 未命中任何账户当前绑定，退出无操作。",
            sorted(only_ids),
        )
        return

    store = get_strategy_store()

    # Step 1: 归档现有 promoted DSL（全量=全部，selective=仅命中的 runtime_id）
    logger.info("== Step 1: 归档现有 promoted 策略 ==")
    archived_n = 0
    for s in store.list(latest_per_name=True):
        if not (s.promoted and not s.archived):
            continue
        if only_ids is not None and s.runtime_id() not in only_ids:
            continue
        store.archive(s.id)
        archived_n += 1
        logger.info("  archived: %s (id=%d, runtime=%s)", s.name, s.id, s.runtime_id())
    logger.info("共归档 %d 个（only_ids=%s）", archived_n, sorted(only_ids) if only_ids else "ALL")

    # Step 2: 校验目标 DSL（先 dry compile，避免一半成功一半失败）
    logger.info("\n== Step 2: 校验 %d 套 DSL ==", len(targets))
    parsed: dict[str, tuple] = {}
    for code, cfg in targets.items():
        try:
            spec = validate_dsl_payload(cfg["dsl"])
            klass = compile_dsl(spec)
            parsed[code] = (spec, klass, cfg)
            logger.info("  ✓ %s %s 校验通过", code, cfg["name"])
        except Exception as exc:
            logger.error("  ✗ %s 校验失败: %s", code, exc)
            raise

    # Step 3: 入库 + promote + 绑定账户
    logger.info("\n== Step 3: 入库 + promote + 账户绑定 ==")
    bind_pairs: list[tuple[int, str]] = []  # (account_id, runtime_id)
    for code, (spec, klass, cfg) in parsed.items():
        rec = store.save_new(
            name=cfg["name"],
            description=cfg["description"],
            dsl=cfg["dsl"],
        )
        store.mark_promoted(rec.id, True)
        promote_dsl(rec.runtime_id(), klass)
        logger.info(
            "  ✓ %s → %s (account #%d)",
            cfg["name"], rec.runtime_id(), cfg["account_id"],
        )
        bind_pairs.append((cfg["account_id"], rec.runtime_id()))

    # Step 4: UPDATE accounts.strategy_id
    # 用 closing(...) 包裹保证异常时连接也能释放，避免 sqlite WAL 残留
    logger.info("\n== Step 4: 更新账户绑定 ==")
    with closing(sqlite3.connect(ACCOUNTS_DB)) as conn:
        for aid, sid in bind_pairs:
            conn.execute(
                "UPDATE accounts SET strategy_id=?, updated_at=datetime('now') WHERE id=?",
                (sid, aid),
            )
        conn.commit()

        logger.info("\n== Step 5: 现状 ==")
        for r in conn.execute(
            "SELECT id, name, strategy_id FROM accounts WHERE archived=0 ORDER BY id"
        ):
            logger.info("  acct %d %s → %s", r[0], r[1], r[2])

    logger.info("\n✅ 完成。下次 EOD pipeline (cron 17:00) 会按新策略生成信号。")


if __name__ == "__main__":
    main()
