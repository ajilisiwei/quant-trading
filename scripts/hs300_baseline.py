"""HS300 基准账户维护（Sprint 11 §4.6 降级方案）.

降级版：直接持有沪深 300 ETF（510300）单只，避免维护 300 成分股。

每日收盘后调用：
- 首次（账户尚无 510300 持仓）：用账户全部现金按当日 close 买入 510300，
  数量 = floor(cash / price / 100) * 100。
- 之后：调用 ``broker.take_snapshot`` 做 mark-to-market，无新订单。

接入策略：
- ``strategy_id == "benchmark_hs300"`` 的账户由本脚本独立维护，
  EOD 信号流水会跳过（见 ``scripts/eod_pipeline._SKIP_STRATEGY_IDS``）。
"""

from __future__ import annotations

import logging
import math
from datetime import date
from pathlib import Path
from typing import Any

from broker import accounts as accounts_mod
from data import index_fetcher
from utils.clock import today

logger = logging.getLogger(__name__)


# 沪深 300 ETF 代码 + 100 份最小交易单位
HS300_ETF_CODE = "510300"
HS300_ETF_NAME = "沪深300ETF"
ETF_LOT_SIZE = 100


def _fetch_etf_close(target_date: date | None = None) -> float | None:
    """510300 ETF 估值价 — 优先读 ``data/daily/510300.parquet``，
    缺失时 fallback 到 HS300 指数 ÷ INDEX_TO_ETF_RATIO（默认 1000）作为代理。

    510300 ETF 的 NAV 约为 HS300 指数的 1/1000（构成原理），因此 index/1000
    作为代理价能保持账户净值收益率与 HS300 收益率一致（误差仅来自分红再投与跟踪
    偏差）。实盘下应改为拉 510300 ETF 真实成交价；当前 paper trading 已够用。
    """
    import pandas as pd

    INDEX_TO_ETF_RATIO = 1000.0  # HS300 指数 ≈ 510300 NAV × 1000

    # 1. 优先 daily parquet
    daily_path = (
        Path(__file__).resolve().parent.parent
        / "data" / "daily" / "510300.parquet"
    )
    if daily_path.exists():
        try:
            df = pd.read_parquet(daily_path)
            df["date"] = pd.to_datetime(df["date"])
            if target_date is not None:
                sub = df[df["date"] <= pd.to_datetime(target_date)]
                if not sub.empty:
                    return float(sub["close"].iloc[-1])
            elif not df.empty:
                return float(df["close"].iloc[-1])
        except Exception as exc:  # noqa: BLE001
            logger.debug("510300.parquet 读取失败，回退指数代理: %s", exc)

    # 2. fallback: HS300 指数 ÷ 1000
    df = index_fetcher.fetch_index_daily(symbol=index_fetcher.HS300_SYMBOL)
    if df is None or df.empty:
        return None
    if target_date is not None:
        target_ts = pd.to_datetime(target_date)
        sub = df[df["date"] <= target_ts]
        if sub.empty:
            return None
        return float(sub["close"].iloc[-1]) / INDEX_TO_ETF_RATIO
    return float(df["close"].iloc[-1]) / INDEX_TO_ETF_RATIO


def _is_first_buy(broker: Any) -> bool:
    """账户是否尚未持有 HS300 ETF。"""
    try:
        positions = broker.get_positions({})
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取持仓失败（按未持有处理）: %s", exc)
        return True
    return HS300_ETF_CODE not in positions


