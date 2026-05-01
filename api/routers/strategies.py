"""``/api/strategies`` —— 已注册策略元信息（用于动态生成参数表单）."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from api.auth import require_token
from api.envelope import Envelope, success

router = APIRouter(
    prefix="/api/strategies",
    tags=["backtest"],
    dependencies=[Depends(require_token)],
)


# 静态注册表（与 strategies/ 模块字段对齐；新增策略时在此扩展）
_STRATEGIES = [
    {
        "id": "sma_cross",
        "name": "SmaCross 双均线",
        "description": "金叉买入，死叉卖出。仅做多。",
        "params": [
            {"name": "fast", "type": "int", "default": 5, "min": 2, "max": 60, "label": "快线周期"},
            {"name": "slow", "type": "int", "default": 20, "min": 5, "max": 120, "label": "慢线周期"},
            {"name": "stake", "type": "int", "default": 100, "min": 100, "step": 100, "label": "每笔股数"},
        ],
    },
    {
        "id": "mean_reversion",
        "name": "MeanReversion 布林带",
        "description": "触及下轨买入，回到中/上轨卖出。",
        "params": [
            {"name": "period", "type": "int", "default": 20, "min": 5, "max": 60, "label": "布林带周期"},
            {"name": "devfactor", "type": "float", "default": 2.0, "min": 0.5, "max": 4.0, "step": 0.1, "label": "标准差倍数"},
            {"name": "stake", "type": "int", "default": 100, "min": 100, "step": 100, "label": "每笔股数"},
        ],
    },
]


@router.get("", response_model=Envelope, summary="可用策略列表")
def list_strategies() -> Envelope:
    return success({"items": _STRATEGIES, "total": len(_STRATEGIES)})
