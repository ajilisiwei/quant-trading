"""批量扫描 — 把 :func:`research.scorer.score_dataframe` 跑遍 watchlist / 任意代码集.

返回结构与单只研究分一致，但额外含 ``error`` 字段，便于 UI 表格直接渲染失败行。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

import pandas as pd

from backtest.feed import load_backtrader_data
from research.scorer import ResearchScore, score_dataframe

logger = logging.getLogger(__name__)


# 默认回看 120 个自然日，足够覆盖 MA60 + MACD slow=26 + 缓冲
DEFAULT_LOOKBACK_DAYS = 120


@dataclass(frozen=True)
class ScanRow:
    code: str
    name: str
    score: ResearchScore | None  # None = 失败
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.score is not None


@dataclass(frozen=True)
class ScanRequest:
    """批量扫描入参."""

    items: tuple[tuple[str, str], ...]  # (code, name)
    lookback_days: int = DEFAULT_LOOKBACK_DAYS
    min_score: float | None = None      # 过滤：低于此分数的不返回
    only_signals: tuple[str, ...] = field(default_factory=tuple)


def _date_range(lookback_days: int) -> tuple[str, str]:
    end = datetime.now().date()
    start = end - timedelta(days=lookback_days)
    return start.strftime("%Y%m%d"), end.strftime("%Y%m%d")


def _load_df(code: str, lookback_days: int) -> pd.DataFrame | None:
    """复用 backtest.feed 的本地缓存逻辑，拿到 OHLCV DataFrame."""
    start, end = _date_range(lookback_days)
    try:
        feed = load_backtrader_data(
            stock_code=code, start_date=start, end_date=end, name=code
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("研究扫描加载 %s 失败: %s", code, exc)
        raise
    df = feed.params.dataname  # AStockData → DataFrame
    if hasattr(df, "copy"):
        return df.copy()
    return None


def scan_codes(
    items: list[tuple[str, str]] | tuple[tuple[str, str], ...],
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    min_score: float | None = None,
    only_signals: tuple[str, ...] = (),
    progress_cb: "Callable[[int, int, str], None] | None" = None,
    df_loader: "Callable[[str, int], pd.DataFrame | None] | None" = None,
) -> list[ScanRow]:
    """对一组 (code, name) 跑研究分数。

    :param df_loader: 注入自定义数据加载器，用于测试/离线场景；默认复用
        :func:`backtest.feed.load_backtrader_data` 的本地缓存。
    :returns: 已按 score 降序排列的 :class:`ScanRow` 列表（失败的排末尾）。
    """
    loader = df_loader or _load_df
    rows: list[ScanRow] = []
    for i, (code, name) in enumerate(items, 1):
        try:
            df = loader(code, lookback_days)
            if df is None or len(df) == 0:
                rows.append(
                    ScanRow(code=code, name=name, score=None, error="empty data")
                )
                continue
            score = score_dataframe(df, code=code, name=name)
            if score is None:
                rows.append(
                    ScanRow(
                        code=code,
                        name=name,
                        score=None,
                        error="indicators not enough",
                    )
                )
                continue
            rows.append(ScanRow(code=code, name=name, score=score))
        except Exception as exc:  # noqa: BLE001
            rows.append(
                ScanRow(code=code, name=name, score=None, error=str(exc)[:200])
            )
        if progress_cb is not None:
            try:
                progress_cb(i, len(items), code)
            except Exception:  # noqa: BLE001
                logger.exception("progress_cb 抛错（已吞）")

    # 过滤 + 排序
    out = list(rows)
    if min_score is not None:
        out = [r for r in out if (r.ok and r.score and r.score.score >= min_score)]
    if only_signals:
        signals_set = set(only_signals)
        out = [
            r for r in out if r.ok and r.score and r.score.signal in signals_set
        ]

    # 失败行排末尾，成功行按分数降序
    return sorted(
        out,
        key=lambda r: (
            0 if r.ok and r.score is not None else 1,
            -(r.score.score if r.ok and r.score else 0.0),
        ),
    )
