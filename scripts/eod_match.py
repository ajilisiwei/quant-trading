"""开盘撮合脚本 — 每天 09:35 触发 (cron / launchd) 或手动调用.

流程 (按 §4.3 + §4.5):

  1. broker.release_t1_locks(today) for every account
  2. pending_orders.list_due_today() → 按 state=PENDING 的全部
  3. 拉取相关 code 的当日 open + 是否停牌 + prev_close + 5d 均额
  4. for each pending order:
       - 数据缺失 → mark_cancelled(CANCELLED_DATA_MISSING)
       - 停牌 → mark_cancelled(CANCELLED_HALTED)
       - BUY 涨停 (open >= upper * 0.999) → mark_cancelled(CANCELLED_LIMIT_UP)
       - SELL 跌停 (open <= lower * 1.001) → mark_cancelled(CANCELLED_LIMIT_DOWN)
       - 流动性约束：qty 截断到 min(requested, max_qty)
       - actual < 100 → mark_cancelled(CANCELLED_LIQUIDITY)
       - 计算费用 (compute_fees) → 现金不足 → mark_cancelled(CANCELLED_INSUFFICIENT_CASH)
       - SELL 持仓不足 → mark_cancelled(CANCELLED_INSUFFICIENT_POSITION)
       - else: broker.submit_order(...) → mark_filled(fill_price=actual_open, fill_qty, trade_id)
  5. 跑完后 expire_stale(today) — 把昨天及之前的 PENDING 一次性清掉
  6. for each account: take_snapshot(today_prices)
  7. 飞书推送：今日撮合摘要 (filled X / cancelled Y by reason / partial Z)
  8. 写日志：data/match_logs/{date}.json

设计要点：

- 时间走 :mod:`utils.clock`：所有 ``datetime.now()`` / ``date.today()`` 走全局时钟，
  使 replay 模式（VirtualClock）自动生效；
- 失败软处理：单订单 / 单账户失败仅 warn，不阻塞整体流水；
- mock 友好：所有外部依赖（行情读取、停牌、飞书）均以模块顶层
  函数引用，单测可直接 monkeypatch；
- **fill_price 使用 T+1 开盘价**（§4.3.3 第 1 步）—— 不是 close 也不是 target_price；
- **release_t1_locks 必须在所有撮合之前**：否则当日 SELL 拿不到 available_qty；
- **take_snapshot 必须在所有撮合之后**：反映成交后的真实状态；
- ``commission`` 参数：当前 ``PaperBroker.submit_order`` 不接受 commission 入参，
  让 broker 用默认 commission，TODO 后续支持注入印花税+过户费差额。
"""

from __future__ import annotations

import json
import logging
import math
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from broker import accounts as accounts_mod
from broker.paper import (
    InsufficientCash as BrokerInsufficientCash,
    InsufficientPosition as BrokerInsufficientPosition,
    InvalidOrder,
    PaperBroker,
)
from data import halts as halts_mod
from data import pending_orders as pending_mod
from data import storage as storage_mod
from data.ashare_rules import compute_limit_prices
from data.fees import FeeModel, compute_fees
from data.liquidity import (
    DEFAULT_LIQUIDITY_PCT,
    LOT_SIZE,
    compute_max_qty,
    truncate_qty,
)
from data.pending_orders import OrderState, PendingOrder
from signals import feishu as feishu_mod
from utils.clock import now_iso, today

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOGS_DIR = PROJECT_ROOT / "data" / "match_logs"


# ---------------------------------------------------------------------- #
# 数据值对象
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class MatchData:
    """单只 code 当日撮合所需的全部数据快照."""

    code: str
    open_price: float
    prev_close: float
    avg_5d_amount: float
    is_halted: bool
    is_missing: bool = False  # 数据完全缺失


@dataclass(frozen=True)
class ExecutionOutcome:
    """单订单撮合执行结果（不可变）."""

    order_id: int
    account_id: int
    code: str
    side: str
    requested_qty: float
    state: OrderState
    fill_price: float | None = None
    fill_qty: float | None = None
    trade_id: int | None = None
    reason: str = ""
    is_partial: bool = False


