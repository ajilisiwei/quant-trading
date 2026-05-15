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
from typing import Any, Callable

import backtrader as bt
import yaml

from backtest.feed import load_backtrader_data
from broker import (
    BrokerError,
    PaperBroker,
    open_paper_broker,
)
from risk import filter_signals, load_risk_rules
from signals.atr import compute_atr, compute_atr_stops
from signals.feishu import (
    ENV_FEISHU_WEBHOOK,
    get_webhook_url,
    send_daily_summary,
    send_feishu_signal,
)
from strategies.donchian import DonchianBreakout
from strategies.macd import Macd
from strategies.mean_reversion import MeanReversion
from strategies.rsi import RsiReversal
from strategies.sma_cross import SmaCross
from utils.clock import today as clock_today, today_str

# 单笔下单数量（A 股最小 100 股）；后续接入仓位管理时再算
DEFAULT_ORDER_QTY = 100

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

    id: str
    cls: type[bt.Strategy]
    name: str


REGISTERED_STRATEGIES: tuple[StrategySpec, ...] = (
    StrategySpec(id="sma_cross", cls=SmaCross, name="SmaCross 双均线"),
    StrategySpec(id="mean_reversion", cls=MeanReversion, name="MeanReversion 布林带"),
    StrategySpec(id="macd", cls=Macd, name="Macd 双线"),
    StrategySpec(id="donchian", cls=DonchianBreakout, name="Donchian 通道突破"),
    StrategySpec(id="rsi_reversal", cls=RsiReversal, name="RsiReversal 超买超卖"),
)


STRATEGY_BY_ID: dict[str, StrategySpec] = {s.id: s for s in REGISTERED_STRATEGIES}


def _resolve_dsl_spec(strategy_id: str) -> StrategySpec | None:
    """把 promote 后的 DSL strategy_id 解析为 StrategySpec.

    DSL 编译类已在 ``api.routers.backtest._STRATEGY_REGISTRY`` 注册（promote 时塞入），
    可以直接走 cerebro 路径。EOD scanner 用此 helper 把 DSL strategy_id 转成
    StrategySpec 后跟静态策略一样跑.
    """
    if not strategy_id.startswith("dsl_"):
        return None
    try:
        from api.routers.backtest import _STRATEGY_REGISTRY  # noqa: PLC0415

        cls = _STRATEGY_REGISTRY.get(strategy_id)
        if cls is None:
            return None
        return StrategySpec(id=strategy_id, cls=cls, name=strategy_id)
    except Exception:  # noqa: BLE001
        return None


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
    """从 SQLite watchlist 读取（首次启动自动从 ``config.yaml`` seed）.

    :param config_path: **历史兼容参数**。传入时会临时把 default store seed
        替换为该路径；仅供测试用，生产路径不传。
    """
    from data import watchlist_store as wl_store_mod

    if config_path is not None:
        # 测试用：用 config_path 当 seed source 重建 default store
        # （db_path 保持默认 — 由 autouse fixture 隔离到 tmp_path）
        wl_store_mod._DEFAULT = wl_store_mod.WatchlistStore(
            db_path=wl_store_mod._DEFAULT.db_path
            if wl_store_mod._DEFAULT is not None
            else wl_store_mod.DEFAULT_DB_PATH,
            seed_config=config_path,
        )
    store = wl_store_mod.get_default_store()
    return [
        {"code": it["code"], "name": it["name"]}
        for it in store.list_all()
    ]


# ---------------------------------------------------------------------- #
# 信号扫描
# ---------------------------------------------------------------------- #
def _date_range(lookback_days: int = LOOKBACK_DAYS) -> tuple[str, str]:
    """返回 (start, end) ``YYYYMMDD`` 字符串."""
    end = clock_today()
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
    payload: dict[str, Any] = {
        "type": sig["side"],
        "code": code,
        "name": name,
        "price": last_close,
        "date": last_date,
        "strategy": spec.name,
        "reason": _build_reason(spec, sig["side"]),
    }

    # BUY 信号自动附带 ATR 止损/止盈，方便实盘执行
    if sig["side"] == "BUY":
        try:
            df = feed.params.dataname  # AStockData 的底层 DataFrame
            atr = compute_atr(df)
            if atr is not None:
                stops = compute_atr_stops(last_close, atr)
                if stops is not None:
                    payload["atr"] = stops.atr
                    payload["stop_loss"] = stops.stop_loss
                    payload["take_profit"] = stops.take_profit
        except Exception as exc:  # noqa: BLE001 — ATR 计算失败不影响主流程
            logger.debug("计算 %s ATR 失败: %s", code, exc)

    return payload


