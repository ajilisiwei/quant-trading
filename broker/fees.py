"""Sprint 18 P0-4 · A 股真实费率 + 滑点模型.

把 PaperBroker 从『仅固定佣金』升级到符合 A 股实际市场摩擦：

================  ==========================================
费用项            费率（默认）
================  ==========================================
佣金              0.025% （券商 5 元最低收费）双边
印花税            0.05%   仅卖方
过户费            0.001%  仅沪市，2025 起深市也已实施
滑点              0.5%    BUY 单边正向；SELL 单边负向（默认）
                  1.5%    ST 股
                  0.2%    沪深 300 蓝筹
================  ==========================================

设计原则：
1. ``FeeModel`` / ``SlippageModel`` 都用 frozen dataclass，可序列化、可 hash
2. 提供 ``v1_fee_model()`` / ``v2_fee_model()`` 工厂；老代码默认 v1（仅佣金）
3. ``fee_model_version`` 标记每条 trade 用的是哪一版费率，便于历史回测对照
4. 滑点用 ``random.uniform(0, slippage_pct)`` 的单边偏移：
   - BUY 价格往上飘（实际成交价高于 base_price）
   - SELL 价格往下飘
   单边模型符合 A 股『大单冲击 + 普通成交』的均值偏移特征
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Literal

# ---------------------------------------------------------------------- #
# 费用模型版本
# ---------------------------------------------------------------------- #
FEE_MODEL_V1 = 1  # 仅佣金（Sprint 17 之前的口径）
FEE_MODEL_V2 = 2  # 佣金 + 印花税（卖方）+ 过户费 + 5 元最低收费

Side = Literal["BUY", "SELL"]


# ---------------------------------------------------------------------- #
# Fee model
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class FeeBreakdown:
    """单笔成交的费用拆分."""

    commission: float        # 佣金（双边）
    stamp_tax: float         # 印花税（仅 SELL）
    transfer_fee: float      # 过户费（沪深均有）
    total: float             # 三项之和

    def as_dict(self) -> dict[str, float]:
        return {
            "commission": round(self.commission, 4),
            "stamp_tax": round(self.stamp_tax, 4),
            "transfer_fee": round(self.transfer_fee, 4),
            "total": round(self.total, 4),
        }


@dataclass(frozen=True)
class FeeModel:
    """A 股交易费率模型.

    :param commission_rate: 佣金率（如 0.00025 = 万 2.5）
    :param min_commission: 单笔最低佣金（A 股券商通常 5 元）
    :param stamp_tax_rate: 印花税率（仅 SELL；2023 年 8 月降至 0.05%）
    :param transfer_fee_rate: 过户费率（沪市 0.001%；深市 2025 起跟进）
    :param version: 模型版本，写入 trade.fee_model_version
    """

    commission_rate: float = 0.00025
    min_commission: float = 5.0
    stamp_tax_rate: float = 0.0005     # 0.05%
    transfer_fee_rate: float = 0.00001  # 0.001%
    version: int = FEE_MODEL_V2

    def __post_init__(self) -> None:
        if self.commission_rate < 0 or self.commission_rate > 0.05:
            raise ValueError(
                f"commission_rate 越界（应在 0~5%）: {self.commission_rate}"
            )
        if self.min_commission < 0:
            raise ValueError(f"min_commission 不能为负: {self.min_commission}")
        if self.stamp_tax_rate < 0 or self.stamp_tax_rate > 0.01:
            raise ValueError(
                f"stamp_tax_rate 越界（应在 0~1%）: {self.stamp_tax_rate}"
            )
        if self.transfer_fee_rate < 0 or self.transfer_fee_rate > 0.001:
            raise ValueError(
                f"transfer_fee_rate 越界: {self.transfer_fee_rate}"
            )

    def compute(self, side: Side, gross: float) -> FeeBreakdown:
        """根据成交金额（gross = price × qty）计算费用拆分.

        - BUY: 仅佣金 + 过户费
        - SELL: 佣金 + 过户费 + 印花税
        """
        if gross < 0:
            raise ValueError(f"gross 不能为负: {gross}")
        commission = max(gross * self.commission_rate, self.min_commission)
        transfer_fee = gross * self.transfer_fee_rate
        stamp_tax = gross * self.stamp_tax_rate if side == "SELL" else 0.0
        total = commission + stamp_tax + transfer_fee
        return FeeBreakdown(
            commission=commission,
            stamp_tax=stamp_tax,
            transfer_fee=transfer_fee,
            total=total,
        )


# ---------------------------------------------------------------------- #
# 工厂
# ---------------------------------------------------------------------- #
def v1_fee_model(commission_rate: float = 0.00025) -> FeeModel:
    """Sprint 17 之前的口径：仅佣金，无最低 / 无印花税 / 无过户费.

    用于回测 / 对比 baseline；新 broker 默认 v2."""
    return FeeModel(
        commission_rate=commission_rate,
        min_commission=0.0,
        stamp_tax_rate=0.0,
        transfer_fee_rate=0.0,
        version=FEE_MODEL_V1,
    )


def v2_fee_model() -> FeeModel:
    """A 股 2025 实际口径（默认值）."""
    return FeeModel()  # 全部默认参数


# ---------------------------------------------------------------------- #
# 滑点模型
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class SlippageModel:
    """单边滑点模型.

    BUY 时实际成交价 = base_price * (1 + uniform(0, pct))
    SELL 时实际成交价 = base_price * (1 - uniform(0, pct))

    pct 取决于股票类型：
    - 蓝筹股（沪深 300 / 上证 50）：``blue_chip_pct``，流动性好
    - ST 股 / 退市风险：``st_pct``，流动性差，跳价大
    - 普通股：``default_pct``
    """

    default_pct: float = 0.005      # 0.5%
    st_pct: float = 0.015            # 1.5%（ST/*ST/退市预警）
    blue_chip_pct: float = 0.002     # 0.2%（沪深 300）
    seed: int | None = None          # 测试可注入；线上 None=非确定性
    blue_chip_codes: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        for name, v in (
            ("default_pct", self.default_pct),
            ("st_pct", self.st_pct),
            ("blue_chip_pct", self.blue_chip_pct),
        ):
            if v < 0 or v > 0.05:
                raise ValueError(f"{name} 越界（应在 0~5%）: {v}")

    def _pct_for(self, code: str, name: str = "") -> float:
        n = (name or "").upper()
        if "ST" in n or "*ST" in n:
            return self.st_pct
        if code in self.blue_chip_codes:
            return self.blue_chip_pct
        return self.default_pct

    def fill_price(
        self,
        code: str,
        side: Side,
        base_price: float,
        *,
        name: str = "",
        rng: random.Random | None = None,
    ) -> float:
        """返回考虑滑点后的实际成交价 + 把 drift_pct 透出供 caller 落库."""
        if base_price <= 0:
            raise ValueError(f"base_price 必须为正: {base_price}")
        pct = self._pct_for(code, name)
        if pct <= 0:
            return base_price
        r = rng or (random.Random(self.seed) if self.seed is not None else random)
        drift = r.uniform(0, pct)
        if side == "BUY":
            return base_price * (1 + drift)
        return base_price * (1 - drift)

    def fill_price_with_pct(
        self,
        code: str,
        side: Side,
        base_price: float,
        *,
        name: str = "",
        rng: random.Random | None = None,
    ) -> tuple[float, float]:
        """同 ``fill_price``，但同时返回 ``(filled, drift_pct)``，便于落库.

        drift_pct: BUY 为正、SELL 为负。
        """
        if base_price <= 0:
            raise ValueError(f"base_price 必须为正: {base_price}")
        pct = self._pct_for(code, name)
        if pct <= 0:
            return base_price, 0.0
        r = rng or (random.Random(self.seed) if self.seed is not None else random)
        drift = r.uniform(0, pct)
        if side == "BUY":
            return base_price * (1 + drift), drift
        return base_price * (1 - drift), -drift


# ---------------------------------------------------------------------- #
# 默认值
# ---------------------------------------------------------------------- #
def default_fee_model() -> FeeModel:
    """生产环境默认 = v2."""
    return v2_fee_model()


def default_slippage_model() -> SlippageModel:
    """生产环境默认滑点（不带 seed，每次成交独立随机）."""
    return SlippageModel()


__all__ = [
    "FEE_MODEL_V1",
    "FEE_MODEL_V2",
    "Side",
    "FeeBreakdown",
    "FeeModel",
    "SlippageModel",
    "v1_fee_model",
    "v2_fee_model",
    "default_fee_model",
    "default_slippage_model",
]
