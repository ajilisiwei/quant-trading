"""A 股费用模型（佣金 / 印花税 / 过户费）.

费率默认值参考 2023 年后散户主流标准:

- 佣金：双边万 2.5（0.025%），最低 5 元
- 印花税：仅卖出，0.05%
- 过户费：仅沪市双边，0.001%

所有费率均为构造期参数，便于在不同场景下调整（如测算最低费率券商、
ETF 0 佣金等）。
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import TypedDict

from data.ashare_rules import is_sh_stock

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 常量（仅用于校验）
# ---------------------------------------------------------------------- #
VALID_SIDES: frozenset[str] = frozenset({"BUY", "SELL"})


class FeeBreakdown(TypedDict):
    """``compute_fees`` 返回的费用拆分."""

    commission: float
    stamp_duty: float
    transfer_fee: float
    total: float


@dataclass(frozen=True)
class FeeModel:
    """A 股费用模型参数（不可变值对象）.

    :param commission_rate: 佣金费率，双边均收，默认万 2.5
    :param stamp_duty_rate: 印花税率，仅卖出，默认 0.05%
    :param transfer_fee_rate: 过户费率，仅沪市双边，默认 0.001%
    :param min_commission: 单笔最低佣金（默认 5 元）
    """

    commission_rate: float = 2.5e-4
    stamp_duty_rate: float = 5e-4
    transfer_fee_rate: float = 1e-5
    min_commission: float = 5.0

    def __post_init__(self) -> None:
        for name, val in (
            ("commission_rate", self.commission_rate),
            ("stamp_duty_rate", self.stamp_duty_rate),
            ("transfer_fee_rate", self.transfer_fee_rate),
            ("min_commission", self.min_commission),
        ):
            if val < 0 or not math.isfinite(val):
                raise ValueError(f"{name} 必须为非负有限值: {val!r}")
            if name.endswith("_rate") and val > 1:
                raise ValueError(f"{name} 必须 ≤ 1: {val!r}")


DEFAULT_FEE_MODEL: FeeModel = FeeModel()


def _normalize_side(side: str) -> str:
    side_norm = (side or "").upper().strip()
    if side_norm not in VALID_SIDES:
        raise ValueError(f"未知 side: {side!r}（必须为 BUY / SELL）")
    return side_norm


def _validate_amount(price: float, qty: float) -> float:
    if price is None or not math.isfinite(price) or price <= 0:
        raise ValueError(f"price 必须为正且有限: {price!r}")
    if qty is None or not math.isfinite(qty) or qty <= 0:
        raise ValueError(f"qty 必须为正且有限: {qty!r}")
    return float(price) * float(qty)


def compute_fees(
    side: str,
    code: str,
    price: float,
    qty: float,
    model: FeeModel = DEFAULT_FEE_MODEL,
) -> FeeBreakdown:
    """计算单笔成交的全部 A 股费用.

    费用规则:

    - 佣金：双边均收 = ``gross × commission_rate``，向上提到 ``min_commission``
    - 印花税：仅 SELL = ``gross × stamp_duty_rate``
    - 过户费：仅沪市（含科创板 68xxxx）双边 = ``gross × transfer_fee_rate``

    :param side: ``BUY`` / ``SELL``
    :param code: 6 位股票代码（用于沪市判定）
    :param price: 成交价（>0）
    :param qty: 成交数量（>0）
    :param model: 费用模型，默认全局 :data:`DEFAULT_FEE_MODEL`
    :return: ``{"commission", "stamp_duty", "transfer_fee", "total"}``
    """
    side_norm = _normalize_side(side)
    gross = _validate_amount(price, qty)

    commission = max(gross * model.commission_rate, model.min_commission)
    stamp_duty = gross * model.stamp_duty_rate if side_norm == "SELL" else 0.0
    transfer_fee = gross * model.transfer_fee_rate if is_sh_stock(code) else 0.0
    total = commission + stamp_duty + transfer_fee

    return FeeBreakdown(
        commission=commission,
        stamp_duty=stamp_duty,
        transfer_fee=transfer_fee,
        total=total,
    )


def total_fee(
    side: str,
    code: str,
    price: float,
    qty: float,
    model: FeeModel = DEFAULT_FEE_MODEL,
) -> float:
    """:func:`compute_fees` 的快捷封装，仅返回 total."""
    return compute_fees(side, code, price, qty, model)["total"]


__all__ = [
    "DEFAULT_FEE_MODEL",
    "FeeBreakdown",
    "FeeModel",
    "compute_fees",
    "total_fee",
]