def _build_reason(spec: StrategySpec, side: str) -> str:
    """根据策略与方向生成人类可读的信号说明."""
    if spec.cls is SmaCross:
        return "金叉信号: 快线上穿慢线" if side == "BUY" else "死叉信号: 快线下穿慢线"
    if spec.cls is MeanReversion:
        return "触及布林带下轨" if side == "BUY" else "回到布林带中/上轨"
    if spec.cls is Macd:
        return "MACD 金叉零轴下方" if side == "BUY" else "MACD 死叉"
    if spec.cls is DonchianBreakout:
        return "突破 N 日新高" if side == "BUY" else "跌破 M 日新低"
    return f"{spec.name} 触发 {side}"


def _scan_all(
    watchlist: list[dict[str, str]],
    strategies: tuple[StrategySpec, ...] = REGISTERED_STRATEGIES,
    lookback_days: int = LOOKBACK_DAYS,
    progress_cb: Callable[[int, int, dict[str, str]], None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    """扫描所有股票 × 所有策略.

    Sprint 17：扫描范围由 :func:`scripts._scan_targets.resolve_scan_targets`
    决定。订阅表为空时 fallback 到 ``watchlist × strategies``（老逻辑）；
    非空则严格按订阅扫描，DSL 订阅在 EOD 阶段会被忽略（仅 intraday 评估）.

    :param watchlist: 仅在 fallback 模式下使用（订阅模式直接读 watchlist_store）.
    :param strategies: 仅在 fallback 模式下使用（订阅模式按 ``strategy_id`` 查 :data:`STRATEGY_BY_ID`）.
    :param progress_cb: 可选回调 ``(current, total, item) -> None``.
    :returns: ``(hits, prices)``.
    """
    from scripts._scan_targets import resolve_scan_targets

    plan = resolve_scan_targets(
        kind="eod",
        fallback_strategy_ids=[s.id for s in strategies],
    )

    # fallback 模式下，确保 plan 用的是传入的 watchlist（测试可能传特殊 watchlist）
    if plan.mode == "fallback" and watchlist:
        from scripts._scan_targets import ScanPlan as _SP
        from scripts._scan_targets import ScanTarget as _ST

        sids = tuple(s.id for s in strategies)
        plan = _SP(
            targets=tuple(
                _ST(
                    code=str(it["code"]),
                    name=str(it.get("name") or ""),
                    strategy_ids=sids,
                )
                for it in watchlist
            ),
            mode="fallback",
            total_pairs=len(watchlist) * len(sids),
        )

    start, end = _date_range(lookback_days)
    hits: list[dict[str, Any]] = []
    prices: dict[str, float] = {}
    total = len(plan.targets)
    for i, target in enumerate(plan.targets, 1):
        code, name = target.code, target.name
        for sid in target.strategy_ids:
            spec = STRATEGY_BY_ID.get(sid)
            if spec is None:
                # 静态字典里没有 → 看是否是 promote 过的 DSL（cerebro 注册表）
                spec = _resolve_dsl_spec(sid)
            if spec is None:
                logger.debug(
                    "EOD 跳过未知策略 strategy_id=%s code=%s",
                    sid, code,
                )
                continue
            sig = _scan_one(code, name, spec, start, end)
            if sig is not None:
                hits.append(sig)
                prices[code] = float(sig["price"])
                logger.info(
                    "命中信号 %s | %s(%s) | %s @ %.2f",
                    sig["type"],
                    sig["name"],
                    sig["code"],
                    sig["strategy"],
                    sig["price"],
                )
            else:
                logger.debug("无信号 %s × %s(%s)", spec.name, name, code)
        if progress_cb is not None:
            try:
                progress_cb(i, total, {"code": code, "name": name})
            except Exception:  # noqa: BLE001
                logger.exception("progress_cb 抛错（已吞）")
    return hits, prices


def _collect_missing_prices(
    watchlist: list[dict[str, str]],
    known: dict[str, float],
    lookback_days: int = LOOKBACK_DAYS,
) -> dict[str, float]:
    """补齐扫描期间未记录到的股票收盘价（用于持仓估值）.

    扫描时若所有策略都没产生信号但策略未崩溃，``prices`` 里仍会缺失该股票。
    本函数对缺失的代码再走一次轻量数据加载（命中本地缓存时基本零成本）。
    """
    out = dict(known)
    start, end = _date_range(lookback_days)
    for item in watchlist:
        code = item["code"]
        if code in out:
            continue
        try:
            feed = load_backtrader_data(
                stock_code=code,
                start_date=start,
                end_date=end,
                name=code,
            )
            # PandasData.dataname 是 DataFrame，可以直接取最后一行 close
            df = feed.params.dataname
            if hasattr(df, "tail") and len(df) > 0:
                out[code] = float(df["close"].iloc[-1])
        except Exception as exc:  # noqa: BLE001
            logger.debug("补齐 %s 收盘价失败: %s", code, exc)
    return out


# ---------------------------------------------------------------------- #
# 推送
# ---------------------------------------------------------------------- #
def _account_stats(broker: PaperBroker, prices: dict[str, float]) -> dict[str, Any]:
    """从 broker 当前状态构造每日简报需要的 stats 字典."""
    portfolio_value = broker.get_portfolio_value(prices)
    daily_pnl_pct = broker.get_daily_pnl_pct(prices)
    daily_pnl = portfolio_value * daily_pnl_pct / 100.0
    positions = broker.get_positions(prices)
    positions_detail = [
        {
            "code": p.code,
            "name": p.name,
            "qty": (
                f"{p.qty} 股 @ 成本 {p.cost:.2f} → 现 {p.market_value / p.qty:.2f}"
                if p.qty
                else f"{p.qty} 股"
            ),
            "cost": p.cost,
        }
        for p in positions.values()
    ]
    return {
        "net_value": portfolio_value,
        "daily_pnl": daily_pnl,
        "daily_pnl_pct": daily_pnl_pct,
        "positions": len(positions),
        "positions_detail": positions_detail,
    }


def _push_signals(
    signals: list[dict[str, Any]],
    blocked: list[dict[str, Any]] | None = None,
    account_stats: dict[str, Any] | None = None,
) -> None:
    """逐条推送放行的信号，并在汇总卡片中标注被风控拦截的条目."""
    blocked = blocked or []

    if not signals and not blocked:
        logger.info("今日无信号触发")
        # 仍然推送一份账户简报（如有）
        if account_stats:
            send_daily_summary(
                date=today_str(),
                stats=account_stats,
                signals_today=[],
            )
        return

    for sig in signals:
        ok = send_feishu_signal(
            signal_type=sig["type"],
            stock_code=sig["code"],
            stock_name=sig["name"],
            price=sig["price"],
            reason=sig["reason"],
            strategy=sig["strategy"],
            stop_loss=sig.get("stop_loss"),
            take_profit=sig.get("take_profit"),
        )
        logger.info("推送 %s %s(%s) -> %s", sig["type"], sig["name"], sig["code"], ok)

    # 汇总卡片：放行 + 拦截
    all_signals = list(signals)
    for b in blocked:
        all_signals.append(
            {
                **b,
                "type": f"BLOCKED-{b.get('type', '')}",
                "reason": b.get("risk_reason", b.get("reason", "")),
            }
        )

    base_date = (
        (signals[0].get("date") if signals else None)
        or (blocked[0].get("date") if blocked else None)
        or today_str()
    )
    stats = account_stats or {
        "positions": 0,
        "positions_detail": [],
        "daily_pnl": None,
    }
    send_daily_summary(
        date=base_date,
        stats=stats,
        signals_today=all_signals,
    )


# ---------------------------------------------------------------------- #
# 模拟下单
# ---------------------------------------------------------------------- #
def _execute_passed_signals(
    broker: PaperBroker,
    signals: list[dict[str, Any]],
    qty: int = DEFAULT_ORDER_QTY,
) -> list[dict[str, Any]]:
    """把风控通过的信号在模拟账户上立即成交.

    返回成功成交的信号列表（成交失败的会从结果剔除并打日志）。
    """
    executed: list[dict[str, Any]] = []
    for sig in signals:
        try:
            trade = broker.submit_order(
                code=sig["code"],
                name=sig["name"],
                side=sig["type"],
                price=float(sig["price"]),
                qty=qty,
                note=sig.get("strategy", ""),
            )
        except BrokerError as exc:
            logger.warning(
                "模拟下单失败 %s %s(%s): %s",
                sig["type"],
                sig["name"],
                sig["code"],
                exc,
            )
            continue
        logger.info(
            "模拟成交 %s %s(%s) %d @ %.2f → cash_delta=%+.2f",
            trade.side,
            trade.name,
            trade.code,
            trade.qty,
            trade.price,
            trade.cash_delta,
        )
        executed.append(sig)
    return executed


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
    signals, prices = _scan_all(watchlist, lookback_days=lookback_days)
    logger.info("扫描结束，共命中 %d 条信号", len(signals))

    # 打开模拟账户并补齐持仓估值需要的收盘价
    broker = open_paper_broker()
    # T+1：开盘前释放昨日及更早买入的可用持仓
    broker.release_t1_locks()
    prices = _collect_missing_prices(watchlist, prices, lookback_days=lookback_days)
    logger.info(
        "模拟账户 | 现金=%.2f 净值=%.2f 持仓=%d 当日盈亏=%+.2f%%",
        broker.get_cash(),
        broker.get_portfolio_value(prices),
        len(broker.get_positions(prices)),
        broker.get_daily_pnl_pct(prices),
    )

    # 风控过滤：使用真实账户上下文，三条规则全部生效
    rules = load_risk_rules()
    context = broker.get_risk_context(prices)
    passed, blocked = filter_signals(signals, context=context, rules=rules)
    logger.info(
        "风控结果：放行 %d 条 / 拦截 %d 条",
        len(passed),
        len(blocked),
    )

    # 当日同组合去重：(code, type, strategy) 已发就压制，避免单日条件长期为真时
    # 重复推送（dsl_2 close<21 全段持续为真 → 189 天每天发同一信号的噪音）.
    # 与 intraday_signal_scan 同款修复（见 docs/sprints/sprint-16-deployment.md "噪音抑制"）.
    from signals.store import dedup_today_signals

    today_iso = clock_today().isoformat()
    new_passed = dedup_today_signals(passed, today_iso, kind="eod")
    new_blocked = dedup_today_signals(blocked, today_iso, kind="eod")
    suppressed = (len(passed) - len(new_passed)) + (len(blocked) - len(new_blocked))
    if suppressed > 0:
        logger.info(
            "EOD 当日去重压制 %d 条已发过的信号（仅留首发）", suppressed,
        )
    passed, blocked = new_passed, new_blocked

    # 模拟成交（资金/持仓不足会再被拦掉一层）
    executed = _execute_passed_signals(broker, passed)

    # 当日快照：把今天的净值写入 daily_snapshots，作为明日盈亏对比基线
    broker.take_snapshot(prices)

    # 推送：信号 + 风控拦截。
    # **不再传 account_stats**：旧 default broker（paper_account.db）的
    # 持仓与多账户体系（data/accounts/account_*.db）解耦，曾导致飞书
    # 推送恒瑞 / 中国平安等历史持仓，与真实多账户严重不一致。账户
    # 每日简报由 scripts/account_report.py 17:30 单独走多账户 manager
    # 推送（含每账户净值 / 持仓 / 当日盈亏）。
    _push_signals(executed, blocked=blocked, account_stats=None)


if __name__ == "__main__":
    main()