def maintain_baseline_account(
    account_id: int,
    target_date: date | None = None,
    manager: accounts_mod.AccountManager | None = None,
) -> dict[str, Any]:
    """对 strategy_id='benchmark_hs300' 的账户做维护.

    :returns: ``{"action": "buy" | "snapshot" | "skip", ...}``
    """
    target = target_date or today()
    mgr = manager or accounts_mod.get_default_manager()

    try:
        spec = mgr.get(account_id)
    except accounts_mod.AccountNotFound:
        logger.warning("benchmark 账户 #%d 不存在，跳过", account_id)
        return {"action": "skip", "reason": "account_not_found", "account_id": account_id}

    if spec.strategy_id != "benchmark_hs300":
        logger.warning(
            "账户 #%d 策略=%s 非 benchmark_hs300，跳过",
            account_id,
            spec.strategy_id,
        )
        return {
            "action": "skip",
            "reason": "wrong_strategy",
            "account_id": account_id,
            "strategy_id": spec.strategy_id,
        }

    broker = mgr.get_broker(account_id)
    price = _fetch_etf_close(target)
    if price is None or price <= 0:
        logger.warning("拉取 HS300 收盘价失败，账户 #%d 维护跳过", account_id)
        return {"action": "skip", "reason": "price_unavailable", "account_id": account_id}

    if _is_first_buy(broker):
        cash = broker.get_cash()
        # 预留手续费缓冲：broker 撮合时按 gross+commission 扣款
        commission_rate = float(getattr(broker, "commission", 0.0) or 0.0)
        effective_price = price * (1.0 + commission_rate)
        qty = int(math.floor(cash / effective_price / ETF_LOT_SIZE)) * ETF_LOT_SIZE
        if qty < ETF_LOT_SIZE:
            logger.warning(
                "账户 #%d 现金 %.2f 不足以买入 1 手 510300（价 %.2f）",
                account_id,
                cash,
                price,
            )
            return {
                "action": "skip",
                "reason": "insufficient_cash",
                "account_id": account_id,
                "cash": cash,
                "price": price,
            }
        try:
            trade = broker.submit_order(
                code=HS300_ETF_CODE,
                name=HS300_ETF_NAME,
                side="BUY",
                price=price,
                qty=qty,
                note="benchmark_hs300 首次建仓",
                # ETF 不走 A 股 100 股粒度强校验也通过（恰好整数倍），
                # 但跳过涨跌停 / 停牌检查，避免无 prev_close 误拒
                enforce_ashare_rules=False,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("账户 #%d 首次买入 510300 失败: %s", account_id, exc)
            return {
                "action": "skip",
                "reason": f"buy_failed: {exc}",
                "account_id": account_id,
            }
        # 建仓后做一次 snapshot
        try:
            broker.take_snapshot({HS300_ETF_CODE: price})
        except Exception as exc:  # noqa: BLE001
            logger.warning("snapshot 失败（不阻塞）: %s", exc)
        logger.info(
            "benchmark #%d 首次建仓 %d 股 @ %.2f cash=%.2f → trade_id=%s",
            account_id,
            qty,
            price,
            cash,
            getattr(trade, "id", None),
        )
        return {
            "action": "buy",
            "account_id": account_id,
            "qty": qty,
            "price": price,
            "cash_before": cash,
            "trade_id": getattr(trade, "id", None),
        }

    # 已持仓：仅 mark-to-market
    try:
        broker.take_snapshot({HS300_ETF_CODE: price})
    except Exception as exc:  # noqa: BLE001
        logger.warning("账户 #%d snapshot 失败: %s", account_id, exc)
        return {
            "action": "skip",
            "reason": f"snapshot_failed: {exc}",
            "account_id": account_id,
        }
    return {
        "action": "snapshot",
        "account_id": account_id,
        "price": price,
    }


def main(target_date: date | None = None) -> dict[str, Any]:
    """对所有 strategy_id='benchmark_hs300' 的账户做日终维护."""
    target = target_date or today()
    mgr = accounts_mod.get_default_manager()
    specs = [
        s
        for s in mgr.list(include_archived=False)
        if s.strategy_id == "benchmark_hs300"
    ]
    if not specs:
        logger.info("未找到 benchmark_hs300 账户，跳过")
        return {"target_date": target.isoformat(), "results": [], "processed": 0}

    results: list[dict[str, Any]] = []
    for spec in specs:
        try:
            res = maintain_baseline_account(
                account_id=spec.id, target_date=target, manager=mgr
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("benchmark #%d 维护抛错: %s", spec.id, exc)
            res = {"action": "skip", "reason": f"exception: {exc}", "account_id": spec.id}
        results.append(res)
    logger.info(
        "HS300 baseline 维护完成 target=%s 账户=%d", target, len(results)
    )
    return {
        "target_date": target.isoformat(),
        "results": results,
        "processed": len(results),
    }


__all__ = [
    "HS300_ETF_CODE",
    "HS300_ETF_NAME",
    "ETF_LOT_SIZE",
    "maintain_baseline_account",
    "main",
]


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    main()
