"""定时任务：每日收盘后运行.

典型 cron 配置（A 股 15:00 收盘，留出数据更新缓冲）::

    30 15 * * 1-5 cd /path/to/quant-trading && \
        QT_FEISHU_WEBHOOK="https://open.feishu.cn/..." \
        .venv/bin/python -m scripts.daily_report

功能：

1. 从 ``config/config.yaml`` 读取 watchlist 持仓股票；
2. 用 AKShare 拉取最近交易日的日线（默认拉 10 个自然日，足够覆盖周末）；
3. 计算每只股票当日的涨跌幅；
4. 通过飞书 Bot 推送每日简报。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from data.fetcher import fetch_daily
from signals.feishu import ENV_FEISHU_WEBHOOK, get_webhook_url, send_daily_summary
from utils.clock import today as clock_today

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"

# 日线回看窗口：覆盖节假日 + 周末，确保至少能拿到两个交易日
LOOKBACK_DAYS = 10


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _load_watchlist(config_path: Path | None = None) -> list[dict[str, str]]:
    """从 ``config.yaml`` 读取 ``portfolio.watchlist``."""
    # 默认值在调用时解析，便于测试通过 monkeypatch 覆盖 ``DEFAULT_CONFIG_PATH``
    if config_path is None:
        config_path = DEFAULT_CONFIG_PATH
    if not config_path.exists():
        logger.warning("配置文件不存在: %s", config_path)
        return []
    with config_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    portfolio = raw.get("portfolio") if isinstance(raw, dict) else None
    if not isinstance(portfolio, dict):
        return []
    watchlist = portfolio.get("watchlist") or []
    return [
        {"code": str(item["code"]), "name": str(item.get("name", ""))}
        for item in watchlist
        if isinstance(item, dict) and item.get("code")
    ]


def _summarize_stock(code: str, name: str) -> dict[str, Any] | None:
    """拉取最近两个交易日的日线，计算当日涨跌."""
    today = clock_today()
    start = (today - timedelta(days=LOOKBACK_DAYS)).strftime("%Y%m%d")
    end = today.strftime("%Y%m%d")

    try:
        df = fetch_daily(stock_code=code, start_date=start, end_date=end)
    except Exception as exc:  # noqa: BLE001 — 单只股票失败不能阻塞整体推送
        logger.warning("获取 %s(%s) 日线失败: %s", name, code, exc)
        return None

    if df is None or df.empty:
        logger.warning("%s(%s) 区间 %s~%s 无数据", name, code, start, end)
        return None

    df = df.sort_values("date").reset_index(drop=True)
    last_row = df.iloc[-1]
    last_close = float(last_row["close"])
    last_date = pd.to_datetime(last_row["date"]).strftime("%Y-%m-%d")

    if len(df) >= 2:
        prev_close = float(df.iloc[-2]["close"])
        pct = (last_close - prev_close) / prev_close * 100.0 if prev_close else 0.0
    else:
        prev_close = last_close
        pct = 0.0

    return {
        "code": code,
        "name": name,
        "date": last_date,
        "close": last_close,
        "prev_close": prev_close,
        "change_pct": pct,
    }


def _build_stats(snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    """将每只股票的当日数据汇总为简报需要的 stats 字典."""
    avg_pct = (
        sum(s["change_pct"] for s in snapshots) / len(snapshots)
        if snapshots
        else 0.0
    )
    positions_detail = [
        {
            "code": s["code"],
            "name": s["name"],
            "qty": f"{s['close']:.2f} ({s['change_pct']:+.2f}%)",
        }
        for s in snapshots
    ]
    return {
        "daily_pnl": avg_pct,
        "daily_pnl_pct": avg_pct,
        "positions": len(snapshots),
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

    watchlist = _load_watchlist()
    if not watchlist:
        logger.warning("watchlist 为空，跳过推送（请在 config.yaml portfolio.watchlist 中配置）")
        return

    logger.info("开始处理 %d 只股票", len(watchlist))
    snapshots: list[dict[str, Any]] = []
    for item in watchlist:
        snap = _summarize_stock(item["code"], item["name"])
        if snap is not None:
            snapshots.append(snap)
            logger.info(
                "%s(%s) %s close=%.2f (%+.2f%%)",
                snap["name"],
                snap["code"],
                snap["date"],
                snap["close"],
                snap["change_pct"],
            )

    if not snapshots:
        logger.warning("所有股票均无可用数据，跳过推送")
        return

    report_date = snapshots[0]["date"]
    stats = _build_stats(snapshots)
    ok = send_daily_summary(date=report_date, stats=stats, signals_today=[])
    logger.info("飞书简报推送结果: %s", ok)


if __name__ == "__main__":
    main()