@dataclass(frozen=True)
class MatchResult:
    """单次撮合流水汇总结果（不可变）."""

    target_date: date
    pending_processed: int
    filled: int
    partial: int
    cancelled_breakdown: dict[str, int]  # by OrderState.value
    accounts_snapshotted: list[int]
    push_success: bool
    elapsed_seconds: float
    log_path: Path
    outcomes: list[ExecutionOutcome] = field(default_factory=list)

    def to_serializable(self) -> dict[str, Any]:
        """转为 JSON 可序列化 dict."""
        return {
            "target_date": self.target_date.isoformat(),
            "pending_processed": self.pending_processed,
            "filled": self.filled,
            "partial": self.partial,
            "cancelled_breakdown": dict(self.cancelled_breakdown),
            "accounts_snapshotted": list(self.accounts_snapshotted),
            "push_success": self.push_success,
            "elapsed_seconds": self.elapsed_seconds,
            "log_path": str(self.log_path),
            "outcomes": [
                {
                    "order_id": o.order_id,
                    "account_id": o.account_id,
                    "code": o.code,
                    "side": o.side,
                    "requested_qty": o.requested_qty,
                    "state": o.state.value,
                    "fill_price": o.fill_price,
                    "fill_qty": o.fill_qty,
                    "trade_id": o.trade_id,
                    "reason": o.reason,
                    "is_partial": o.is_partial,
                }
                for o in self.outcomes
            ],
        }


