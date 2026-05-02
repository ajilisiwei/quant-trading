"""单笔流动性约束（§4.3.3 第 3 步）.

为避免回测/模拟做出"在真实盘面无法成交"的天量订单，对每笔订单按
"5 日平均成交额 × ``liquidity_pct``"裁剪上限，并向下取整到 100 股一手。

纯函数模块——不读 db、不读行情，仅做数学/向下取整。调用方负责把
5 日均额传进来。
"""

from __future__ import annotations

import logging
import math

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 默认参数（外部可覆盖，模块内不硬编码到分支里）
# ---------------------------------------------------------------------- #
DEFAULT_LIQUIDITY_PCT: float = 0.01
"""单笔订单可占用的 5 日均额比例，默认 1%."""

LOT_SIZE: int = 100
"""A 股 1 手 = 100 股."""

# 截断原因常量
REASON_OK: str = "ok"
REASON_TRUNCATED: str = "liquidity_truncated"
REASON_TOO_LOW: str = "liquidity_too_low"


def _floor_to_lot(qty: float, lot_size: int = LOT_SIZE) -> int:
    """向下取整到 ``lot_size`` 整数倍。"""
    if qty <= 0 or not math.isfinite(qty):
        return 0
    return int(qty // lot_size) * lot_size


def compute_max_qty(
    code: str,
    target_price: float,
    avg_5d_amount: float,
    liquidity_pct: float = DEFAULT_LIQUIDITY_PCT,
    *,
    lot_size: int = LOT_SIZE,
) -> int:
    """计算单笔订单允许的最大数量（向下取整到整手）.

    公式:

        max_amount = avg_5d_amount × liquidity_pct
        max_qty    = floor(max_amount / target_price / lot_size) × lot_size

    :param code: 股票代码（保留位，便于将来按板块差异化）
    :param target_price: 预期成交价（一般用 T+1 开盘价 / 当前价）
    :param avg_5d_amount: 该股前 5 个交易日平均成交额（单位：元）
    :param liquidity_pct: 占用比例，默认 1%
    :return: ≥ 0 的整数股数（必为 ``lot_size`` 的整数倍）
    """
    del code  # 暂时不区分板块，保留入参以便扩展
    if target_price is None or not math.isfinite(target_price) or target_price <= 0:
        raise ValueError(f"target_price 必须为正且有限: {target_price!r}")
    if avg_5d_amount is None or not math.isfinite(avg_5d_amount) or avg_5d_amount < 0:
        raise ValueError(f"avg_5d_amount 必须为非负且有限: {avg_5d_amount!r}")
    if liquidity_pct < 0 or not math.isfinite(liquidity_pct):
        raise ValueError(f"liquidity_pct 必须为非负且有限: {liquidity_pct!r}")
    if lot_size <= 0:
        raise ValueError(f"lot_size 必须为正: {lot_size!r}")

    max_amount = avg_5d_amount * liquidity_pct
    max_shares_raw = max_amount / target_price
    return _floor_to_lot(max_shares_raw, lot_size)


def truncate_qty(
    requested_qty: int,
    max_qty: int,
    *,
    lot_size: int = LOT_SIZE,
) -> tuple[int, str]:
    """按流动性上限裁剪订单数量，返回 ``(实际数量, 原因)``.

    规则:

    - ``max_qty < lot_size`` → 返回 ``(0, "liquidity_too_low")``
    - ``requested_qty <= max_qty`` → 返回 ``(requested_qty, "ok")``
    - 否则 → 返回 ``(max_qty, "liquidity_truncated")``

    :param requested_qty: 策略原始下单数量（应是 ``lot_size`` 的倍数）
    :param max_qty: :func:`compute_max_qty` 计算出的上限
    :return: ``(actual_qty, reason)``，actual 始终为 ``lot_size`` 的倍数
    """
    if requested_qty < 0:
        raise ValueError(f"requested_qty 不能为负: {requested_qty!r}")
    if max_qty < 0:
        raise ValueError(f"max_qty 不能为负: {max_qty!r}")
    if lot_size <= 0:
        raise ValueError(f"lot_size 必须为正: {lot_size!r}")

    if max_qty < lot_size:
        return (0, REASON_TOO_LOW)
    if requested_qty <= max_qty:
        return (requested_qty, REASON_OK)
    # 裁剪到 max_qty（已向下取整为整手）
    return (max_qty, REASON_TRUNCATED)


__all__ = [
    "DEFAULT_LIQUIDITY_PCT",
    "LOT_SIZE",
    "REASON_OK",
    "REASON_TOO_LOW",
    "REASON_TRUNCATED",
    "compute_max_qty",
    "truncate_qty",
]
