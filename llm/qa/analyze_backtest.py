"""历史同场景命中率计算（M3 核心差异化）.

把 AI 个股分析的 ``operation`` 升级为『历史数据校准的概率推荐』：
对当前分析时刻的特征 fingerprint（RSI / MA 排列 / 量比 / bias）在该
code 过去 ~2 年 daily parquet 中找『同场景』日期，统计 T+N 收益。

例：
    "AI 判断: 买入 · 历史同场景 72% 命中（25/35）· 平均 +4.2%（T+5）"

接口约定（与 ``analyze.py`` 集成）::

    fp = build_fingerprint(df)         # 从 daily DataFrame 计算当前 fingerprint
    ev = compute_evidence(code, "买入", fp, n_days=5)
    if ev:  # 样本不足返回 None
        analysis.historical_evidence = ev

设计原则
--------
1. **向量化**：一次性 load 整个 df，用 pandas mask 找同场景日期，禁止
   for-loop 每天读 parquet。
2. **模糊匹配**：fingerprint 数值用区间（RSI ±10 / 量比 ±0.3 / MA 排列
   多/空头匹配），避免精确比对几乎无样本。
3. **样本下限**：< 5 个匹配返回 None，避免小样本噪音。
4. **命中定义**：
   - 买入/加仓 → 收盘价 T+N 日 > 触发日收盘 视为命中
   - 卖出/减仓 → 收盘价 T+N 日 < 触发日收盘 视为命中
   - 持有/观望 → 不计算（业务上没有明确方向，返回 None）
"""

from __future__ import annotations

import logging
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field

from data.storage import get_stock_path, load_dataframe, stock_data_exists

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# Schema
# ---------------------------------------------------------------------- #
OperationT = Literal["买入", "加仓", "持有", "观望", "减仓", "卖出"]

# 看多方向：T+N 收盘 > 触发日视为命中
_BULLISH_OPS: frozenset[str] = frozenset({"买入", "加仓"})
# 看空方向：T+N 收盘 < 触发日视为命中
_BEARISH_OPS: frozenset[str] = frozenset({"卖出", "减仓"})

# 模糊匹配半径
RSI_TOLERANCE: float = 10.0     # RSI ±10
VR_TOLERANCE: float = 0.30      # 量比 ±0.3
BIAS_TOLERANCE: float = 3.0     # 乖离率 ±3%

# 历史回溯窗口（trading days），约 2 年
DEFAULT_LOOKBACK_DAYS: int = 480
MIN_SAMPLE_COUNT: int = 5


class HistoricalEvidence(BaseModel):
    """单 operation 的历史可信度统计."""

    operation: OperationT = Field(..., description="本次 AI 给出的操作")
    sample_count: int = Field(..., ge=0, description="历史匹配样本数")
    hit_rate: float = Field(
        ..., ge=0, le=1,
        description="命中率（操作方向对的比例）0-1",
    )
    avg_return_pct: float = Field(
        ..., description="T+N 平均收益率 %（如 4.2 表示 +4.2%）",
    )
    median_return_pct: float = Field(..., description="T+N 中位数收益率 %")
    n_days: int = Field(5, ge=1, description="T+N 的 N（持仓天数）")
    horizon_label: str = Field("T+5", description="人类可读 horizon 标签")


# ---------------------------------------------------------------------- #
# Fingerprint 计算（向量化）
# ---------------------------------------------------------------------- #
def _rsi_series(close: pd.Series, period: int = 14) -> pd.Series:
    """向量化 RSI（Wilder 简化版，与 research.factors._rsi 一致）."""
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    rs = gain / loss.replace(0, pd.NA)
    rsi = 100 - 100 / (1 + rs)
    # loss == 0 时 rsi 设为 100（与 _rsi 行为一致）
    rsi = rsi.where(loss != 0, 100.0)
    return rsi.astype(float)


def _ma_alignment_code(ma5: float, ma10: float, ma20: float) -> int:
    """把 MA 排列编码为整数，模糊匹配用：
    +1 多头 (ma5 > ma10 > ma20)
    -1 空头 (ma5 < ma10 < ma20)
     0 其他（震荡 / 缠绕）
    """
    if ma5 > ma10 > ma20:
        return 1
    if ma5 < ma10 < ma20:
        return -1
    return 0


