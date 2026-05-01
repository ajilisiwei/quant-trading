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
    {
        "id": "rsi_reversal",
        "name": "RsiReversal 超买超卖",
        "description": "RSI 跌破 oversold 买入，涨破 overbought 卖出。震荡市表现较好。",
        "params": [
            {"name": "period", "type": "int", "default": 14, "min": 5, "max": 30, "label": "RSI 周期"},
            {"name": "oversold", "type": "float", "default": 30.0, "min": 10.0, "max": 40.0, "step": 1.0, "label": "超卖阈值"},
            {"name": "overbought", "type": "float", "default": 70.0, "min": 60.0, "max": 90.0, "step": 1.0, "label": "超买阈值"},
            {"name": "stake", "type": "int", "default": 100, "min": 100, "step": 100, "label": "每笔股数"},
        ],
    },
    {
        "id": "macd",
        "name": "MACD 双线",
        "description": "MACD 上穿 signal 时买入（可选限定 MACD<0），下穿时卖出。趋势市偏好。",
        "params": [
            {"name": "fast", "type": "int", "default": 12, "min": 3, "max": 30, "label": "快速 EMA"},
            {"name": "slow", "type": "int", "default": 26, "min": 10, "max": 60, "label": "慢速 EMA"},
            {"name": "signal", "type": "int", "default": 9, "min": 3, "max": 20, "label": "signal 周期"},
            {"name": "stake", "type": "int", "default": 100, "min": 100, "step": 100, "label": "每笔股数"},
        ],
    },
    {
        "id": "donchian",
        "name": "唐奇安通道突破",
        "description": "收盘创 N 日新高时突破买入，跌破 M 日新低时止盈/止损。Turtle 经典思路。",
        "params": [
            {"name": "entry_period", "type": "int", "default": 20, "min": 5, "max": 60, "label": "入场窗口（日新高）"},
            {"name": "exit_period", "type": "int", "default": 10, "min": 3, "max": 30, "label": "出场窗口（日新低）"},
            {"name": "stake", "type": "int", "default": 100, "min": 100, "step": 100, "label": "每笔股数"},
        ],
    },
]


@router.get("", response_model=Envelope, summary="可用策略列表")
def list_strategies() -> Envelope:
    return success({"items": _STRATEGIES, "total": len(_STRATEGIES)})