# ---------------------------------------------------------------------- #
# 数据拉取
# ---------------------------------------------------------------------- #
def _read_daily_parquet(code: str) -> pd.DataFrame | None:
    """读取本地 parquet；缺失 / 异常返回 ``None``。"""
    try:
        path = storage_mod.get_stock_path(code, data_type="daily")
    except Exception as exc:  # noqa: BLE001
        logger.warning("解析 %s parquet 路径失败: %s", code, exc)
        return None
    if not path.exists():
        return None
    try:
        return storage_mod.load_dataframe(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 %s 日线 parquet 失败: %s", code, exc)
        return None


def _missing_data(code: str, is_halted: bool) -> MatchData:
    return MatchData(
        code=code,
        open_price=0.0,
        prev_close=0.0,
        avg_5d_amount=0.0,
        is_halted=is_halted,
        is_missing=True,
    )


def _extract_match_data(
    code: str,
    df: pd.DataFrame | None,
    target_date: date,
    is_halted_today: bool,
) -> MatchData:
    """从 DataFrame 中抽取目标日 ``open`` / ``prev_close`` / 5 日均额.

    ``df`` 缺失或目标日缺失时，返回 ``is_missing=True``。
    """
    if df is None or df.empty or "date" not in df.columns:
        return _missing_data(code, is_halted_today)

    try:
        local = df.copy()
        local["date"] = pd.to_datetime(local["date"]).dt.date
        local = local.sort_values("date").reset_index(drop=True)

        same_day = local[local["date"] == target_date]
        if same_day.empty or "open" not in local.columns:
            return _missing_data(code, is_halted_today)
        open_price = float(same_day.iloc[0]["open"])

        prev_rows = local[local["date"] < target_date]
        if prev_rows.empty or "close" not in local.columns:
            return _missing_data(code, is_halted_today)
        prev_close = float(prev_rows.iloc[-1]["close"])

        if "amount" in local.columns and len(prev_rows) > 0:
            window = prev_rows.tail(5)
            amounts = window["amount"].dropna()
            avg_5d = float(amounts.mean()) if not amounts.empty else 0.0
        else:
            avg_5d = 0.0

        if not math.isfinite(open_price) or open_price <= 0:
            return _missing_data(code, is_halted_today)
        if not math.isfinite(prev_close) or prev_close <= 0:
            return _missing_data(code, is_halted_today)

        return MatchData(
            code=code,
            open_price=open_price,
            prev_close=prev_close,
            avg_5d_amount=avg_5d,
            is_halted=is_halted_today,
            is_missing=False,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("抽取 %s 撮合数据失败: %s", code, exc)
        return _missing_data(code, is_halted_today)


def _fetch_match_data(
    codes: set[str], target_date: date
) -> dict[str, MatchData]:
    """对每个 code 一次性拉取: open / prev_close / avg_5d_amount / is_halted.

    优先读 ``data/daily/{code}.parquet``；缺失时标记为 ``is_missing=True``，
    不走 AKShare（避免 replay 时网络依赖）。

    停牌检查使用 :func:`data.halts.is_halted`，缓存缺失时返回 ``False``。
    """
    out: dict[str, MatchData] = {}
    for code in sorted(codes):
        try:
            halted = halts_mod.is_halted(code, target_date)
        except Exception as exc:  # noqa: BLE001
            logger.warning("停牌查询 %s 失败（按未停牌处理）: %s", code, exc)
            halted = False
        df = _read_daily_parquet(code)
        out[code] = _extract_match_data(code, df, target_date, halted)
    return out


# ---------------------------------------------------------------------- #
# 单订单执行
# ---------------------------------------------------------------------- #
def _execute_one_order(
    order: PendingOrder,
    data: MatchData,
    broker: PaperBroker,
    fee_model: FeeModel,
    liquidity_pct: float,
) -> ExecutionOutcome:
    """单订单撮合 → 成交 / 取消, 返回 :class:`ExecutionOutcome`（不写库）.

    调用方负责按 outcome 调 ``mark_filled`` / ``mark_cancelled``。
    """
    base = {
        "order_id": order.id,
        "account_id": order.account_id,
        "code": order.code,
        "side": order.side,
        "requested_qty": order.qty,
    }

    # 1. 数据缺失
    if data.is_missing:
        return ExecutionOutcome(
            **base,
            state=OrderState.CANCELLED_DATA_MISSING,
            reason="当日 open/prev_close 数据缺失",
        )

    # 2. 停牌
    if data.is_halted:
        return ExecutionOutcome(
            **base,
            state=OrderState.CANCELLED_HALTED,
            reason="当日停牌",
        )

    # 3. 涨跌停
    try:
        lower, upper = compute_limit_prices(
            data.prev_close, order.code, order.name
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("计算 %s 涨跌停失败: %s", order.code, exc)
        return ExecutionOutcome(
            **base,
            state=OrderState.CANCELLED_DATA_MISSING,
            reason=f"涨跌停计算失败: {exc}",
        )

    side = order.side.upper()
    open_price = data.open_price
    if side == "BUY":
        if open_price >= upper * 0.999:
            return ExecutionOutcome(
                **base,
                state=OrderState.CANCELLED_LIMIT_UP,
                reason=f"open={open_price:.2f} ≥ 涨停 {upper:.2f} × 0.999",
            )
        fill_price = min(open_price, upper)
    else:  # SELL
        if open_price <= lower * 1.001:
            return ExecutionOutcome(
                **base,
                state=OrderState.CANCELLED_LIMIT_DOWN,
                reason=f"open={open_price:.2f} ≤ 跌停 {lower:.2f} × 1.001",
            )
        fill_price = max(open_price, lower)

    # 4. 流动性约束
    try:
        max_qty = compute_max_qty(
            order.code,
            target_price=fill_price,
            avg_5d_amount=data.avg_5d_amount,
            liquidity_pct=liquidity_pct,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("计算 %s 流动性上限失败: %s", order.code, exc)
        return ExecutionOutcome(
            **base,
            state=OrderState.CANCELLED_LIQUIDITY,
            reason=f"流动性上限计算失败: {exc}",
        )

    requested_int = int(order.qty)
    actual_qty, _reason_code = truncate_qty(requested_int, max_qty)
    if actual_qty < LOT_SIZE:
        return ExecutionOutcome(
            **base,
            state=OrderState.CANCELLED_LIQUIDITY,
            reason=(
                f"max_qty={max_qty} 不足 1 手；"
                f"5日均额={data.avg_5d_amount:.0f} liquidity_pct={liquidity_pct}"
            ),
        )
    is_partial = actual_qty < requested_int

    # 5. 计算费用
    try:
        fee_breakdown = compute_fees(
            side=side,
            code=order.code,
            price=fill_price,
            qty=actual_qty,
            model=fee_model,
        )
        total_fee = float(fee_breakdown["total"])
    except Exception as exc:  # noqa: BLE001
        logger.warning("计算 %s 费用失败: %s", order.code, exc)
        total_fee = 0.0

    gross = fill_price * actual_qty
    if side == "BUY":
        cash_now = broker.get_cash()
        if cash_now + 1e-6 < gross + total_fee:
            return ExecutionOutcome(
                **base,
                state=OrderState.CANCELLED_INSUFFICIENT_CASH,
                reason=(
                    f"需要 {gross + total_fee:.2f}，账户仅有 {cash_now:.2f}"
                ),
            )
    else:  # SELL：T+1 后的 available_qty 必须 ≥ actual_qty
        positions = broker.get_positions(prices={})
        pos = positions.get(order.code)
        avail = float(pos.available_qty) if pos else 0.0
        if avail + 1e-9 < actual_qty:
            return ExecutionOutcome(
                **base,
                state=OrderState.CANCELLED_INSUFFICIENT_POSITION,
                reason=(
                    f"SELL 需要 {actual_qty}，可用 {avail:.0f}（T+1 限制）"
                ),
            )

    # 6. 调 broker.submit_order
    # NOTE: PaperBroker.submit_order 当前不接受 commission 入参；
    #       让 broker 用默认 commission，TODO 后续支持注入印花税+过户费差额。
    try:
        trade = broker.submit_order(
            code=order.code,
            name=order.name,
            side=side,
            price=fill_price,
            qty=float(actual_qty),
            note=f"eod_match order_id={order.id}",
            prev_close=data.prev_close,
            is_halted=False,  # 已在上面检查
            enforce_ashare_rules=True,
        )
    except BrokerInsufficientCash as exc:
        return ExecutionOutcome(
            **base,
            state=OrderState.CANCELLED_INSUFFICIENT_CASH,
            reason=str(exc),
        )
    except BrokerInsufficientPosition as exc:
        return ExecutionOutcome(
            **base,
            state=OrderState.CANCELLED_INSUFFICIENT_POSITION,
            reason=str(exc),
        )
    except InvalidOrder as exc:
        # 下游交易制度兜底
        logger.warning("broker 拒单 %s %s: %s", order.code, side, exc)
        return ExecutionOutcome(
            **base,
            state=OrderState.CANCELLED_LIQUIDITY,
            reason=f"broker 拒单: {exc}",
        )

    # 7. 成交
    final_state = OrderState.PARTIAL if is_partial else OrderState.FILLED
    return ExecutionOutcome(
        **base,
        state=final_state,
        fill_price=fill_price,
        fill_qty=float(actual_qty),
        trade_id=int(trade.id),
        is_partial=is_partial,
        reason="partial" if is_partial else "",
    )


# ---------------------------------------------------------------------- #
# 飞书推送
# ---------------------------------------------------------------------- #
def _push_summary(result: MatchResult) -> bool:
    """飞书一张卡片：filled X / cancelled Y / partial Z."""
    cancelled_lines: list[str] = []
    for state_value, count in sorted(result.cancelled_breakdown.items()):
        cancelled_lines.append(f"{state_value}={count}")
    summary: dict[str, Any] = {
        "positions": 0,
        "positions_detail": [],
    }
    signals_today: list[dict[str, Any]] = [
        {
            "type": o.side,
            "code": o.code,
            "name": o.code,
            "price": o.fill_price or 0.0,
        }
        for o in result.outcomes
        if o.state in (OrderState.FILLED, OrderState.PARTIAL)
    ]
    title = (
        f"开盘撮合 · 处理 {result.pending_processed} 条 · "
        f"成交 {result.filled} · 部分 {result.partial} · "
        f"取消 {sum(result.cancelled_breakdown.values())}"
    )
    if cancelled_lines:
        title += " · " + ",".join(cancelled_lines)
    try:
        return bool(
            feishu_mod.send_daily_summary(
                date=f"{result.target_date.isoformat()} · {title}",
                stats=summary,
                signals_today=signals_today,
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("撮合飞书推送失败: %s", exc)
        return False


# ---------------------------------------------------------------------- #
# 落库
# ---------------------------------------------------------------------- #
def _write_log(logs_dir: Path, payload: dict[str, Any]) -> Path:
    logs_dir.mkdir(parents=True, exist_ok=True)
    target_date_str = payload["target_date"]
    path = logs_dir / f"{target_date_str}.json"
    try:
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("写入撮合日志失败 %s: %s", path, exc)
    return path


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def main(
    target_date: date | None = None,
    push: bool = True,
    fee_model: FeeModel | None = None,
    liquidity_pct: float = DEFAULT_LIQUIDITY_PCT,
    logs_dir: Path | None = None,
    manager: "accounts_mod.AccountManager | None" = None,
    pending_store: "pending_mod.PendingOrderStore | None" = None,
) -> MatchResult:
    """跑一次开盘撮合流水。

    :param target_date: 目标交易日；缺省 = :func:`utils.clock.today`。
    :param push: False 时禁用飞书推送（replay 默认 False）。
    :param fee_model: 费用模型；缺省 = ``FeeModel()``。
    :param liquidity_pct: 单笔可占 5 日均额的比例，默认 1%。
    :param logs_dir: 落库目录；缺省 ``data/match_logs``。
    :param manager: 账户管理器；缺省走默认单例。Replay 注入临时 manager。
    :param pending_store: pending_orders 仓库；缺省走默认单例。Replay 注入。
    """
    started = time.perf_counter()
    target = target_date or today()
    logs_dir = logs_dir or DEFAULT_LOGS_DIR
    fee_model = fee_model or FeeModel()

    if manager is None:
        manager = accounts_mod.get_default_manager()
    if pending_store is None:
        pending_store = pending_mod.get_default_store()

    target_str = target.isoformat()

    # 1. 释放 T+1 锁（每个账户）
    all_specs = manager.list(include_archived=False)
    for spec in all_specs:
        try:
            broker = manager.get_broker(spec.id)
            broker.release_t1_locks(today=target_str)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "账户 #%d release_t1_locks 失败（继续）: %s", spec.id, exc
            )

    # 2. 拉取今日 PENDING 订单
    pending = pending_store.list_due_today(today=target_str)
    pending_processed = len(pending)
    if pending_processed == 0:
        logger.info("撮合 %s · 无待处理 PENDING", target_str)

    # 3. 拉取每个相关 code 的撮合数据
    codes = {o.code for o in pending}
    match_data: dict[str, MatchData] = (
        _fetch_match_data(codes, target) if codes else {}
    )

    # 4. 逐订单执行
    outcomes: list[ExecutionOutcome] = []
    cancelled_breakdown: dict[str, int] = {}
    filled = 0
    partial = 0

    for order in pending:
        data = match_data.get(order.code)
        if data is None:
            data = _missing_data(order.code, is_halted=False)
        try:
            broker = manager.get_broker(order.account_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "订单 #%d 取 broker 失败，跳过: %s", order.id, exc
            )
            continue

        try:
            outcome = _execute_one_order(
                order=order,
                data=data,
                broker=broker,
                fee_model=fee_model,
                liquidity_pct=liquidity_pct,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("订单 #%d 执行抛错: %s", order.id, exc)
            outcome = ExecutionOutcome(
                order_id=order.id,
                account_id=order.account_id,
                code=order.code,
                side=order.side,
                requested_qty=order.qty,
                state=OrderState.CANCELLED_DATA_MISSING,
                reason=f"撮合执行异常: {exc}",
            )

        outcomes.append(outcome)

        # 写库：mark_filled / mark_cancelled
        try:
            if outcome.state in (OrderState.FILLED, OrderState.PARTIAL):
                pending_store.mark_filled(
                    order_id=order.id,
                    fill_price=float(outcome.fill_price or 0.0),
                    fill_qty=float(outcome.fill_qty or 0.0),
                    filled_trade_id=int(outcome.trade_id or 0),
                    partial=outcome.is_partial,
                )
                if outcome.is_partial:
                    partial += 1
                else:
                    filled += 1
            else:
                pending_store.mark_cancelled(
                    order_id=order.id,
                    state=outcome.state,
                    reason=outcome.reason,
                )
                key = outcome.state.value
                cancelled_breakdown[key] = cancelled_breakdown.get(key, 0) + 1
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "订单 #%d 状态写库失败 state=%s reason=%s: %s",
                order.id,
                outcome.state.value,
                outcome.reason,
                exc,
            )

    # 5. expire_stale —— 把昨天及之前的 PENDING 一次性清掉
    try:
        pending_store.expire_stale(before_date=target_str)
    except Exception as exc:  # noqa: BLE001
        logger.warning("expire_stale 失败（不阻塞）: %s", exc)

    # 6. take_snapshot —— 每个账户都跑一次（成交后状态）
    # 注意：仅用 pending 订单的 open_price 会漏掉「持仓但今日无单」的代码，
    # 导致 PaperBroker 退化到 avg_cost 兜底估值（C1：连续多日 portfolio_value 冻结）。
    # 这里先收齐所有账户的持仓 code，再对缺失的代码补拉收盘价（优先 close，回退 open）。
    today_prices: dict[str, float] = {
        code: float(d.open_price)
        for code, d in match_data.items()
        if not d.is_missing and d.open_price > 0
    }
    held_codes: set[str] = set()
    for spec in all_specs:
        try:
            broker = manager.get_broker(spec.id)
            held_codes.update(broker.get_positions({}).keys())
        except Exception as exc:  # noqa: BLE001
            logger.warning("账户 #%d 取持仓失败（继续）: %s", spec.id, exc)
    missing_for_snapshot = held_codes - today_prices.keys()
    if missing_for_snapshot:
        extra_data = _fetch_match_data(missing_for_snapshot, target)
        for code, d in extra_data.items():
            if d.is_missing:
                # 历史 close 兜底（target_date 当日缺失时退到前一日收盘）
                df = _read_daily_parquet(code)
                if df is None or df.empty or "close" not in df.columns:
                    continue
                try:
                    close_series = (
                        df.assign(date=pd.to_datetime(df["date"]).dt.date)
                        .sort_values("date")
                    )
                    on_or_before = close_series[close_series["date"] <= target]
                    if on_or_before.empty:
                        continue
                    today_prices[code] = float(on_or_before.iloc[-1]["close"])
                except Exception as exc:  # noqa: BLE001
                    logger.warning("兜底读取 %s close 失败: %s", code, exc)
            elif d.open_price > 0:
                today_prices[code] = float(d.open_price)
    snapshotted: list[int] = []
    for spec in all_specs:
        try:
            broker = manager.get_broker(spec.id)
            broker.take_snapshot(prices=today_prices, date=target_str)
            snapshotted.append(spec.id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "账户 #%d take_snapshot 失败: %s", spec.id, exc
            )

    elapsed = time.perf_counter() - started
    log_path = logs_dir / f"{target_str}.json"

    # 临时 result 用于推送
    result = MatchResult(
        target_date=target,
        pending_processed=pending_processed,
        filled=filled,
        partial=partial,
        cancelled_breakdown=cancelled_breakdown,
        accounts_snapshotted=snapshotted,
        push_success=False,
        elapsed_seconds=round(elapsed, 4),
        log_path=log_path,
        outcomes=outcomes,
    )

    # 7. 推送
    push_ok = False
    if push:
        try:
            push_ok = _push_summary(result)
        except Exception as exc:  # noqa: BLE001
            logger.warning("撮合推送阶段抛错（不阻塞）: %s", exc)
            push_ok = False
    else:
        logger.info("push=False（replay 模式），跳过飞书推送")

    # 8. 落库
    payload = {
        **result.to_serializable(),
        "push_success": push_ok,
        "generated_at": now_iso(),
    }
    _write_log(logs_dir=logs_dir, payload=payload)

    final = MatchResult(
        target_date=result.target_date,
        pending_processed=result.pending_processed,
        filled=result.filled,
        partial=result.partial,
        cancelled_breakdown=result.cancelled_breakdown,
        accounts_snapshotted=result.accounts_snapshotted,
        push_success=push_ok,
        elapsed_seconds=result.elapsed_seconds,
        log_path=log_path,
        outcomes=result.outcomes,
    )

    logger.info(
        "撮合完成 target=%s pending=%d filled=%d partial=%d "
        "cancelled=%d snapshots=%d push=%s 耗时=%.2fs",
        target_str,
        pending_processed,
        filled,
        partial,
        sum(cancelled_breakdown.values()),
        len(snapshotted),
        push_ok,
        elapsed,
    )
    return final


__all__ = [
    "MatchData",
    "ExecutionOutcome",
    "MatchResult",
    "DEFAULT_LOGS_DIR",
    "main",
]


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    main()
