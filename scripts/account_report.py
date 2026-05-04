"""定时任务：模拟账户每日简报（独立于 daily_signal_scan）.

用途：
    单纯查看模拟账户当前的现金/持仓/今日盈亏，不做任何买卖。
    适合在没有信号触发的日子也每天推一份简报。

典型 cron::

    50 15 * * 1-5 cd /path/to/quant-trading && \\
        QT_FEISHU_WEBHOOK="https://open.feishu.cn/..." \\
        .venv/bin/python -m scripts.account_report

实现思路：
    - watchlist + 持仓共同构成"需要拉收盘价"的股票集合；
    - 用 backtest.feed.load_backtrader_data 拿最近收盘价（命中本地缓存近零成本）；
    - 调 PaperBroker.get_risk_context 读快照；
    - 推送一份每日简报；
    - 末尾 take_snapshot 写入今日基线（idempotent，重复跑不会出错）。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

import yaml

from backtest.feed import load_backtrader_data
from broker import open_paper_broker
from signals.feishu import ENV_FEISHU_WEBHOOK, get_webhook_url, send_daily_summary
from utils.clock import today as clock_today, today_str

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"
LOOKBACK_DAYS = 10  # 拉最近 10 个自然日，找最后一根 bar


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _load_watchlist(config_path: Path | None = None) -> list[dict[str, str]]:
    path = config_path if config_path is not None else DEFAULT_CONFIG_PATH
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    portfolio = (raw or {}).get("portfolio") if isinstance(raw, dict) else None
    if not isinstance(portfolio, dict):
        return []
    return [
        {"code": str(item["code"]), "name": str(item.get("name", ""))}
        for item in (portfolio.get("watchlist") or [])
        if isinstance(item, dict) and item.get("code")
    ]


def _last_close_for(code: str) -> float | None:
    """加载最近 ``LOOKBACK_DAYS`` 天数据，返回最后一根 bar 的收盘价."""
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


def _build_stats(broker, prices: dict[str, float]) -> dict:
    portfolio_value = broker.get_portfolio_value(prices)
    daily_pnl_pct = broker.get_daily_pnl_pct(prices)
    daily_pnl = portfolio_value * daily_pnl_pct / 100.0
    positions = broker.get_positions(prices)
    positions_detail = []
    for p in positions.values():
        last_price = (
            prices.get(p.code, p.cost) if prices else p.cost
        )
        positions_detail.append(
            {
                "code": p.code,
                "name": p.name,
                "qty": (
                    f"{p.qty} 股 @ 成本 {p.cost:.2f} → 现 {last_price:.2f}"
                ),
                "cost": p.cost,
            }
        )
    return {
        "net_value": portfolio_value,
        "daily_pnl": daily_pnl,
        "daily_pnl_pct": daily_pnl_pct,
        "positions": len(positions),
        "positions_detail": positions_detail,
    }


def main() -> None:
    _setup_logging()

    if not get_webhook_url():
        logger.warning(
            "未配置飞书 Webhook，请先 export %s='https://open.feishu.cn/...'",
            ENV_FEISHU_WEBHOOK,
        )
        return

    broker = open_paper_broker()
    watchlist = _load_watchlist()

    # 同时收集 watchlist 里的代码 + 已持仓代码
    holdings = list(broker.get_positions({}).keys())
    target_codes = sorted({item["code"] for item in watchlist} | set(holdings))

    prices = _collect_prices(target_codes)

    stats = _build_stats(broker, prices)
    logger.info(
        "账户摘要 | 净值=%.2f 当日盈亏=%+.2f%% (%+.2f) 持仓=%d 只",
        stats["net_value"],
        stats["daily_pnl_pct"],
        stats["daily_pnl"],
        stats["positions"],
    )

    # 推送
    today = today_str()
    ok = send_daily_summary(date=today, stats=stats, signals_today=[])
    logger.info("飞书推送结果: %s", ok)

    # 写入今日快照（作为明日盈亏基线）
    broker.take_snapshot(prices)


if __name__ == "__main__":
    main()