def _compute_feature_frame(df: pd.DataFrame) -> pd.DataFrame:
    """在整 df 上一次性算出每一日的 fingerprint（向量化）.

    返回的 DataFrame 列：
        close, rsi14, ma5, ma10, ma20, vol_ratio, bias5, ma_align
    缺失值用 NaN（前 ~20 行会有 NaN）.
    """
    out = pd.DataFrame(index=df.index)
    close = df["close"].astype(float)
    volume = df["volume"].astype(float)

    out["close"] = close
    out["rsi14"] = _rsi_series(close, 14)
    out["ma5"] = close.rolling(5).mean()
    out["ma10"] = close.rolling(10).mean()
    out["ma20"] = close.rolling(20).mean()

    # 量比：当日 volume / 前 5 日均量（不含当日）
    avg5_prev = volume.shift(1).rolling(5).mean()
    out["vol_ratio"] = (volume / avg5_prev).replace([float("inf"), -float("inf")], pd.NA)

    out["bias5"] = (close - out["ma5"]) / out["ma5"] * 100.0

    out["ma_align"] = [
        _ma_alignment_code(r["ma5"], r["ma10"], r["ma20"])
        if pd.notna(r["ma5"]) and pd.notna(r["ma10"]) and pd.notna(r["ma20"])
        else 0
        for _, r in out.iterrows()
    ]
    return out


def build_fingerprint(df: pd.DataFrame) -> dict[str, float] | None:
    """从 daily DataFrame 算出『当下』的 fingerprint dict.

    :returns: ``{"rsi14": ..., "ma_align": +1/0/-1, "vol_ratio": ...,
                 "bias5": ...}``，数据不足返回 None。
    """
    if df.empty or len(df) < 20 or "close" not in df.columns:
        return None
    feat = _compute_feature_frame(df)
    last = feat.iloc[-1]
    if pd.isna(last["rsi14"]) or pd.isna(last["vol_ratio"]) or pd.isna(last["bias5"]):
        return None
    return {
        "rsi14": float(last["rsi14"]),
        "ma_align": int(last["ma_align"]),
        "vol_ratio": float(last["vol_ratio"]),
        "bias5": float(last["bias5"]),
    }


# ---------------------------------------------------------------------- #
# 同场景匹配 + 收益统计
# ---------------------------------------------------------------------- #
def _is_hit(operation: str, ret_pct: float) -> bool:
    """根据操作方向判断单笔是否命中."""
    if operation in _BULLISH_OPS:
        return ret_pct > 0
    if operation in _BEARISH_OPS:
        return ret_pct < 0
    return False


def _direction_is_actionable(operation: str) -> bool:
    """持有 / 观望 不计算 evidence（业务上无明确方向）."""
    return operation in _BULLISH_OPS or operation in _BEARISH_OPS


