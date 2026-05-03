"""10 个工具的 handler —— 全部封装现有 API / 模块.

设计纪律：

1. 入口必须 try/except；不抛异常，失败返回 ``{"error": str, "source": str}``
2. 出参一定带 ``source`` 字段，方便前端做 [N] 引用链接
3. 价格 / 数字精度参考 :mod:`api.routers.research` 的 ``_serialize_score``
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------- #
# 共享 helper
# ---------------------------------------------------------------------- #
def _err(source: str, msg: str) -> dict[str, Any]:
    return {"error": msg, "source": source}


# ---------------------------------------------------------------------- #
# 1. get_quote —— 拉某股最新行情（用最近一条 daily K）
# ---------------------------------------------------------------------- #
def get_quote(args: dict[str, Any]) -> dict[str, Any]:
    code = str(args.get("code", "")).strip()
    if not code or not code.isdigit() or len(code) != 6:
        return _err("get_quote", f"非法 code: {code!r}（需 6 位数字）")
    try:
        from data.storage import get_stock_path, load_dataframe, stock_data_exists

        if not stock_data_exists(code):
            return _err("get_quote", f"未缓存代码 {code} —— 先在行情页拉取")
        df = load_dataframe(get_stock_path(code))
        if df.empty:
            return _err("get_quote", "数据为空")
        last = df.iloc[-1]
        prev_close = float(df.iloc[-2]["close"]) if len(df) >= 2 else float(last["close"])
        change = float(last["close"]) - prev_close
        change_pct = (change / prev_close * 100) if prev_close else 0.0
        return {
            "code": code,
            "date": str(last["date"])[:10],
            "open": round(float(last["open"]), 4),
            "high": round(float(last["high"]), 4),
            "low": round(float(last["low"]), 4),
            "close": round(float(last["close"]), 4),
            "volume": int(last.get("volume", 0)),
            "change": round(change, 4),
            "change_pct": round(change_pct, 3),
            "source": f"data/daily/{code}.parquet (last row)",
        }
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
    try:
        from data.storage import get_stock_path, load_dataframe, stock_data_exists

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
        return {
            "code": code,
            "days": len(items),
            "items": items,
            "source": f"data/daily/{code}.parquet (last {days} rows)",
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
    try:
        cfg_path = Path("config/config.yaml")
        if not cfg_path.exists():
            return _err("get_watchlist", "config.yaml 不存在")
        cfg = yaml.safe_load(cfg_path.read_text("utf-8")) or {}
        wl = (cfg.get("portfolio") or {}).get("watchlist") or []
        items = [
            {
                "code": str(w.get("code")),
                "name": str(w.get("name", "")),
                "market": w.get("market") or "ASHARE",
                "sector": w.get("sector"),
            }
            for w in wl
            if w.get("code")
        ]
        return {"items": items, "total": len(items), "source": "config.yaml/portfolio.watchlist"}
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
