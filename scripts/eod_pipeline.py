"""每日 EOD 信号流水 — 收盘后 17:30 自动跑 (cron / launchd) 或手动触发.

流程:
  1. 拉取 watchlist 全集 + HS300 当日 OHLCV
  2. 拉取停牌列表
  3. 跑研究分 (research/scorer)
  4. for each 账户 (跳过 strategy_id='benchmark_hs300' 和 'manual'):
       a. 按账户的 strategy_id 决定信号生成规则
       b. 风控过滤
       c. 通过的信号 → enqueue 到 pending_orders, match_date = next_trading_day(today)
  5. 飞书推送：每个账户一张卡片
  6. 落库：写到 data/eod_logs/{date}.json

设计要点：
- **时间走 utils.clock**：所有 ``datetime.now()`` / ``date.today()`` 走
  :mod:`utils.clock`，使 replay 模式（VirtualClock）自动生效。
- **失败软处理**：单只数据 / 单账户失败仅 warn，不阻塞整体流水；
  飞书推送失败不影响 pending_orders 入队。
- **mock 友好**：所有外部依赖（akshare、研究分、飞书）都通过模块顶层
  函数引用，单测可直接 monkeypatch。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from backtest.feed import load_backtrader_data
from broker import accounts as accounts_mod
from data import halts as halts_mod
from data import index_fetcher
from data import pending_orders as pending_mod
from data import watchlist_store as wl_store_mod
from research.scorer import score_dataframe
from risk import filter_signals, load_risk_rules
from signals.atr import compute_atr, compute_atr_stops
from signals import feishu as feishu_mod
from signals import store as signal_store_mod
from utils.clock import now_iso, today as clock_today

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOGS_DIR = PROJECT_ROOT / "data" / "eod_logs"

# 默认每条信号建议下单数量（A 股最小 100 股，正式版会改用仓位管理）
DEFAULT_ORDER_QTY: int = 100

# 跳过的策略类型（不参与 EOD 信号生成）
SKIP_STRATEGY_IDS = frozenset({"benchmark_hs300", ""})

# 仅生成建议（写入 eod_logs 但不入 pending_orders）
ADVISORY_STRATEGY_IDS = frozenset({"manual"})


# ---------------------------------------------------------------------- #
# 结果数据类
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class EODResult:
    """单次 EOD 流水汇总结果（不可变）。"""

    target_date: date
    accounts_processed: list[int]
    signals_total: int
    signals_passed: int
    signals_blocked: int
    signals_halted: int
    pending_enqueued: int
    push_success: bool
    elapsed_seconds: float
    accounts_breakdown: dict[int, dict[str, Any]]
    log_path: Path

    def to_serializable(self) -> dict[str, Any]:
        """转为 JSON 可序列化 dict。"""
        d = asdict(self)
        d["target_date"] = self.target_date.isoformat()
        d["log_path"] = str(self.log_path)
        # accounts_breakdown 内部值已是基础类型；accounts_processed 是 list[int]
        return d


# ---------------------------------------------------------------------- #
# 辅助：交易日计算
# ---------------------------------------------------------------------- #
def _next_trading_day(today_d: date) -> date:
    """简单版：今日 + 1，若是周六/日，向后顺延到周一.

    TODO: 接入交易日历（含 A 股节假日）做完整版。
    """
    nxt = today_d + timedelta(days=1)
    # weekday: Mon=0 ... Sun=6
    if nxt.weekday() == 5:  # Saturday
        nxt = nxt + timedelta(days=2)
    elif nxt.weekday() == 6:  # Sunday
        nxt = nxt + timedelta(days=1)
    return nxt


# ---------------------------------------------------------------------- #
# 数据拉取（薄包装，方便 mock）
# ---------------------------------------------------------------------- #
def _date_range(target: date, lookback_days: int = 120) -> tuple[str, str]:
    end = target.strftime("%Y%m%d")
    start = (target - timedelta(days=lookback_days)).strftime("%Y%m%d")
    return start, end


def _fetch_watchlist_data(
    watchlist: list[dict[str, str]],
    target: date,
) -> dict[str, Any]:
    """拉取 watchlist 当日 OHLCV，返回 ``{code: {df, score}}`` 映射.

    单只失败仅 warn，跳过；下游会在缺失 score 时直接跳过该股票。
    """
    start, end = _date_range(target)
    bundle: dict[str, Any] = {}
    for item in watchlist:
        code, name = item["code"], item.get("name", "")
        try:
            feed = load_backtrader_data(
                stock_code=code,
                start_date=start,
                end_date=end,
                name=code,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("加载 %s(%s) 数据失败，跳过: %s", name, code, exc)
            continue
        df = feed.params.dataname  # AStockData 的底层 DataFrame
        try:
            score = score_dataframe(df, code=code, name=name)
        except Exception as exc:  # noqa: BLE001
            logger.warning("研究分 %s(%s) 计算失败: %s", name, code, exc)
            continue
        if score is None:
            logger.debug("研究分 %s(%s) 数据不足，跳过", name, code)
            continue
        bundle[code] = {"df": df, "score": score, "name": name}
    return bundle


# ---------------------------------------------------------------------- #
# 策略 → 信号生成规则（in-code dispatch）
# ---------------------------------------------------------------------- #
def _signals_for_sma_cross(
    research_bundle: dict[str, Any],
    held_codes: set[str],
) -> list[dict[str, Any]]:
    """sma_cross：score>=70 且 signal in (BUY, STRONG_BUY) → BUY；
    持仓亏损或 ATR 信号缺失暂不在此处理（B2 撮合时按 ATR 止损出）。
    """
    out: list[dict[str, Any]] = []
    for code, data in research_bundle.items():
        score = data["score"]
        if score.score >= 70 and score.signal in ("BUY", "STRONG_BUY"):
            if code in held_codes:
                continue  # 已持仓不重复 BUY
            out.append(_build_signal(code, data, side="BUY", strategy="sma_cross"))
    return out


def _signals_for_macd(
    research_bundle: dict[str, Any],
    held_codes: set[str],
) -> list[dict[str, Any]]:
    """macd: score>=65 + macd 金叉 + 零轴上方 → BUY；MACD 死叉 → SELL。"""
    out: list[dict[str, Any]] = []
    for code, data in research_bundle.items():
        score = data["score"]
        macd = score.indicators.macd
        if (
            score.score >= 65
            and macd.cross == "GOLDEN_CROSS"
            and macd.above_zero
            and code not in held_codes
        ):
            out.append(_build_signal(code, data, side="BUY", strategy="macd"))
        elif macd.cross == "DEATH_CROSS" and code in held_codes:
            out.append(_build_signal(code, data, side="SELL", strategy="macd"))
    return out


def _signals_for_mean_reversion(
    research_bundle: dict[str, Any],
    held_codes: set[str],
) -> list[dict[str, Any]]:
    """mean_reversion: score>=60 + bias_ma5 < -5% → BUY；bias_ma5 > 3% → SELL。"""
    out: list[dict[str, Any]] = []
    for code, data in research_bundle.items():
        score = data["score"]
        bias_pct = score.indicators.bias.bias_ma5_pct
        if (
            score.score >= 60
            and bias_pct < -5.0
            and code not in held_codes
        ):
            out.append(
                _build_signal(code, data, side="BUY", strategy="mean_reversion")
            )
        elif bias_pct > 3.0 and code in held_codes:
            out.append(
                _build_signal(code, data, side="SELL", strategy="mean_reversion")
            )
    return out


# 策略 ID → 信号生成函数
STRATEGY_DISPATCH: dict[str, Any] = {
    "sma_cross": _signals_for_sma_cross,
    "macd": _signals_for_macd,
    "mean_reversion": _signals_for_mean_reversion,
}


def _signals_for_dsl(
    research_bundle: dict[str, Any],
    held_codes: set[str],
    *,
    strategy_id: str,
    broker: Any | None = None,
    target_date: date | None = None,
) -> list[dict[str, Any]]:
    """AI / DSL 策略的信号生成器（Sprint 15 重写为 pandas 评估器）.

    旧版用 mini-cerebro 每天跑全段 + 只看最后一根 bar，对多腿状态机失效。
    新版直接用 :func:`strategies.dsl.evaluator.evaluate_dsl`：
    - 指标用 pandas 计算（O(N)，按 code 一次性算好缓存）
    - 状态从 broker 的真实 trades / position 推导（leg_buy_count / avg_cost / holding_days）
    - 与持仓周期同步，不会因「mini-cerebro 单独跑历史」与真实状态错位

    入参：
    - ``broker``：真实 PaperBroker 实例（用于推导状态）。replay 调度时传入；
      为 None 时按空仓 / leg_buy_count=0 评估（兼容旧调用方）
    - ``target_date``：当前评估日。
    """

    from llm.strategy.store import get_strategy_store  # noqa: PLC0415
    from strategies.dsl.evaluator import (  # noqa: PLC0415
        BrokerState,
        derive_broker_state,
        evaluate_dsl,
    )
    from strategies.dsl.spec import validate_dsl_payload  # noqa: PLC0415

    if not strategy_id.startswith("dsl_"):
        logger.warning("非 DSL 策略 id: %s", strategy_id)
        return []

    try:
        record_id = int(strategy_id.split("_", 1)[1])
    except (ValueError, IndexError):
        logger.warning("DSL strategy_id 格式错误: %s", strategy_id)
        return []

    record = get_strategy_store().get(record_id)
    if record is None or record.archived:
        logger.warning("DSL 策略 %s 未在 store 中或已归档", strategy_id)
        return []

    try:
        dsl = validate_dsl_payload(record.dsl)
    except Exception as exc:  # noqa: BLE001
        logger.warning("DSL %s 校验失败: %s", strategy_id, exc)
        return []

    today = target_date or clock_today()

    out: list[dict[str, Any]] = []
    for code, data in research_bundle.items():
        df = data.get("df")
        if df is None or len(df) < 5:
            continue
        # 推导该账户在 code 上的状态
        if broker is not None:
            try:
                state = derive_broker_state(broker, code, today)
            except Exception as exc:  # noqa: BLE001
                logger.warning("derive_broker_state %s × %s 失败: %s", strategy_id, code, exc)
                state = BrokerState()
        else:
            state = BrokerState()  # 兼容：无 broker 时按空仓评估

        try:
            result = evaluate_dsl(dsl, df, today, state)
        except Exception as exc:  # noqa: BLE001
            logger.warning("DSL %s × %s 评估失败: %s", strategy_id, code, exc)
            continue

        if not result.signals:
            continue

        for sig in result.signals:
            # held_codes 过滤
            if sig.side == "BUY" and code in held_codes:
                continue
            if sig.side == "SELL" and code not in held_codes:
                continue

            payload = _build_signal(code, data, side=sig.side, strategy=strategy_id)
            payload["reason"] = sig.reason
            payload["dsl_label"] = sig.label

            # 计算 qty —— 关键：这是 Sprint 15 新增的多腿仓位支持
            score = data.get("score")
            price = float(score.last_close) if score else float(df.iloc[-1]["close"])
            if sig.side == "BUY" and sig.size_pct is not None and broker is not None:
                init_cash = float(broker.get_initial_cash())
                target_value = init_cash * sig.size_pct
                qty = int(target_value / max(price, 1e-9) // 100) * 100
                if qty < 100:
                    continue  # 低于 1 手，跳过这个信号
                payload["qty"] = qty
            elif sig.side == "SELL" and sig.fraction is not None and broker is not None:
                positions = broker.get_positions({})
                pos = positions.get(code)
                if pos is None or pos.qty <= 0:
                    continue
                qty = int(float(pos.qty) * sig.fraction // 100) * 100
                if qty < 100:
                    qty = int(pos.qty)  # 不足 1 手时全平
                payload["qty"] = qty

            out.append(payload)
    return out


def _build_signal(
    code: str,
    data: dict[str, Any],
    side: str,
    strategy: str,
) -> dict[str, Any]:
    """把 research bundle + side + strategy 包装成统一信号 dict。"""
    score = data["score"]
    df = data["df"]
    payload: dict[str, Any] = {
        "type": side,
        "code": code,
        "name": data.get("name", ""),
        "price": float(score.last_close),
        "date": score.last_date,
        "strategy": strategy,
        "reason": _reason_for(strategy, side, score.score),
        "score": float(score.score),
    }
    if side == "BUY":
        try:
            atr = compute_atr(df)
            if atr is not None:
                stops = compute_atr_stops(score.last_close, atr)
                if stops is not None:
                    payload["atr"] = stops.atr
                    payload["stop_loss"] = stops.stop_loss
                    payload["take_profit"] = stops.take_profit
        except Exception as exc:  # noqa: BLE001
            logger.debug("ATR 计算 %s 失败: %s", code, exc)
    return payload


def _reason_for(strategy: str, side: str, score_val: float) -> str:
    if strategy == "sma_cross":
        return f"sma_cross {side}（综合分 {score_val:.1f}）"
    if strategy == "macd":
        return f"macd {side}（综合分 {score_val:.1f}）"
    if strategy == "mean_reversion":
        return f"mean_reversion {side}（综合分 {score_val:.1f}）"
    return f"{strategy} {side}"


# ---------------------------------------------------------------------- #
# 风控 + 入队
# ---------------------------------------------------------------------- #
def _filter_halted(
    signals: list[dict[str, Any]],
    target_date: date,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """二次过滤：剔除当日停牌的信号。返回 (剩余, 被剔除)。"""
    remaining: list[dict[str, Any]] = []
    halted: list[dict[str, Any]] = []
    for sig in signals:
        code = str(sig.get("code", ""))
        try:
            if halts_mod.is_halted(code, target_date):
                halted.append({**sig, "halt_reason": "当日停牌"})
                continue
        except Exception as exc:  # noqa: BLE001
            logger.warning("停牌检查 %s 失败（按未停牌处理）: %s", code, exc)
        remaining.append(sig)
    return remaining, halted


def _process_account(
    *,
    account_id: int,
    strategy_id: str,
    research_bundle: dict[str, Any],
    target_date: date,
    next_match_date: date,
    rules: Any,
    pending_store: pending_mod.PendingOrderStore,
    manager: accounts_mod.AccountManager,
) -> dict[str, Any]:
    """处理单账户：信号生成 → 风控 → 停牌过滤 → enqueue.

    返回该账户的 breakdown dict。
    """
    breakdown: dict[str, Any] = {
        "strategy_id": strategy_id,
        "signals_total": 0,
        "signals_passed": 0,
        "signals_blocked": 0,
        "signals_halted": 0,
        "pending_enqueued": 0,
        "passed_signals": [],
        "blocked_signals": [],
        "halted_signals": [],
        "advisory": False,
        "skipped": False,
        "skip_reason": "",
    }

    if strategy_id in SKIP_STRATEGY_IDS:
        breakdown["skipped"] = True
        breakdown["skip_reason"] = f"strategy_id='{strategy_id}' 不参与 EOD 流水"
        return breakdown

    is_advisory = strategy_id in ADVISORY_STRATEGY_IDS
    if is_advisory:
        breakdown["advisory"] = True

    # 先拿 broker（dispatcher 可能需要它）
    try:
        broker = manager.get_broker(account_id)
        held_codes = set(broker.get_positions({}).keys())
    except Exception as exc:  # noqa: BLE001
        logger.warning("账户 #%d 取持仓失败（按空持仓处理）: %s", account_id, exc)
        broker = None
        held_codes = set()

    dispatcher = STRATEGY_DISPATCH.get(strategy_id)
    if dispatcher is None and strategy_id.startswith("dsl_"):
        # AI / DSL 策略：闭包绑定 strategy_id + broker + target_date
        # broker 给 evaluator 推导多腿状态；target_date 给「今天是哪一天」
        dispatcher = lambda bundle, held, sid=strategy_id, br=broker, td=target_date: _signals_for_dsl(  # noqa: E731
            bundle, held, strategy_id=sid, broker=br, target_date=td,
        )
    if dispatcher is None and not is_advisory:
        breakdown["skipped"] = True
        breakdown["skip_reason"] = f"未知 strategy_id='{strategy_id}'"
        logger.warning(
            "账户 #%d 使用未知策略 %r，已跳过", account_id, strategy_id
        )
        return breakdown

    # 1. 生成信号
    if is_advisory:
        # advisory 账户：用 sma_cross + macd + mean_reversion 的并集做建议
        all_signals: list[dict[str, Any]] = []
        for fn in (
            _signals_for_sma_cross,
            _signals_for_macd,
            _signals_for_mean_reversion,
        ):
            try:
                all_signals.extend(fn(research_bundle, held_codes))
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "advisory 账户 #%d 子策略失败: %s", account_id, exc
                )
        signals = all_signals
    else:
        try:
            signals = dispatcher(research_bundle, held_codes)
        except Exception as exc:  # noqa: BLE001
            logger.exception("账户 #%d 信号生成失败: %s", account_id, exc)
            signals = []

    breakdown["signals_total"] = len(signals)

    # 2. 风控
    try:
        # 取当前价格用于 RiskContext
        prices = {
            c: float(d["score"].last_close) for c, d in research_bundle.items()
        }
        try:
            ctx = broker.get_risk_context(prices)
        except Exception:
            ctx = None
        passed, blocked = filter_signals(signals, context=ctx, rules=rules)
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "账户 #%d 风控过滤失败（按全部放行处理）: %s", account_id, exc
        )
        passed, blocked = signals, []

    breakdown["signals_blocked"] = len(blocked)
    breakdown["blocked_signals"] = blocked

    # 3. 停牌过滤
    passed_after_halt, halted = _filter_halted(passed, target_date)
    breakdown["signals_halted"] = len(halted)
    breakdown["halted_signals"] = halted
    breakdown["signals_passed"] = len(passed_after_halt)
    breakdown["passed_signals"] = passed_after_halt

    # 4. 入待执行队列（advisory 不入队）
    if is_advisory:
        logger.info(
            "advisory 账户 #%d 生成 %d 条建议（不入队）",
            account_id,
            len(passed_after_halt),
        )
        return breakdown

    enqueued = 0
    match_date_str = next_match_date.isoformat()
    for sig in passed_after_halt:
        # AI / DSL 策略可以在 signal 里带 ``qty``（基于 size_pct 折算后的真实股数）
        # 没有时回退到默认 100 股
        qty = float(sig.get("qty") or DEFAULT_ORDER_QTY)
        try:
            pending_store.enqueue(
                account_id=account_id,
                code=str(sig["code"]),
                name=str(sig.get("name", "")),
                side=str(sig["type"]),
                qty=qty,
                target_price=float(sig["price"]),
                match_date=match_date_str,
                stop_loss=sig.get("stop_loss"),
                take_profit=sig.get("take_profit"),
                as_of=now_iso(),
            )
            enqueued += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "账户 #%d enqueue %s %s 失败: %s",
                account_id,
                sig.get("type"),
                sig.get("code"),
                exc,
            )
    breakdown["pending_enqueued"] = enqueued
    return breakdown


# ---------------------------------------------------------------------- #
# 推送
# ---------------------------------------------------------------------- #
def _push_summary(
    target_date: date,
    breakdowns: dict[int, dict[str, Any]],
    manager: accounts_mod.AccountManager,
) -> bool:
    """每个账户一张飞书卡片。任一失败仅 warn，整体仍返回 True 当所有都成功。"""
    all_ok = True
    for aid, br in breakdowns.items():
        if br.get("skipped"):
            continue
        try:
            spec = manager.get(aid)
            account_name = spec.name
        except Exception:
            account_name = f"账户 #{aid}"

        signals_today: list[dict[str, Any]] = list(br.get("passed_signals", []))
        # 把 blocked 也带上（前缀 BLOCKED-）
        for b in br.get("blocked_signals", []):
            signals_today.append(
                {
                    **b,
                    "type": f"BLOCKED-{b.get('type', '')}",
                    "reason": b.get(
                        "risk_reason", b.get("reason", "")
                    ),
                }
            )

        stats = {
            "positions": 0,
            "positions_detail": [],
            "daily_pnl": None,
        }
        try:
            ok = feishu_mod.send_daily_summary(
                date=f"{target_date.isoformat()} · {account_name}",
                stats=stats,
                signals_today=signals_today,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("账户 #%d 推送失败: %s", aid, exc)
            ok = False
        if not ok:
            all_ok = False
    return all_ok


# ---------------------------------------------------------------------- #
# 落库
# ---------------------------------------------------------------------- #
def _write_log(
    *,
    logs_dir: Path,
    result_dict: dict[str, Any],
) -> Path:
    logs_dir.mkdir(parents=True, exist_ok=True)
    target_date = result_dict["target_date"]
    path = logs_dir / f"{target_date}.json"
    try:
        path.write_text(
            json.dumps(result_dict, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("写入 EOD 日志失败 %s: %s", path, exc)
    return path


def _serialize_breakdown_for_log(
    breakdowns: dict[int, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """JSON 友好版 breakdown：剔除非基础类型（如 indicator 对象）。"""
    out: dict[str, dict[str, Any]] = {}
    for aid, br in breakdowns.items():
        clean = {
            k: v
            for k, v in br.items()
            if k not in {"passed_signals", "blocked_signals", "halted_signals"}
        }
        clean["passed_signals"] = [_clean_signal(s) for s in br.get("passed_signals", [])]
        clean["blocked_signals"] = [
            _clean_signal(s) for s in br.get("blocked_signals", [])
        ]
        clean["halted_signals"] = [
            _clean_signal(s) for s in br.get("halted_signals", [])
        ]
        out[str(aid)] = clean
    return out


def _clean_signal(sig: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in sig.items()
        if isinstance(v, (str, int, float, bool, type(None)))
    }


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def main(
    target_date: date | None = None,
    account_ids: list[int] | None = None,
    push: bool = True,
    config_path: Path | None = None,
    logs_dir: Path | None = None,
    watchlist_override: list[str] | tuple[str, ...] | None = None,
    manager: "accounts_mod.AccountManager | None" = None,
    pending_store: "pending_mod.PendingOrderStore | None" = None,
) -> EODResult:
    """跑一次 EOD 流水。

    :param target_date: 目标日期；缺省 = :func:`utils.clock.today`。
    :param account_ids: 仅处理指定账户；缺省 = 所有非 benchmark/skip 账户。
    :param push: False 时禁用飞书推送（replay 默认）。
    :param config_path: 风控规则 YAML 路径；缺省走 :func:`risk.load_risk_rules`。
    :param logs_dir: 落库目录；缺省 ``data/eod_logs``。
    :param watchlist_override: 覆盖默认 watchlist（仅 replay / 测试用）；
        给定时只跑这些 code，不读全局 ``watchlist_store``。
    :param manager: 账户管理器；缺省走默认单例。Replay 注入临时 manager
        以隔离账户数据。
    :param pending_store: pending_orders 仓库；缺省走默认单例。Replay
        注入临时 store 隔离订单队列。
    """
    started = time.perf_counter()
    target = target_date or clock_today()
    logs_dir = logs_dir or DEFAULT_LOGS_DIR

    if manager is None:
        manager = accounts_mod.get_default_manager()
    if pending_store is None:
        pending_store = pending_mod.get_default_store()

    # 1. 选账户
    all_specs = manager.list(include_archived=False)
    if account_ids is not None:
        wanted = set(int(a) for a in account_ids)
        specs = [s for s in all_specs if s.id in wanted]
    else:
        specs = [
            s
            for s in all_specs
            if s.strategy_id not in SKIP_STRATEGY_IDS
        ]

    # 2. 加载 watchlist + 跑研究分
    if watchlist_override is not None:
        watchlist = [{"code": str(c), "name": ""} for c in watchlist_override]
    else:
        try:
            watchlist = [
                {"code": it["code"], "name": it["name"]}
                for it in wl_store_mod.get_default_store().list_all()
            ]
        except Exception as exc:  # noqa: BLE001
            logger.warning("加载 watchlist 失败: %s", exc)
            watchlist = []

    research_bundle: dict[str, Any] = {}
    if watchlist:
        research_bundle = _fetch_watchlist_data(watchlist, target)
    logger.info(
        "EOD %s | 账户=%d watchlist=%d 有效研究分=%d",
        target,
        len(specs),
        len(watchlist),
        len(research_bundle),
    )

    # 3. HS300 当日 OHLCV（仅墙钟模式拉取；replay/虚拟时钟时跳过避免每日 AKShare 阻塞）
    from utils.clock import is_virtual

    if not is_virtual():
        try:
            index_fetcher.fetch_index_daily(symbol=index_fetcher.HS300_SYMBOL)
        except Exception as exc:  # noqa: BLE001
            logger.warning("拉取 HS300 日线失败（不阻塞）: %s", exc)
    else:
        logger.debug("VirtualClock 模式 — 跳过 HS300 拉取")

    # 4. 当日停牌列表预热
    try:
        halts_mod.load_halts(target)
    except Exception as exc:  # noqa: BLE001
        logger.warning("加载停牌列表失败（按无停牌处理）: %s", exc)

    # 5. 风控规则
    try:
        rules = load_risk_rules(config_path=config_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("加载风控规则失败（使用默认）: %s", exc)
        from risk import RiskRules

        rules = RiskRules()

    # 6. 逐账户跑
    next_match = _next_trading_day(target)
    breakdowns: dict[int, dict[str, Any]] = {}
    for spec in specs:
        try:
            br = _process_account(
                account_id=spec.id,
                strategy_id=spec.strategy_id,
                research_bundle=research_bundle,
                target_date=target,
                next_match_date=next_match,
                rules=rules,
                pending_store=pending_store,
                manager=manager,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("账户 #%d EOD 处理失败: %s", spec.id, exc)
            br = {
                "strategy_id": spec.strategy_id,
                "skipped": True,
                "skip_reason": f"处理异常: {exc}",
                "signals_total": 0,
                "signals_passed": 0,
                "signals_blocked": 0,
                "signals_halted": 0,
                "pending_enqueued": 0,
                "passed_signals": [],
                "blocked_signals": [],
                "halted_signals": [],
                "advisory": False,
            }
        breakdowns[spec.id] = br

    # 7. 信号历史落库（合并所有 passed/blocked，便于事后查询）
    all_passed: list[dict[str, Any]] = []
    all_blocked: list[dict[str, Any]] = []
    for br in breakdowns.values():
        all_passed.extend(br.get("passed_signals", []))
        all_blocked.extend(br.get("blocked_signals", []))
    try:
        signal_store_mod.get_default_store().record_run(
            passed=all_passed,
            blocked=all_blocked,
            run_at=now_iso(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("写入 signal store 失败: %s", exc)

    # 8. 推送
    push_ok = True
    if push:
        try:
            push_ok = _push_summary(target, breakdowns, manager)
        except Exception as exc:  # noqa: BLE001
            logger.warning("推送阶段抛错（不阻塞）: %s", exc)
            push_ok = False
    else:
        logger.info("push=False（replay 模式），跳过飞书推送")

    # 9. 汇总 + 落库
    elapsed = time.perf_counter() - started
    signals_total = sum(br.get("signals_total", 0) for br in breakdowns.values())
    signals_passed = sum(br.get("signals_passed", 0) for br in breakdowns.values())
    signals_blocked = sum(br.get("signals_blocked", 0) for br in breakdowns.values())
    signals_halted = sum(br.get("signals_halted", 0) for br in breakdowns.values())
    pending_enqueued = sum(
        br.get("pending_enqueued", 0) for br in breakdowns.values()
    )

    log_path = logs_dir / f"{target.isoformat()}.json"
    log_payload = {
        "target_date": target.isoformat(),
        "accounts_processed": [s.id for s in specs],
        "signals_total": signals_total,
        "signals_passed": signals_passed,
        "signals_blocked": signals_blocked,
        "signals_halted": signals_halted,
        "pending_enqueued": pending_enqueued,
        "push_success": push_ok,
        "elapsed_seconds": round(elapsed, 4),
        "accounts_breakdown": _serialize_breakdown_for_log(breakdowns),
        "log_path": str(log_path),
        "generated_at": now_iso(),
    }
    _write_log(logs_dir=logs_dir, result_dict=log_payload)

    result = EODResult(
        target_date=target,
        accounts_processed=[s.id for s in specs],
        signals_total=signals_total,
        signals_passed=signals_passed,
        signals_blocked=signals_blocked,
        signals_halted=signals_halted,
        pending_enqueued=pending_enqueued,
        push_success=push_ok,
        elapsed_seconds=round(elapsed, 4),
        accounts_breakdown={
            aid: {
                k: v
                for k, v in br.items()
                if k
                not in {"passed_signals", "blocked_signals", "halted_signals"}
            }
            for aid, br in breakdowns.items()
        },
        log_path=log_path,
    )
    logger.info(
        "EOD 完成 target=%s 账户=%d 信号=%d/%d/%d/%d enqueued=%d push=%s 耗时=%.2fs",
        target,
        len(specs),
        signals_total,
        signals_passed,
        signals_blocked,
        signals_halted,
        pending_enqueued,
        push_ok,
        elapsed,
    )
    return result


__all__ = [
    "EODResult",
    "main",
    "DEFAULT_LOGS_DIR",
    "DEFAULT_ORDER_QTY",
    "STRATEGY_DISPATCH",
]


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    main()
