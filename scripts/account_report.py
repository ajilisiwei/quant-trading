"""定时任务：多账户每日简报（飞书推送）.

Sprint 18 重写：用 :class:`broker.accounts.AccountManager` 遍历所有非
archived 账户，**汇总**成一份多账户卡片推飞书。替代旧 ``daily_report.py``
（已删，那个把 config.yaml watchlist 伪装成持仓很误导）。

每个账户：
- 净值 = cash + 持仓市值
- 当日 PnL = portfolio_value × daily_pnl_pct%
- 累计 PnL = (net_value - initial_cash) / initial_cash

cron::

    30 17 * * 1-5 cd /app && python -m scripts.account_report

末尾会对每个账户 ``take_snapshot`` 写入今日基线（idempotent）。
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Iterable

from backtest.feed import load_backtrader_data
from broker.accounts import AccountSpec, get_default_manager
from broker.paper import PaperBroker
from signals.feishu import (
    ENV_FEISHU_WEBHOOK,
    get_webhook_url,
    send_multi_account_summary,
)
from utils.clock import today as clock_today, today_str

logger = logging.getLogger(__name__)

LOOKBACK_DAYS = 10  # 拉最近 10 自然日找最后一根 bar


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _last_close_for(code: str) -> float | None:
    """最近 ``LOOKBACK_DAYS`` 天数据中最后一根 bar 收盘价；命中本地缓存近零成本."""
    end = clock_today()
    start = end - timedelta(days=LOOKBACK_DAYS)
    try:
        feed = load_backtrader_data(
            stock_code=code,
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            name=code,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("加载 %s 数据失败: %s", code, exc)
        return None
    df = feed.params.dataname
    if hasattr(df, "tail") and len(df) > 0:
        return float(df["close"].iloc[-1])
    return None


def _collect_prices(codes: Iterable[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for code in codes:
        price = _last_close_for(code)
        if price is not None:
            out[code] = price
    return out


def _build_account_summary(
    spec: AccountSpec,
    broker: PaperBroker,
    prices: dict[str, float],
) -> dict[str, Any]:
    """单账户摘要 dict（与 send_multi_account_summary schema 对齐）."""
    portfolio_value = broker.get_portfolio_value(prices)
    daily_pnl_pct = broker.get_daily_pnl_pct(prices)
    daily_pnl = portfolio_value * daily_pnl_pct / 100.0
    cumulative_pnl_pct = (
        (portfolio_value - spec.initial_cash) / spec.initial_cash * 100.0
        if spec.initial_cash else 0.0
    )

    raw_positions = broker.get_positions(prices)
    positions: list[dict] = []
    for p in raw_positions.values():
        last_price = prices.get(p.code, p.cost)
        pnl_pct = ((last_price - p.cost) / p.cost * 100.0) if p.cost else 0.0
        positions.append(
            {
                "code": p.code,
                "name": p.name,
                "qty": p.qty,
                "cost": p.cost,
                "last_price": last_price,
                "pnl_pct": pnl_pct,
            }
        )

    cash_fn = getattr(broker, "get_cash", None)
    cash = float(cash_fn()) if callable(cash_fn) else 0.0

    return {
        "id": spec.id,
        "name": spec.name,
        "strategy_id": spec.strategy_id,
        "net_value": portfolio_value,
        "cash": cash,
        "daily_pnl": daily_pnl,
        "daily_pnl_pct": daily_pnl_pct,
        "cumulative_pnl_pct": cumulative_pnl_pct,
        "positions": positions,
    }


def main() -> None:
    _setup_logging()

    if not get_webhook_url():
        logger.warning(
            "未配置飞书 Webhook，请先 export %s='https://open.feishu.cn/...'",
            ENV_FEISHU_WEBHOOK,
        )
        return

    manager = get_default_manager()
    specs = manager.list(include_archived=False)
    if not specs:
        logger.warning("无活跃账户，跳过推送")
        return

    # 收集所有账户的持仓 code 并拉最新价（一次性，避免重复请求）
    all_codes: set[str] = set()
    brokers: list = []
    for spec in specs:
        broker = manager.get_broker(spec.id)
        brokers.append((spec, broker))
        all_codes.update(broker.get_positions({}).keys())

    prices = _collect_prices(all_codes) if all_codes else {}
    if all_codes and not prices:
        logger.warning(
            "未能为任何持仓拉到收盘价（共 %d 只）；snapshot 将退化为 avg_cost 估值",
            len(all_codes),
        )
    elif all_codes:
        missing = sorted(set(all_codes) - prices.keys())
        if missing:
            logger.warning(
                "%d / %d 只持仓缺收盘价（avg_cost 兜底）: %s",
                len(missing), len(all_codes), ",".join(missing),
            )

    accounts: list[dict] = []
    for spec, broker in brokers:
        try:
            accounts.append(_build_account_summary(spec, broker, prices))
        except Exception as exc:  # noqa: BLE001
            logger.warning("账户 #%d 摘要失败（跳过）: %s", spec.id, exc)

    total_net = sum(a["net_value"] for a in accounts)
    total_pnl = sum(a["daily_pnl"] for a in accounts)
    logger.info(
        "多账户简报 | 账户=%d 合计净值=%.2f 当日合计盈亏=%+.2f",
        len(accounts), total_net, total_pnl,
    )

    today = today_str()
    ok = send_multi_account_summary(date=today, accounts=accounts)
    logger.info("飞书推送结果: %s", ok)

    # 写每个账户今日快照（明日盈亏基线）—— 每个账户都必须跑一次，
    # 即使 prices 为空也要落库（避免 H6：snapshot 严重断档）。
    # 空仓账户会写入 portfolio_value == cash；有持仓但缺价的，paper.py 内部
    # 会按 avg_cost 兜底并 WARN，本函数仅保证“一定写一行”。
    snap_failures = 0
    for spec, broker in brokers:
        try:
            broker.take_snapshot(prices)
        except Exception as exc:  # noqa: BLE001
            snap_failures += 1
            logger.warning("账户 #%d take_snapshot 失败（跳过）: %s", spec.id, exc)
    if snap_failures:
        logger.warning(
            "snapshot 失败 %d / %d 账户；请检查 daily_snapshots 表",
            snap_failures, len(brokers),
        )


if __name__ == "__main__":
    main()
