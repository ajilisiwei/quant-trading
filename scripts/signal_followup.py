"""信号事后表现追踪 cron 脚本.

每个交易日跑一次（晚于 ``daily_signal_scan`` 即可），把 signals.db 里
**已经过去 5/10/20 个交易日** 但 ``forward_return_*d`` 还为 NULL 的信号补上
事后涨跌幅。

这样月底回顾时能直接查"上周这条 BUY 信号 5 天后真涨了吗"，判断策略
是否在退化。

口径：以信号 ``date`` 字段对应的当日 close 为基准，N 个**交易日后**的 close
计算 ``(future - signal_close) / signal_close * 100``。
本地 daily 数据缺失时跳过该信号（保留 NULL）。

用法::

    python -m scripts.signal_followup           # 全部回填
    python -m scripts.signal_followup --limit 100   # 仅最近 100 条
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Any

import pandas as pd

from signals.store import get_default_store

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DAILY_DIR = PROJECT_ROOT / "data" / "daily"

HORIZONS = (5, 10, 20)


def _load_closes(code: str) -> pd.DataFrame | None:
    f = DAILY_DIR / f"{code}.parquet"
    if not f.exists():
        return None
    try:
        df = pd.read_parquet(f, columns=["date", "close"])
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 %s 失败: %s", f, exc)
        return None
    if df.empty:
        return None
    df = df.sort_values("date").reset_index(drop=True)
    df["date"] = pd.to_datetime(df["date"])
    return df


def _forward_return(
    closes: pd.DataFrame, signal_date: str, n_days: int
) -> float | None:
    """以 signal_date 当日（或之前最近一根）close 为基，找 N 个交易日后 close 算涨跌."""
    try:
        ts = pd.to_datetime(signal_date)
    except Exception:  # noqa: BLE001
        return None
    # 找 ≤ signal_date 的最后一根
    eligible = closes[closes["date"] <= ts]
    if eligible.empty:
        return None
    base_idx = eligible.index[-1]
    target_idx = base_idx + n_days
    if target_idx >= len(closes):
        return None  # 还没过 N 天
    base = float(eligible["close"].iloc[-1])
    future = float(closes["close"].iloc[target_idx])
    if base <= 0:
        return None
    return (future - base) / base * 100.0


def backfill(limit: int = 1000) -> dict[str, int]:
    store = get_default_store()
    # 找"任一 forward_return_* 为 NULL 且非 blocked"的信号
    with store._connect() as conn:  # noqa: SLF001 — store 内部接口
        cur = conn.execute(
            """
            SELECT id, code, date
            FROM signals
            WHERE blocked = 0
              AND (forward_return_5d IS NULL
                   OR forward_return_10d IS NULL
                   OR forward_return_20d IS NULL)
            ORDER BY id ASC
            LIMIT ?
            """,
            (int(limit),),
        )
        rows = cur.fetchall()
    if not rows:
        logger.info("没有需要回填的信号")
        return {"checked": 0, "filled": 0}

    closes_cache: dict[str, pd.DataFrame | None] = {}
    filled = 0
    with store._connect() as conn:
        for r in rows:
            code = r["code"]
            sig_date = r["date"]
            if not sig_date:
                continue
            if code not in closes_cache:
                closes_cache[code] = _load_closes(code)
            closes = closes_cache[code]
            if closes is None:
                continue
            updates: dict[str, float | None] = {}
            for n in HORIZONS:
                col = f"forward_return_{n}d"
                # 只补还没填的
                cur = conn.execute(
                    f"SELECT {col} FROM signals WHERE id = ?", (r["id"],)
                )
                cur_val = cur.fetchone()[col] if cur else None
                if cur_val is not None:
                    continue
                ret = _forward_return(closes, sig_date, n)
                if ret is not None:
                    updates[col] = ret
            if updates:
                set_clause = ", ".join(f"{k} = ?" for k in updates)
                conn.execute(
                    f"UPDATE signals SET {set_clause} WHERE id = ?",
                    (*updates.values(), r["id"]),
                )
                filled += 1
                logger.info(
                    "id=%d %s %s → %s",
                    r["id"],
                    code,
                    sig_date,
                    ", ".join(f"{k}={v:.2f}%" for k, v in updates.items()),
                )
    return {"checked": len(rows), "filled": filled}


def main() -> None:
    parser = argparse.ArgumentParser(description="信号事后表现追踪")
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    stats = backfill(limit=args.limit)
    print(f"检查 {stats['checked']} 条 · 回填 {stats['filled']} 条")


if __name__ == "__main__":
    main()
