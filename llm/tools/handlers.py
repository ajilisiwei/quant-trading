"""10 个工具的 handler —— 全部封装现有 API / 模块.

设计纪律：

1. 入口必须 try/except；不抛异常，失败返回 ``{"error": str, "source": str}``
2. 出参一定带 ``source`` 字段，方便前端做 [N] 引用链接
3. 价格 / 数字精度参考 :mod:`api.routers.research` 的 ``_serialize_score``
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------- #
# 共享 helper
# ---------------------------------------------------------------------- #
def _err(source: str, msg: str) -> dict[str, Any]:
    return {"error": msg, "source": source}


# ---------------------------------------------------------------------- #
# 1. get_quote —— 拉某股最新行情（盘中优先用今日 intraday 5min 末值，
#    收盘后回落到 daily K；解决「今天 14:00 查到的还是昨天/上个交易日收盘价」问题）
# ---------------------------------------------------------------------- #
def _today_intraday_ohlcv(code: str, period: str = "5min") -> dict[str, Any] | None:
    """读取 ``data/intraday/{period}/{code}.parquet`` 的"今天"全部 bars，
    聚合成单条 OHLCV；无今日数据返回 None.

    用 utils.clock.today() 而不是 datetime.now()，方便测试时切虚拟时钟。
    """
    try:
        from utils.clock import today as clock_today
        from config import settings as settings_mod

        base = settings_mod.get_settings().data_dir
        path = base / "intraday" / period / f"{code}.parquet"
        if not path.exists():
            return None
        df = pd.read_parquet(path, columns=["date", "open", "high", "low", "close", "volume"])
        if df.empty:
            return None
        # date 列里既可能是 datetime 也可能是 string
        df["_d"] = pd.to_datetime(df["date"], errors="coerce")
        today = pd.Timestamp(clock_today())
        today_df = df[df["_d"].dt.date == today.date()]
        if today_df.empty:
            return None
        last = today_df.iloc[-1]
        return {
            "date": str(last["_d"]).split(".")[0],  # ISO with HH:MM:SS
            "open": float(today_df.iloc[0]["open"]),
            "high": float(today_df["high"].max()),
            "low": float(today_df["low"].min()),
            "close": float(last["close"]),
            "volume": int(today_df["volume"].sum()),
            "bars_count": int(len(today_df)),
        }
    except Exception as exc:  # noqa: BLE001
        logger.debug("_today_intraday_ohlcv(%s) 跳过: %s", code, exc)
        return None


def get_quote(args: dict[str, Any]) -> dict[str, Any]:
    """单股最新行情：盘中优先 intraday 5min 末值，盘后回落 daily 最后一根.

    返回字段同前；新增 ``intraday`` 子对象（仅当用了 intraday 时存在）+
    ``stale_daily`` 标记（True = daily 缓存还没今天的 EOD bar，``date`` 已是今天的 intraday）.
    """
    import pandas as _pd
    code = str(args.get("code", "")).strip()
    if not code or not code.isdigit() or len(code) != 6:
        return _err("get_quote", f"非法 code: {code!r}（需 6 位数字）")
    try:
        from data.storage import get_stock_path, load_dataframe, stock_data_exists
        from utils.clock import today as clock_today

        if not stock_data_exists(code):
            return _err("get_quote", f"未缓存代码 {code} —— 先在行情页拉取")
        df = load_dataframe(get_stock_path(code))
        if df.empty:
            return _err("get_quote", "数据为空")
        last = df.iloc[-1]

        # 默认用 daily 最后一行
        out_date = str(last["date"])[:10]
        out_open = float(last["open"])
        out_high = float(last["high"])
        out_low = float(last["low"])
        out_close = float(last["close"])
        out_volume = int(last.get("volume", 0))
        prev_close = float(df.iloc[-2]["close"]) if len(df) >= 2 else out_close
        source = f"data/daily/{code}.parquet (last row)"
        intraday_block: dict[str, Any] | None = None
        stale_daily = False

        # 如果 daily 最后一根早于今天（EOD 未出 / 节假日），尝试拼今日 intraday
        last_daily_date = _pd.to_datetime(out_date).date()
        today_date = clock_today()
        if last_daily_date < today_date:
            intra = _today_intraday_ohlcv(code)
            if intra is not None:
                # daily 还没今天 → 用 intraday 当"今天"
                # change 仍然 vs daily 最后一根（即上一交易日收盘）
                stale_daily = True
                prev_close = out_close
                out_date = intra["date"][:10]
                out_open = intra["open"]
                out_high = intra["high"]
                out_low = intra["low"]
                out_close = intra["close"]
                out_volume = intra["volume"]
                intraday_block = {
                    "as_of": intra["date"],          # 含 HH:MM:SS
                    "bars_count": intra["bars_count"],
                    "vs_prev_close_pct": round(
                        (intra["close"] - prev_close) / prev_close * 100
                        if prev_close else 0.0,
                        3,
                    ),
                }
                source = (
                    f"data/intraday/5min/{code}.parquet (今日聚合) "
                    f"+ data/daily/{code}.parquet (prev_close)"
                )

        change = out_close - prev_close
        change_pct = (change / prev_close * 100) if prev_close else 0.0
        result: dict[str, Any] = {
            "code": code,
            "date": out_date,
            "open": round(out_open, 4),
            "high": round(out_high, 4),
            "low": round(out_low, 4),
            "close": round(out_close, 4),
            "volume": int(out_volume),
            "change": round(change, 4),
            "change_pct": round(change_pct, 3),
            "source": source,
            "stale_daily": stale_daily,
        }
        if intraday_block is not None:
            result["intraday"] = intraday_block
        return result
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_quote 失败")
        return _err("get_quote", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 2. get_kline —— 最近 N 天日 K
# ---------------------------------------------------------------------- #
def get_kline(args: dict[str, Any]) -> dict[str, Any]:
    code = str(args.get("code", "")).strip()
    days = int(args.get("days", 60))
    days = max(5, min(days, 720))
    if not code or not code.isdigit() or len(code) != 6:
        return _err("get_kline", f"非法 code: {code!r}")
    import pandas as _pd
    try:
        from data.storage import get_stock_path, load_dataframe, stock_data_exists
        from utils.clock import today as clock_today

        if not stock_data_exists(code):
            return _err("get_kline", f"未缓存代码 {code}")
        df = load_dataframe(get_stock_path(code)).tail(days)
        if df.empty:
            return _err("get_kline", "数据为空")
        items = [
            {
                "date": str(row["date"])[:10],
                "open": round(float(row["open"]), 4),
                "high": round(float(row["high"]), 4),
                "low": round(float(row["low"]), 4),
                "close": round(float(row["close"]), 4),
                "volume": int(row.get("volume", 0)),
            }
            for _, row in df.iterrows()
        ]

        # 盘中拼接今天的 intraday 聚合（与 get_quote 同源），避免 K 线最后一根停在
        # 上一个交易日，AI 算「近 60 日走势 当前 X 元」时拿到旧价
        synthesized = False
        last_date_in_kline = items[-1]["date"] if items else ""
        today_iso = clock_today().isoformat()
        if last_date_in_kline < today_iso:
            intra = _today_intraday_ohlcv(code)
            if intra is not None:
                items.append(
                    {
                        "date": today_iso,
                        "open": round(intra["open"], 4),
                        "high": round(intra["high"], 4),
                        "low": round(intra["low"], 4),
                        "close": round(intra["close"], 4),
                        "volume": intra["volume"],
                        "synthesized_from_intraday": True,
                    }
                )
                synthesized = True
        return {
            "code": code,
            "days": len(items),
            "items": items,
            "source": (
                f"data/daily/{code}.parquet (last {days} rows)"
                + (" + 今日 intraday 聚合" if synthesized else "")
            ),
            "intraday_appended": synthesized,
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_kline 失败")
        return _err("get_kline", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 3. score_stock —— 调用研究分
# ---------------------------------------------------------------------- #
def score_stock(args: dict[str, Any]) -> dict[str, Any]:
    code = str(args.get("code", "")).strip()
    name = str(args.get("name", "")).strip()
    if not code or not code.isdigit() or len(code) != 6:
        return _err("score_stock", f"非法 code: {code!r}")
    try:
        from research.scanner import scan_codes

        rows = scan_codes([(code, name)], lookback_days=120)
        if not rows or not rows[0].ok:
            err = rows[0].error if rows else "评分失败"
            return _err("score_stock", err)
        score = rows[0].score
        if score is None:
            return _err("score_stock", "评分为空")
        return {
            "code": score.code,
            "name": score.name,
            "last_date": score.last_date,
            "last_close": score.last_close,
            "score": score.score,
            "signal": score.signal,
            "sub_scores": dict(score.sub_scores),
            "reasons": list(score.reasons),
            "risks": list(score.risks),
            "source": f"research/scorer ({code})",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("score_stock 失败")
        return _err("score_stock", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 4. list_signals_today —— 当日扫描结果
# ---------------------------------------------------------------------- #
def list_signals_today(args: dict[str, Any]) -> dict[str, Any]:
    sig_type = str(args.get("type", "")).strip().upper()
    try:
        from signals.store import get_default_store

        store = get_default_store()
        runs = store.list_runs(limit=1)
        if not runs:
            return {"passed": [], "blocked": [], "total_passed": 0, "total_blocked": 0, "source": "signals/today"}
        last_run_at = str(runs[0].get("run_at") or "")[:10]
        # 精确日期前缀匹配（since 是闭区间）
        rows = store.list_signals(limit=200, since=last_run_at)
        passed = [_signal_row(r) for r in rows if not r.get("blocked")]
        blocked = [_signal_row(r) for r in rows if r.get("blocked")]
        if sig_type in ("BUY", "SELL"):
            passed = [r for r in passed if r.get("type") == sig_type]
        return {
            "passed": passed,
            "blocked": blocked,
            "total_passed": len(passed),
            "total_blocked": len(blocked),
            "source": "signals/today",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("list_signals_today 失败")
        return _err("list_signals_today", f"内部异常: {exc!s}")


def _signal_row(r: dict[str, Any]) -> dict[str, Any]:
    """signals.store 行（dict）→ 精简字段."""

    return {
        "id": r.get("id"),
        "code": r.get("code"),
        "name": r.get("name"),
        "type": r.get("type"),
        "strategy": r.get("strategy"),
        "price": r.get("price"),
        "run_at": r.get("run_at"),
        "reason": r.get("reason"),
        "blocked": bool(r.get("blocked")),
    }


# ---------------------------------------------------------------------- #
# 5. list_signals_history —— 历史信号
# ---------------------------------------------------------------------- #
def list_signals_history(args: dict[str, Any]) -> dict[str, Any]:
    code = args.get("code")
    since = args.get("since")
    limit = max(1, min(int(args.get("limit", 50)), 500))
    try:
        from signals.store import get_default_store

        store = get_default_store()
        rows = store.list_signals(
            limit=limit,
            code=str(code) if code else None,
            since=str(since) if since else None,
        )
        return {
            "items": [_signal_row(r) for r in rows],
            "total": len(rows),
            "source": "signals/history",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("list_signals_history 失败")
        return _err("list_signals_history", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 6. list_playbooks —— 策略剧本目录
# ---------------------------------------------------------------------- #
def list_playbooks(args: dict[str, Any]) -> dict[str, Any]:
    pid = args.get("id")
    try:
        from research.playbooks import list_playbooks as _list

        items = [p.to_dict() for p in _list()]
        if pid:
            items = [p for p in items if p.get("id") == str(pid)]
        return {"items": items, "total": len(items), "source": "research/playbooks"}
    except Exception as exc:  # noqa: BLE001
        logger.exception("list_playbooks 失败")
        return _err("list_playbooks", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 7. get_account —— 账户持仓 + 净值
# ---------------------------------------------------------------------- #
def get_account(args: dict[str, Any]) -> dict[str, Any]:
    aid = args.get("account_id")
    try:
        from broker.accounts import get_default_manager

        mgr = get_default_manager()
        if aid is None:
            specs = mgr.list(include_archived=False)
            if not specs:
                return _err("get_account", "尚无活跃账户")
            aid = specs[0].id
        spec = mgr.get(int(aid))
        broker = mgr.get_broker(spec.id)
        cash = broker.get_cash()
        positions = broker.get_positions({})
        portfolio_value = broker.get_portfolio_value({})
        initial_cash = broker.get_initial_cash()
        total_pnl_pct = (
            (portfolio_value - initial_cash) / initial_cash * 100.0
            if initial_cash
            else 0.0
        )
        return {
            "id": spec.id,
            "name": spec.name,
            "strategy_id": spec.strategy_id,
            "currency": broker.currency,
            "cash": round(cash, 2),
            "portfolio_value": round(portfolio_value, 2),
            "initial_cash": initial_cash,
            "total_pnl_pct": round(total_pnl_pct, 3),
            "positions": [
                {
                    "code": p.code,
                    "name": p.name,
                    "qty": p.qty,
                    "cost": round(p.cost, 4),
                    "market_value": round(p.market_value, 2),
                }
                for p in positions.values()
            ],
            "source": f"broker/accounts (id={spec.id})",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_account 失败")
        return _err("get_account", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 8. list_trades —— 账户交易流水
# ---------------------------------------------------------------------- #
def list_trades(args: dict[str, Any]) -> dict[str, Any]:
    aid = args.get("account_id")
    since = args.get("since")
    limit = max(1, min(int(args.get("limit", 50)), 500))
    if aid is None:
        return _err("list_trades", "account_id 必填")
    try:
        from broker.accounts import get_default_manager

        mgr = get_default_manager()
        broker = mgr.get_broker(int(aid))
        trades = broker.list_trades(limit=limit)
        items = []
        for t in trades:
            filled_at = getattr(t, "filled_at", None) or getattr(t, "ts", None)
            row = {
                "code": getattr(t, "code", None),
                "name": getattr(t, "name", None),
                "side": getattr(t, "side", None),
                "qty": getattr(t, "qty", None),
                "price": round(float(getattr(t, "price", 0.0)), 4),
                "filled_at": filled_at,
                "fee": round(float(getattr(t, "commission", 0.0)), 2),
            }
            if since and filled_at and str(filled_at) < str(since):
                continue
            items.append(row)
        return {"items": items[:limit], "total": len(items), "source": f"broker/trades (id={aid})"}
    except Exception as exc:  # noqa: BLE001
        logger.exception("list_trades 失败")
        return _err("list_trades", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 9. get_watchlist —— 我的关注股
# ---------------------------------------------------------------------- #
def get_watchlist(args: dict[str, Any]) -> dict[str, Any]:
    """读取用户当前关注列表（SQLite watchlist_store —— source-of-truth）.

    早期版本读 config.yaml 是错的：用户在 web/CLI 增删 watchlist 之后，
    config.yaml 不会同步，会跟数据库分叉.
    """

    try:
        from data.watchlist_store import get_default_store

        store = get_default_store()
        rows = store.list_all()
        items = [
            {
                "code": r["code"],
                "name": r["name"],
                "market": r["market"],
                "sector": r["sector"] or None,
            }
            for r in rows
        ]
        return {
            "items": items,
            "total": len(items),
            "source": "data/watchlist.db (watchlist_store)",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_watchlist 失败")
        return _err("get_watchlist", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 10. compare_accounts —— 多账户净值对比
# ---------------------------------------------------------------------- #
def compare_accounts(args: dict[str, Any]) -> dict[str, Any]:
    raw = args.get("account_ids") or []
    if not isinstance(raw, list) or not raw:
        return _err("compare_accounts", "account_ids 必须为非空数组")
    try:
        from broker.accounts import get_default_manager

        mgr = get_default_manager()
        result: list[dict[str, Any]] = []
        for aid in raw:
            try:
                spec = mgr.get(int(aid))
                broker = mgr.get_broker(spec.id)
                portfolio_value = broker.get_portfolio_value({})
                positions = broker.get_positions({})
                initial_cash = broker.get_initial_cash()
                total_pnl_pct = (
                    (portfolio_value - initial_cash) / initial_cash * 100.0
                    if initial_cash
                    else 0.0
                )
                result.append(
                    {
                        "id": spec.id,
                        "name": spec.name,
                        "strategy_id": spec.strategy_id,
                        "portfolio_value": round(portfolio_value, 2),
                        "total_pnl_pct": round(total_pnl_pct, 3),
                        "positions_count": len(positions),
                    }
                )
            except Exception as inner:  # noqa: BLE001
                result.append({"id": int(aid), "error": str(inner)})
        return {"items": result, "source": "broker/accounts (compare)"}
    except Exception as exc:  # noqa: BLE001
        logger.exception("compare_accounts 失败")
        return _err("compare_accounts", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# Sprint 15 M3 —— 5 个分析 / 对比类工具
# ---------------------------------------------------------------------- #


# ---------------------------------------------------------------------- #
# 11. compare_stocks —— 对比 N 只股票同区间表现
# ---------------------------------------------------------------------- #
def compare_stocks(args: dict[str, Any]) -> dict[str, Any]:
    """对比多只股票在同一区间的 return / vol / max_dd / sharpe.

    用日 K 数据（``data/daily/<code>.parquet``）就地计算，不走 backtrader.
    """

    raw_codes = args.get("codes") or []
    days = int(args.get("days", 60))
    days = max(20, min(days, 500))
    if not isinstance(raw_codes, list) or len(raw_codes) < 2:
        return _err("compare_stocks", "codes 必须是 ≥ 2 只股票的数组")
    if len(raw_codes) > 10:
        return _err("compare_stocks", "最多对比 10 只股票")

    try:
        import math

        from data.storage import get_stock_path, load_dataframe, stock_data_exists

        items: list[dict[str, Any]] = []
        for code in raw_codes:
            code = str(code).strip()
            if not stock_data_exists(code):
                items.append({"code": code, "error": "未缓存"})
                continue
            df = load_dataframe(get_stock_path(code))
            sub = df.tail(days)
            if len(sub) < 5:
                items.append({"code": code, "error": "数据不足"})
                continue
            closes = sub["close"].astype(float)
            start = float(closes.iloc[0])
            end = float(closes.iloc[-1])
            ret = (end - start) / start * 100.0
            # 日收益率
            daily_ret = closes.pct_change().dropna()
            vol = float(daily_ret.std() * (252 ** 0.5) * 100.0)  # 年化波动
            # 最大回撤
            roll_max = closes.cummax()
            dd = ((closes - roll_max) / roll_max).min() * 100.0
            sharpe = (
                (daily_ret.mean() / daily_ret.std()) * (252 ** 0.5)
                if daily_ret.std() > 0
                else None
            )
            items.append(
                {
                    "code": code,
                    "start_date": str(sub.iloc[0]["date"])[:10],
                    "end_date": str(sub.iloc[-1]["date"])[:10],
                    "start_close": round(start, 4),
                    "end_close": round(end, 4),
                    "total_return_pct": round(ret, 2),
                    "annualized_volatility_pct": round(vol, 2),
                    "max_drawdown_pct": round(float(dd), 2),
                    "sharpe_ratio": round(float(sharpe), 2) if sharpe and not math.isnan(sharpe) else None,
                    "bars": len(sub),
                }
            )
        # 按 total_return 降序排
        valid = [it for it in items if "error" not in it]
        valid.sort(key=lambda x: x["total_return_pct"], reverse=True)
        invalid = [it for it in items if "error" in it]
        return {
            "items": valid + invalid,
            "best_return_code": valid[0]["code"] if valid else None,
            "worst_return_code": valid[-1]["code"] if valid else None,
            "lookback_days": days,
            "source": "data/daily/*.parquet (compare_stocks)",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("compare_stocks 失败")
        return _err("compare_stocks", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 12. get_sector_overview —— 行业近 N 天表现 + 龙头
# ---------------------------------------------------------------------- #
def get_sector_overview(args: dict[str, Any]) -> dict[str, Any]:
    """行业近 N 日表现：把 watchlist 按 sector 聚合，输出每行业的平均收益 + 涨幅龙头.

    数据源：``data/watchlist.db`` 的 ``sector`` 字段 + 各股的 daily.
    """

    days = int(args.get("days", 30))
    days = max(5, min(days, 250))
    sector_filter = (args.get("sector") or "").strip() or None

    try:
        from collections import defaultdict

        from data.storage import get_stock_path, load_dataframe, stock_data_exists
        from data.watchlist_store import get_default_store

        wl = get_default_store().list_all()

        # 按 sector 分组
        bucket: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for w in wl:
            sec = str(w.get("sector") or "未分类")
            if sector_filter and sec != sector_filter:
                continue
            code = str(w.get("code") or "")
            if not code or not stock_data_exists(code):
                continue
            df = load_dataframe(get_stock_path(code)).tail(days)
            if len(df) < 2:
                continue
            start = float(df.iloc[0]["close"])
            end = float(df.iloc[-1]["close"])
            ret = (end - start) / start * 100.0
            bucket[sec].append(
                {
                    "code": code,
                    "name": str(w.get("name", "")),
                    "return_pct": round(ret, 2),
                    "end_close": round(end, 4),
                }
            )

        # 聚合
        sectors: list[dict[str, Any]] = []
        for sec, stocks in bucket.items():
            if not stocks:
                continue
            stocks.sort(key=lambda x: x["return_pct"], reverse=True)
            avg_ret = sum(s["return_pct"] for s in stocks) / len(stocks)
            sectors.append(
                {
                    "sector": sec,
                    "stock_count": len(stocks),
                    "avg_return_pct": round(avg_ret, 2),
                    "leader": stocks[0],     # 涨幅最大
                    "laggard": stocks[-1],   # 涨幅最小
                    "stocks": stocks,
                }
            )
        sectors.sort(key=lambda x: x["avg_return_pct"], reverse=True)
        return {
            "items": sectors,
            "lookback_days": days,
            "total_stocks": sum(s["stock_count"] for s in sectors),
            "source": f"data/watchlist.db + data/daily ({days}d)",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_sector_overview 失败")
        return _err("get_sector_overview", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 13. query_ic_history —— 因子 IC 时间序列
# ---------------------------------------------------------------------- #
def query_ic_history(args: dict[str, Any]) -> dict[str, Any]:
    """查询单个因子的 IC 历史时序，回答「这个因子最近还灵不灵」.

    数据源：``data/ic_reports/_history.json``（research/ic_monitor 产出）.
    """

    factor = (args.get("factor") or "").strip()
    last_n = int(args.get("last_n_periods", 6))
    last_n = max(1, min(last_n, 24))
    if not factor:
        return _err("query_ic_history", "factor 必填，如 ``trend`` / ``rsi`` / ``volume``")

    try:
        from api.routers.research import _read_history_index

        rows = _read_history_index()[-last_n:]
        if not rows:
            return _err("query_ic_history", "尚无 IC 历史数据；请先跑 research/ic_monitor")

        # 抽出该 factor 的时序
        series: list[dict[str, Any]] = []
        for r in rows:
            reports = r.get("reports") or {}
            rep = reports.get(factor)
            if rep is None:
                continue
            series.append(
                {
                    "period_label": r.get("period_label"),
                    "ic_30d": rep.get("ic_30d", {}).get("ic") if rep.get("ic_30d") else None,
                    "ic_60d": rep.get("ic_60d", {}).get("ic") if rep.get("ic_60d") else None,
                    "ic_90d": rep.get("ic_90d", {}).get("ic") if rep.get("ic_90d") else None,
                    "status": rep.get("status"),
                    "consecutive_failing": rep.get("consecutive_failing_months", 0),
                    "current_weight": rep.get("current_weight"),
                }
            )
        if not series:
            return _err(
                "query_ic_history",
                f"因子 '{factor}' 不在 IC 报告中；可用因子见 reports.keys()",
            )
        # 简单趋势判断：最近 3 期 |ic_60d| 的均值
        recent = [abs(s["ic_60d"]) for s in series[-3:] if s.get("ic_60d") is not None]
        recent_mean = sum(recent) / len(recent) if recent else None
        verdict = "无数据"
        if recent_mean is not None:
            if recent_mean >= 0.05:
                verdict = "有效（|IC| ≥ 0.05）"
            elif recent_mean >= 0.02:
                verdict = "边际（0.02 ≤ |IC| < 0.05）"
            else:
                verdict = "失效（|IC| < 0.02）"
        return {
            "factor": factor,
            "verdict": verdict,
            "recent_3p_mean_abs_ic_60d": round(recent_mean, 4) if recent_mean else None,
            "series": series,
            "source": "data/ic_reports/_history.json",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("query_ic_history 失败")
        return _err("query_ic_history", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 14. get_correlation —— 两只股票相关性 + beta
# ---------------------------------------------------------------------- #
def get_correlation(args: dict[str, Any]) -> dict[str, Any]:
    """两只股票最近 N 天日收益率的相关系数 + beta（A 对 B 的回归系数）."""

    code_a = str(args.get("code_a", "")).strip()
    code_b = str(args.get("code_b", "")).strip()
    days = int(args.get("days", 60))
    days = max(20, min(days, 500))
    if not code_a or not code_b:
        return _err("get_correlation", "code_a / code_b 必填")
    if code_a == code_b:
        return _err("get_correlation", "code_a / code_b 不能相同")

    try:
        import pandas as pd

        from data.storage import get_stock_path, load_dataframe, stock_data_exists

        if not stock_data_exists(code_a) or not stock_data_exists(code_b):
            return _err("get_correlation", "code_a 或 code_b 数据未缓存")

        df_a = load_dataframe(get_stock_path(code_a)).tail(days * 2)[["date", "close"]].copy()
        df_b = load_dataframe(get_stock_path(code_b)).tail(days * 2)[["date", "close"]].copy()
        df_a.columns = ["date", "a"]
        df_b.columns = ["date", "b"]
        merged = pd.merge(df_a, df_b, on="date", how="inner").tail(days)
        if len(merged) < 10:
            return _err("get_correlation", f"两标交集仅 {len(merged)} 行，样本不足")

        ret_a = merged["a"].pct_change().dropna()
        ret_b = merged["b"].pct_change().dropna()
        n = min(len(ret_a), len(ret_b))
        ret_a = ret_a.tail(n)
        ret_b = ret_b.tail(n)

        corr = float(ret_a.corr(ret_b))
        # beta_a_on_b = cov(a,b) / var(b)
        cov_ab = float(((ret_a - ret_a.mean()) * (ret_b - ret_b.mean())).sum() / (n - 1))
        var_b = float(((ret_b - ret_b.mean()) ** 2).sum() / (n - 1))
        beta = cov_ab / var_b if var_b > 0 else None

        # 解读
        if corr >= 0.8:
            verdict = "高度相关（共振强，分散效应弱）"
        elif corr >= 0.5:
            verdict = "中度相关"
        elif corr >= 0.2:
            verdict = "低相关"
        elif corr >= -0.2:
            verdict = "几乎无关（分散效应好）"
        else:
            verdict = "负相关（对冲价值）"

        return {
            "code_a": code_a,
            "code_b": code_b,
            "days_overlap": n,
            "correlation": round(corr, 4),
            "beta_a_on_b": round(beta, 4) if beta is not None else None,
            "verdict": verdict,
            "start_date": str(merged.iloc[0]["date"])[:10],
            "end_date": str(merged.iloc[-1]["date"])[:10],
            "source": f"data/daily ({code_a} ∩ {code_b}, {n}d)",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_correlation 失败")
        return _err("get_correlation", f"内部异常: {exc!s}")


# ---------------------------------------------------------------------- #
# 15. replay_strategy —— 对话里直接跑 mini-backtest
# ---------------------------------------------------------------------- #
def replay_strategy(args: dict[str, Any]) -> dict[str, Any]:
    """直接对话里跑一段 mini-backtest，返回核心指标 + 前 N 笔成交.

    把 ``/api/backtest/single`` 的能力暴露给 LLM，避免 LLM 凭印象瞎说收益.
    """

    code = str(args.get("code", "")).strip()
    strategy_id = str(args.get("strategy_id", "")).strip()
    start_date = str(args.get("start_date", "")).strip()
    end_date = str(args.get("end_date", "")).strip()
    initial_cash = float(args.get("initial_cash", 100_000))

    if not code or not strategy_id or not start_date or not end_date:
        return _err(
            "replay_strategy",
            "code / strategy_id / start_date / end_date 都必填",
        )

    try:
        from api.routers.backtest import _run_single_backtest
    except Exception:  # noqa: BLE001
        # 若新接口名不一样，回落到 import 整个模块走主路径
        _run_single_backtest = None

    try:
        # 直接复用 backtest router 的内部函数（避免重复实现 backtrader 流水）
        # 没暴露专用函数？走 /api/backtest/single 的核心逻辑
        from api.routers import backtest as backtest_router

        klass = backtest_router._STRATEGY_REGISTRY.get(strategy_id)  # noqa: SLF001
        if klass is None and strategy_id.startswith("dsl_"):
            # 进程级 registry 尚未 bootstrap（如 standalone python 调用）—— 从 DB 现编译
            try:
                from llm.strategy.store import get_strategy_store
                from strategies.dsl.compiler import compile_dsl
                from strategies.dsl.registry import promote_dsl
                from strategies.dsl.spec import validate_dsl_payload

                for s in get_strategy_store().list(latest_per_name=True):
                    if not s.promoted:
                        continue
                    if s.runtime_id() != strategy_id:
                        continue
                    dsl = validate_dsl_payload(s.dsl)
                    klass = compile_dsl(dsl)
                    promote_dsl(strategy_id, klass)
                    break
            except Exception as boot_exc:  # noqa: BLE001
                logger.warning("replay_strategy bootstrap %s 失败: %s", strategy_id, boot_exc)
        if klass is None:
            return _err(
                "replay_strategy",
                f"未知 strategy_id={strategy_id}；可用见 /api/strategies",
            )

        from data.storage import get_stock_path, load_dataframe, stock_data_exists

        if not stock_data_exists(code):
            return _err("replay_strategy", f"未缓存 {code}")

        df = load_dataframe(get_stock_path(code))
        # date 列是 datetime64 —— 用 pd.Timestamp 比较，str 会全 False
        import pandas as pd

        ts_start = pd.Timestamp(start_date)
        ts_end = pd.Timestamp(end_date)
        mask = (df["date"] >= ts_start) & (df["date"] <= ts_end)
        sub = df[mask].copy()
        if len(sub) < 10:
            return _err(
                "replay_strategy",
                f"区间数据 < 10 行（仅 {len(sub)}），缩短区间或检查日期",
            )
        sub.set_index("date", inplace=True)

        import backtrader as bt

        trades_log: list[dict[str, Any]] = []

        class _Capture(klass):  # type: ignore[misc, valid-type]
            def notify_order(self, order: Any) -> None:
                # 多腿 DSL：把 super 的 state 推进保留
                try:
                    super().notify_order(order)
                except Exception:  # noqa: BLE001
                    pass
                if order.status == order.Completed:
                    try:
                        import backtrader.utils.date as bt_dt

                        d = bt_dt.num2date(float(order.executed.dt)).date().isoformat()
                    except Exception:  # noqa: BLE001
                        d = str(order.executed.dt)
                    trades_log.append(
                        {
                            "date": d,
                            "side": "BUY" if order.isbuy() else "SELL",
                            "price": round(float(order.executed.price), 4),
                            "size": int(abs(order.executed.size)),
                        }
                    )

        cerebro = bt.Cerebro(stdstats=False, runonce=True)
        cerebro.adddata(bt.feeds.PandasData(dataname=sub, datetime=None))
        cerebro.broker.setcash(initial_cash)
        cerebro.broker.setcommission(commission=0.00025)
        cerebro.addstrategy(_Capture)
        cerebro.run()
        final_value = float(cerebro.broker.getvalue())

        ret_pct = (final_value - initial_cash) / initial_cash * 100
        # buy & hold 对比
        first_close = float(sub.iloc[0]["close"])
        last_close = float(sub.iloc[-1]["close"])
        bh_ret = (last_close - first_close) / first_close * 100
        alpha = ret_pct - bh_ret

        # 简单胜率：BUY → 下一次 SELL 配对，比较 price
        buy_log: dict[str, Any] | None = None
        wins = 0
        completed = 0
        for t in trades_log:
            if t["side"] == "BUY":
                buy_log = t
            elif t["side"] == "SELL" and buy_log:
                completed += 1
                if t["price"] > buy_log["price"]:
                    wins += 1
                buy_log = None

        return {
            "code": code,
            "strategy_id": strategy_id,
            "start_date": start_date,
            "end_date": end_date,
            "trading_days": len(sub),
            "initial_cash": initial_cash,
            "final_value": round(final_value, 2),
            "total_return_pct": round(ret_pct, 2),
            "buy_and_hold_return_pct": round(bh_ret, 2),
            "alpha_vs_bh_pct": round(alpha, 2),
            "completed_trades": completed,
            "win_rate_pct": round(wins / completed * 100, 1) if completed else None,
            "first_5_trades": trades_log[:5],
            "last_5_trades": trades_log[-5:] if len(trades_log) > 5 else [],
            "total_orders": len(trades_log),
            "source": f"backtrader cerebro ({code} × {strategy_id}, {start_date}→{end_date})",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("replay_strategy 失败")
        return _err("replay_strategy", f"内部异常: {exc!s}")


# ====================================================================== #
# Sprint 16-B  消息面 / 财报类工具
# ====================================================================== #
from data.cache import JSONCache  # noqa: E402

_FINANCIALS_CACHE = JSONCache("financials", ttl_seconds=4 * 3600)
_INFO_CACHE = JSONCache("company_info", ttl_seconds=24 * 3600)
_SECTOR_NEWS_CACHE = JSONCache("sector_news", ttl_seconds=30 * 60)
_MACRO_NEWS_CACHE = JSONCache("macro_news", ttl_seconds=60 * 60)
_STOCK_NEWS_CACHE = JSONCache("stock_news", ttl_seconds=60 * 60)
# Sprint 18 · 板块热点（盘中变化快，5min 缓存即可）
_HOT_SECTORS_CACHE = JSONCache("hot_sectors", ttl_seconds=5 * 60)
# 业绩预告（季度发布，4h 缓存）
_EARNINGS_CACHE = JSONCache("earnings_forecast", ttl_seconds=4 * 3600)
# 重大公告（30min 缓存：盘中也可能新出公告）
_ANNOUNCE_CACHE = JSONCache("stock_announcements", ttl_seconds=30 * 60)


def _validate_code(args: dict[str, Any], tool: str) -> tuple[str, dict[str, Any] | None]:
    code = str(args.get("code", "")).strip()
    if not code or not code.isdigit() or len(code) != 6:
        return "", _err(tool, f"非法 code: {code!r}（需 6 位数字）")
    return code, None


def get_company_financials(args: dict[str, Any]) -> dict[str, Any]:
    code, err = _validate_code(args, "get_company_financials")
    if err:
        return err
    try:
        from data import news_fetcher

        return _FINANCIALS_CACHE.get_or_fetch(
            code,
            lambda: news_fetcher.fetch_company_financials(code),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_company_financials 失败")
        return _err("get_company_financials", f"AKShare 调用失败: {exc!s}")


def get_company_info(args: dict[str, Any]) -> dict[str, Any]:
    code, err = _validate_code(args, "get_company_info")
    if err:
        return err
    try:
        from data import news_fetcher

        return _INFO_CACHE.get_or_fetch(
            code,
            lambda: news_fetcher.fetch_company_info(code),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_company_info 失败")
        return _err("get_company_info", f"AKShare 调用失败: {exc!s}")


def get_sector_news(args: dict[str, Any]) -> dict[str, Any]:
    sector = str(args.get("sector", "")).strip()
    if not sector:
        return _err("get_sector_news", "缺少 sector（板块名 / 概念名）")
    try:
        days = int(args.get("days", 7))
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 30))

    cache_key = f"{sector}__{days}"
    try:
        from data import news_fetcher

        return _SECTOR_NEWS_CACHE.get_or_fetch(
            cache_key,
            lambda: news_fetcher.fetch_sector_news(sector, days=days),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_sector_news 失败")
        return _err("get_sector_news", f"AKShare 调用失败: {exc!s}")


def get_macro_news(args: dict[str, Any]) -> dict[str, Any]:
    category = str(args.get("category", "policy")).strip().lower() or "policy"
    if category not in {"policy", "macro", "industry"}:
        return _err(
            "get_macro_news",
            f"非法 category: {category!r}，仅支持 policy / macro / industry",
        )
    try:
        days = int(args.get("days", 7))
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 30))

    cache_key = f"{category}__{days}"
    try:
        from data import news_fetcher

        return _MACRO_NEWS_CACHE.get_or_fetch(
            cache_key,
            lambda: news_fetcher.fetch_macro_news(category=category, days=days),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_macro_news 失败")
        return _err("get_macro_news", f"AKShare 调用失败: {exc!s}")


def get_stock_news(args: dict[str, Any]) -> dict[str, Any]:
    code, err = _validate_code(args, "get_stock_news")
    if err:
        return err
    try:
        days = int(args.get("days", 7))
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 30))

    cache_key = f"{code}__{days}"
    try:
        from data import news_fetcher

        return _STOCK_NEWS_CACHE.get_or_fetch(
            cache_key,
            lambda: news_fetcher.fetch_stock_news(code, days=days),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_stock_news 失败")
        return _err("get_stock_news", f"AKShare 调用失败: {exc!s}")


# ====================================================================== #
# Sprint 18 · 板块热点 / 业绩预告 / 重大公告
# ====================================================================== #
def get_hot_sectors(args: dict[str, Any]) -> dict[str, Any]:
    """全市场板块涨跌排行 + 资金流入榜（行业 + 概念）."""
    kind = str(args.get("kind", "both")).strip().lower() or "both"
    if kind not in {"industry", "concept", "both"}:
        return _err("get_hot_sectors", f"非法 kind: {kind!r}（仅 industry/concept/both）")
    try:
        top = int(args.get("top", 10))
    except (TypeError, ValueError):
        top = 10
    top = max(3, min(top, 30))

    cache_key = f"{kind}__{top}"
    try:
        from data import news_fetcher

        return _HOT_SECTORS_CACHE.get_or_fetch(
            cache_key,
            lambda: news_fetcher.fetch_hot_sectors(kind=kind, top=top),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_hot_sectors 失败")
        return _err("get_hot_sectors", f"AKShare 调用失败: {exc!s}")


def get_earnings_forecast(args: dict[str, Any]) -> dict[str, Any]:
    """业绩预告 + 业绩快报（最近一期）.

    args:
        code (optional): 6 位股票代码；不传 = 全市场最新一批
        period (optional): YYYYMMDD 季度末；不传 = 自动推断
    """
    raw_code = str(args.get("code") or "").strip()
    if raw_code:
        if not raw_code.isdigit() or len(raw_code) != 6:
            return _err("get_earnings_forecast", f"非法 code: {raw_code!r}（需 6 位数字）")
    code = raw_code or None
    raw_period = str(args.get("period") or "").strip()
    if raw_period and (not raw_period.isdigit() or len(raw_period) != 8):
        return _err(
            "get_earnings_forecast",
            f"非法 period: {raw_period!r}（需 YYYYMMDD 格式）",
        )
    period = raw_period or None

    cache_key = f"{code or 'all'}__{period or 'auto'}"
    try:
        from data import news_fetcher

        return _EARNINGS_CACHE.get_or_fetch(
            cache_key,
            lambda: news_fetcher.fetch_earnings_forecast(code=code, period=period),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_earnings_forecast 失败")
        return _err("get_earnings_forecast", f"AKShare 调用失败: {exc!s}")


def get_stock_announcements(args: dict[str, Any]) -> dict[str, Any]:
    """近 N 天单只股票重大公告（按 7 大类聚合：财报 / 分红配股 / 股东变动 /
    重大事项 / 人事变动 / 调研活动 / 其他）."""
    code, err = _validate_code(args, "get_stock_announcements")
    if err:
        return err
    try:
        days = int(args.get("days", 30))
    except (TypeError, ValueError):
        days = 30
    days = max(1, min(days, 180))
    category = str(args.get("category") or "").strip() or None
    if category and category not in {
        "财报", "分红配股", "股东变动", "重大事项", "人事变动", "调研活动", "其他",
    }:
        return _err(
            "get_stock_announcements",
            f"非法 category: {category!r}（仅 财报/分红配股/股东变动/重大事项/人事变动/调研活动/其他）",
        )

    cache_key = f"{code}__{days}__{category or 'all'}"
    try:
        from data import news_fetcher

        return _ANNOUNCE_CACHE.get_or_fetch(
            cache_key,
            lambda: news_fetcher.fetch_stock_announcements(
                code, days=days, category=category,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_stock_announcements 失败")
        return _err("get_stock_announcements", f"AKShare 调用失败: {exc!s}")