def compute_evidence_from_df(
    df: pd.DataFrame,
    operation: str,
    fingerprint: dict[str, float],
    *,
    n_days: int = 5,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    min_samples: int = MIN_SAMPLE_COUNT,
) -> HistoricalEvidence | None:
    """对已加载 DataFrame 计算 evidence（便于测试，无 IO）.

    :param df: 含 ``date / open / high / low / close / volume`` 的 daily df，
        按日期升序排列。
    :param operation: 当前 AI 给出的操作。
    :param fingerprint: 当前时刻的 fingerprint（见 :func:`build_fingerprint`）。
    :param n_days: T+N 的 N。
    :param lookback_days: 仅在最后 ``lookback_days`` 行内找同场景。
    :param min_samples: 样本数下限；少于此值返回 None。
    :returns: :class:`HistoricalEvidence` 或 None。
    """
    if not _direction_is_actionable(operation):
        return None
    if df is None or df.empty or len(df) < n_days + 25:
        return None
    if not fingerprint:
        return None

    feat = _compute_feature_frame(df).reset_index(drop=True)
    if len(feat) < n_days + 1:
        return None

    # 截取 lookback 窗口（最近 N 行），但要给 T+N 留出未来观察空间：
    # 最后 n_days 行没有 forward return，不能作为触发日。
    valid_end = len(feat) - n_days  # 不含此行后续不足 N 天
    if valid_end <= 0:
        return None
    start = max(0, valid_end - lookback_days)
    window = feat.iloc[start:valid_end].copy()

    if window.empty:
        return None

    # 模糊匹配 mask
    rsi_target = fingerprint["rsi14"]
    vr_target = fingerprint["vol_ratio"]
    bias_target = fingerprint["bias5"]
    align_target = fingerprint["ma_align"]

    mask = (
        window["rsi14"].between(rsi_target - RSI_TOLERANCE, rsi_target + RSI_TOLERANCE)
        & window["vol_ratio"].between(vr_target - VR_TOLERANCE, vr_target + VR_TOLERANCE)
        & window["bias5"].between(bias_target - BIAS_TOLERANCE, bias_target + BIAS_TOLERANCE)
        & (window["ma_align"] == align_target)
    )
    matched = window[mask]
    if len(matched) < min_samples:
        return None

    # 收益：T+N 收盘 vs 触发日收盘
    close_arr = feat["close"].to_numpy()
    matched_idx = matched.index.to_numpy()
    future_close = close_arr[matched_idx + n_days]
    trigger_close = close_arr[matched_idx]
    # 避开除 0
    valid = trigger_close > 0
    if not valid.any():
        return None
    rets = (future_close[valid] - trigger_close[valid]) / trigger_close[valid] * 100.0

    if len(rets) < min_samples:
        return None

    hits = sum(1 for r in rets if _is_hit(operation, float(r)))
    hit_rate = hits / len(rets)
    avg_ret = float(pd.Series(rets).mean())
    med_ret = float(pd.Series(rets).median())

    return HistoricalEvidence(
        operation=operation,  # type: ignore[arg-type]
        sample_count=len(rets),
        hit_rate=round(hit_rate, 4),
        avg_return_pct=round(avg_ret, 4),
        median_return_pct=round(med_ret, 4),
        n_days=n_days,
        horizon_label=f"T+{n_days}",
    )


def compute_evidence(
    code: str,
    operation: str,
    fingerprint: dict[str, float],
    *,
    n_days: int = 5,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    min_samples: int = MIN_SAMPLE_COUNT,
) -> HistoricalEvidence | None:
    """对该 ``code`` 在过去 ``lookback_days`` 中找同 fingerprint 场景，
    统计 T+N 收益。失败 / 样本不足 → None.
    """
    if not code or not code.isdigit() or len(code) != 6:
        return None
    if not _direction_is_actionable(operation):
        return None
    if not stock_data_exists(code):
        logger.debug("compute_evidence(%s): 无 daily 缓存", code)
        return None
    try:
        df = load_dataframe(get_stock_path(code))
    except Exception as exc:  # noqa: BLE001
        logger.warning("compute_evidence(%s) 读取 daily 失败: %s", code, exc)
        return None
    if "date" in df.columns:
        df = df.sort_values("date").reset_index(drop=True)
    return compute_evidence_from_df(
        df,
        operation,
        fingerprint,
        n_days=n_days,
        lookback_days=lookback_days,
        min_samples=min_samples,
    )


def build_fingerprint_from_code(code: str) -> dict[str, float] | None:
    """快捷方法：直接从 code 读 daily parquet 算 fingerprint."""
    if not code or not code.isdigit() or len(code) != 6:
        return None
    if not stock_data_exists(code):
        return None
    try:
        df = load_dataframe(get_stock_path(code))
    except Exception as exc:  # noqa: BLE001
        logger.warning("build_fingerprint_from_code(%s) 失败: %s", code, exc)
        return None
    if "date" in df.columns:
        df = df.sort_values("date").reset_index(drop=True)
    return build_fingerprint(df)


__all__ = [
    "HistoricalEvidence",
    "build_fingerprint",
    "build_fingerprint_from_code",
    "compute_evidence",
    "compute_evidence_from_df",
    "DEFAULT_LOOKBACK_DAYS",
    "MIN_SAMPLE_COUNT",
]
