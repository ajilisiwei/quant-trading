"""A 股交易规则纯函数库.

板块判定 + 涨跌停幅度计算的纯函数实现，无任何 IO / 全局状态依赖，
便于在 broker / EOD pipeline / 回测引擎里复用。

判定规则（与 §4.3.4 对齐）:

- ST / *ST：股票名称含 "ST" 或 "*ST" → ±5%
- 科创板（688xxx / 689xxx）：注册制，±20%
- 创业板（300xxx / 301xxx）：注册制改革后，±20%
- 主板及其他：±10%

板块代码前缀（用于过户费判定）:

- 沪市：60xxxx / 68xxxx / 90xxxx
- 深市：00xxxx / 30xxxx
"""

from __future__ import annotations

import logging
import math

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 默认涨跌幅（外部可通过参数覆盖，模块内不直接硬编码到分支里）
# ---------------------------------------------------------------------- #
DEFAULT_LIMIT_PCT_MAIN: float = 0.10
"""主板默认涨跌幅 ±10%."""

DEFAULT_LIMIT_PCT_GROWTH: float = 0.20
"""创业板 / 科创板默认涨跌幅 ±20%."""

DEFAULT_LIMIT_PCT_ST: float = 0.05
"""ST 股默认涨跌幅 ±5%."""

# 沪市前缀（含 60 主板 / 68 科创板 / 90 B 股）
SH_PREFIXES: tuple[str, ...] = ("60", "68", "90")

# 深市前缀（含 00 主板 + 中小板 / 30 创业板）
SZ_PREFIXES: tuple[str, ...] = ("00", "30")

# 创业板 / 科创板前缀（用于 ±20%）
GROWTH_PREFIXES: tuple[str, ...] = ("300", "301", "688", "689")


def _normalize_code(code: str) -> str:
    """裁剪空白；不区分大小写下游会拷贝."""
    return (code or "").strip()


def _normalize_name(name: str) -> str:
    """股票简称归一化：仅去空白；ST 判定大小写不敏感."""
    return (name or "").strip()


def is_st_stock(name: str) -> bool:
    """通过股票简称判定是否为 ST / *ST.

    简称包含 "ST" 或 "*ST" 子串即视为 ST（大小写不敏感）。
    """
    upper = _normalize_name(name).upper()
    return "ST" in upper


def is_sh_stock(code: str) -> bool:
    """是否沪市股票（用于过户费）."""
    return _normalize_code(code).startswith(SH_PREFIXES)


def is_sz_stock(code: str) -> bool:
    """是否深市股票."""
    return _normalize_code(code).startswith(SZ_PREFIXES)


def is_growth_board(code: str) -> bool:
    """是否创业板 / 科创板（±20%）."""
    return _normalize_code(code).startswith(GROWTH_PREFIXES)


def ashare_limit_pct(
    code: str,
    name: str = "",
    *,
    main_pct: float = DEFAULT_LIMIT_PCT_MAIN,
    growth_pct: float = DEFAULT_LIMIT_PCT_GROWTH,
    st_pct: float = DEFAULT_LIMIT_PCT_ST,
) -> float:
    """根据股票代码 + 简称判定涨跌幅限制百分比.

    判定优先级（高到低）:

    1. ST / *ST → ``st_pct``（默认 0.05）
    2. 创业板 / 科创板 → ``growth_pct``（默认 0.20）
    3. 其他（含主板 / B 股 / 北交所未细分） → ``main_pct``（默认 0.10）

    :param code: 6 位股票代码（前缀决定板块）
    :param name: 股票简称；含 "ST" 即按 ST 处理
    :return: 单边涨跌幅（如 0.10 表示 ±10%）
    """
    if is_st_stock(name):
        return st_pct
    if is_growth_board(code):
        return growth_pct
    return main_pct


def compute_limit_prices(
    prev_close: float,
    code: str,
    name: str = "",
    *,
    main_pct: float = DEFAULT_LIMIT_PCT_MAIN,
    growth_pct: float = DEFAULT_LIMIT_PCT_GROWTH,
    st_pct: float = DEFAULT_LIMIT_PCT_ST,
) -> tuple[float, float]:
    """根据前收 + 板块计算 (跌停价, 涨停价)，均按 0.01 元 4 舍 5 入.

    :param prev_close: 前一交易日收盘价；必须 > 0
    :return: ``(lower_limit, upper_limit)``
    :raises ValueError: ``prev_close`` 非正或 NaN
    """
    if prev_close is None or not math.isfinite(prev_close) or prev_close <= 0:
        raise ValueError(f"prev_close 必须为正且有限: {prev_close!r}")

    pct = ashare_limit_pct(
        code,
        name,
        main_pct=main_pct,
        growth_pct=growth_pct,
        st_pct=st_pct,
    )
    upper = round(prev_close * (1 + pct), 2)
    lower = round(prev_close * (1 - pct), 2)
    return (lower, upper)


__all__ = [
    "DEFAULT_LIMIT_PCT_MAIN",
    "DEFAULT_LIMIT_PCT_GROWTH",
    "DEFAULT_LIMIT_PCT_ST",
    "SH_PREFIXES",
    "SZ_PREFIXES",
    "GROWTH_PREFIXES",
    "ashare_limit_pct",
    "compute_limit_prices",
    "is_growth_board",
    "is_sh_stock",
    "is_st_stock",
    "is_sz_stock",
]
