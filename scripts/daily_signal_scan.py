"""定时任务：每日信号扫描.

对 ``config/config.yaml`` 中 ``portfolio.watchlist`` 里的每只股票，
分别用所有已注册的策略扫描"今日是否触发信号"，命中后通过飞书 Bot 推送。

设计要点：

- 与回测共用同一份策略代码（``strategies.*``），保证回测与实盘信号一致；
- 每只股票各起一个独立 ``cerebro``，避免互相影响；
- 用自定义 ``Analyzer`` 捕获策略最后一根 K 线提交的订单（开仓 / 平仓），
  对应到 ``BUY`` / ``SELL`` 信号；
- 历史窗口可配置 ``LOOKBACK_DAYS``（默认 120 天），保证 SMA/布林带等指标已稳定；
- 未配置飞书 Webhook 时仅打印日志，不抛异常。

典型 cron::

    35 15 * * 1-5 cd /path/to/quant-trading && \\
        QT_FEISHU_WEBHOOK="https://open.feishu.cn/..." \\
        .venv/bin/python -m scripts.daily_signal_scan
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import backtrader as bt
import yaml

from backtest.feed import load_backtrader_data
from risk import RiskContext, filter_signals, load_risk_rules
from signals.feishu import (
    ENV_FEISHU_WEBHOOK,
    get_webhook_url,
    send_daily_summary,
    send_feishu_signal,
)
from strategies.mean_reversion import MeanReversion
from strategies.sma_cross import SmaCross

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"

# 历史窗口：覆盖最长的指标周期（布林带 20 / SMA 20 已足够），
# 多留出节假日缓冲并保证最后一根 bar 是最近交易日。
LOOKBACK_DAYS = 120


# ---------------------------------------------------------------------- #
# 已注册的策略（与回测共用同一份代码）
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class StrategySpec:
    """信号扫描使用的策略元信息."""

    cls: type[bt.Strategy]
    name: str


REGISTERED_STRATEGIES: tuple[StrategySpec, ...] = (
    StrategySpec(cls=SmaCross, name="SmaCross 双均线"),
    StrategySpec(cls=MeanReversion, name="MeanReversion 布林带"),
)


# ---------------------------------------------------------------------- #
# 信号采集 Analyzer
# ---------------------------------------------------------------------- #
class _LastBarSignalCollector(bt.Analyzer):
    """记录策略每根 K 线提交的订单（即潜在的"今日信号"）.

    实现说明：
        最后一根 bar 上提交的订单，broker 因为没有"下一根 bar"来撮合，
        既不会触发 ``notify_order``，也不会出现在 ``broker.get_orders_open()``。
        所以这里直接观察 ``broker.orders`` 总列表（一个 list，包含所有历史订单）：
        每根 bar 主循环结束时比对长度，新增的就是这根 bar 刚提交的订单。
    """

    def __init__(self) -> None:
        self.signals: list[dict[str, Any]] = []
        self._known_orders: int = 0
        self._last_dt: str | None = None
        self._last_close: float | None = None

    def next(self) -> None:
        self._last_dt = self.data.datetime.date(0).isoformat()
        self._last_close = float(self.data.close[0])

        all_orders = list(getattr(self.strategy.broker, "orders", []))
        if len(all_orders) <= self._known_orders:
            return

        # 新出现的订单就是本根 bar 提交的
        for order in all_orders[self._known_orders:]:
            self.signals.append(
                {
                    "side": "BUY" if order.isbuy() else "SELL",
                    "submit_date": self._last_dt,
                    "close_at_submit": self._last_close,
                }
            )
        self._known_orders = len(all_orders)

    def get_analysis(self) -> dict[str, Any]:
        return {
            "signals": list(self.signals),
            "last_date": self._last_dt,
            "last_close": self._last_close,
        }


# ---------------------------------------------------------------------- #
# 配置加载
# ---------------------------------------------------------------------- #
def _load_watchlist(config_path: Path | None = None) -> list[dict[str, str]]:
    """从 ``config.yaml`` 读取 ``portfolio.watchlist``."""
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


# ---------------------------------------------------------------------- #
# 信号扫描
# ---------------------------------------------------------------------- #
def _date_range(lookback_days: int = LOOKBACK_DAYS) -> tuple[str, str]:
    """返回 (start, end) ``YYYYMMDD`` 字符串."""
    end = datetime.now().date()
    start = end - timedelta(days=lookback_days)
    return start.strftime("%Y%m%d"), end.strftime("%Y%m%d")


def _scan_one(
    code: str,
    name: str,
    spec: StrategySpec,
    start_date: str,
    end_date: str,
) -> dict[str, Any] | None:
    """对单只股票跑一遍策略，返回最后一根 bar 触发的信号信息.

    :returns: 信号 dict（含 side/code/name/price 等）；当日无信号则返回 ``None``。
    """
    try:
        feed = load_backtrader_data(
            stock_code=code,
            start_date=start_date,
            end_date=end_date,
            name=code,
        )
    except Exception as exc:  # noqa: BLE001 — 单只数据缺失不阻塞整体扫描
        logger.warning("加载 %s(%s) 数据失败，跳过: %s", name, code, exc)
        return None

    cerebro = bt.Cerebro()
    cerebro.adddata(feed, name=code)
    cerebro.addstrategy(spec.cls, log_enabled=False)
    cerebro.broker.setcash(100_000.0)
    cerebro.addanalyzer(_LastBarSignalCollector, _name="collector")

    try:
        results = cerebro.run()
    except Exception as exc:  # noqa: BLE001
        logger.warning("策略 %s 运行 %s 失败: %s", spec.name, code, exc)
        return None

    analysis = results[0].analyzers.collector.get_analysis()
    last_date: str | None = analysis.get("last_date")
    last_close: float | None = analysis.get("last_close")
    signals: list[dict[str, Any]] = analysis.get("signals", [])

    if not signals or last_date is None or last_close is None:
        return None

    # 仅保留"最后一根 bar 上提交"的信号 = 今日信号
    todays = [s for s in signals if s.get("submit_date") == last_date]
    if not todays:
        return None

    sig = todays[-1]  # 同一根 bar 通常只会触发一种动作，取最后一条
    return {
        "type": sig["side"],
        "code": code,
        "name": name,
        "price": last_close,
        "date": last_date,
        "strategy": spec.name,
        "reason": _build_reason(spec, sig["side"]),
    }


def _build_reason(spec: StrategySpec, side: str) -> str:
    """根据策略与方向生成人类可读的信号说明."""
    if spec.cls is SmaCross:
        return "金叉信号: 快线上穿慢线" if side == "BUY" else "死叉信号: 快线下穿慢线"
    if spec.cls is MeanReversion:
        return "触及布林带下轨" if side == "BUY" else "回到布林带中/上轨"
    return f"{spec.name} 触发 {side}"


def _scan_all(
    watchlist: list[dict[str, str]],
    strategies: tuple[StrategySpec, ...] = REGISTERED_STRATEGIES,
    lookback_days: int = LOOKBACK_DAYS,
) -> list[dict[str, Any]]:
    """扫描所有股票 × 所有策略，返回所有命中的信号列表."""
    start, end = _date_range(lookback_days)
    hits: list[dict[str, Any]] = []
    for item in watchlist:
        code, name = item["code"], item["name"]
        for spec in strategies:
            sig = _scan_one(code, name, spec, start, end)
            if sig is not None:
                hits.append(sig)
                logger.info(
                    "命中信号 %s | %s(%s) | %s @ %.2f",
                    sig["type"],
                    sig["name"],
                    sig["code"],
                    sig["strategy"],
                    sig["price"],
                )
            else:
                logger.debug(
                    "无信号 %s × %s(%s)", spec.name, name, code
                )
    return hits


# ---------------------------------------------------------------------- #
# 推送
# ---------------------------------------------------------------------- #
def _push_signals(
    signals: list[dict[str, Any]],
    blocked: list[dict[str, Any]] | None = None,
) -> None:
    """逐条推送放行的信号，并在汇总卡片中标注被风控拦截的条目."""
    blocked = blocked or []

    if not signals and not blocked:
        logger.info("今日无信号触发")
        return

    for sig in signals:
        # 在原始 reason 后追加策略名称，方便接收方识别
        ok = send_feishu_signal(
            signal_type=sig["type"],
            stock_code=sig["code"],
            stock_name=sig["name"],
            price=sig["price"],
            reason=sig["reason"],
            strategy=sig["strategy"],
        )
        logger.info("推送 %s %s(%s) -> %s", sig["type"], sig["name"], sig["code"], ok)

    # 汇总卡片：放行 + 拦截
    all_signals = list(signals)
    for b in blocked:
        all_signals.append(
            {
                **b,
                # 在 type 上加前缀让收件人一眼看到被拦截
                "type": f"BLOCKED-{b.get('type', '')}",
                # reason 字段用风控原因覆盖
                "reason": b.get("risk_reason", b.get("reason", "")),
            }
        )

    base_date = (
        (signals[0].get("date") if signals else None)
        or (blocked[0].get("date") if blocked else None)
        or datetime.now().strftime("%Y-%m-%d")
    )
    send_daily_summary(
        date=base_date,
        stats={
            "positions": 0,
            "positions_detail": [],
            "daily_pnl": None,
        },
        signals_today=all_signals,
    )


# ---------------------------------------------------------------------- #
# 主入口
# ---------------------------------------------------------------------- #
def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("backtrader").setLevel(logging.WARNING)


def main(lookback_days: int = LOOKBACK_DAYS) -> None:
    _setup_logging()

    if not get_webhook_url():
        logger.warning(
            "未配置飞书 Webhook，请先 export %s='https://open.feishu.cn/...'",
            ENV_FEISHU_WEBHOOK,
        )
        return

    watchlist = _load_watchlist()
    if not watchlist:
        logger.warning(
            "watchlist 为空，跳过扫描（请在 config.yaml portfolio.watchlist 中配置）"
        )
        return

    logger.info(
        "开始信号扫描 | 股票=%d 策略=%d 历史窗口=%d 天",
        len(watchlist),
        len(REGISTERED_STRATEGIES),
        lookback_days,
    )
    signals = _scan_all(watchlist, lookback_days=lookback_days)
    logger.info("扫描结束，共命中 %d 条信号", len(signals))

    # 风控过滤：黑名单 / 单股仓位 / 日亏损熔断
    rules = load_risk_rules()
    # 信号扫描场景没有真实账户，使用零持仓零亏损上下文 → 仅黑名单生效；
    # 接入实盘后这里替换为真实 RiskContext。
    context = RiskContext()
    passed, blocked = filter_signals(signals, context=context, rules=rules)
    logger.info(
        "风控结果：放行 %d 条 / 拦截 %d 条",
        len(passed),
        len(blocked),
    )

    _push_signals(passed, blocked=blocked)


if __name__ == "__main__":
    main()
