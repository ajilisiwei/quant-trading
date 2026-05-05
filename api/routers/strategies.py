"""``/api/strategies`` —— 已注册策略元信息（用于动态生成参数表单）.

返回内容由两部分合并：

1. 静态内置策略（``_STRATEGIES`` 5 条）—— 这一文件维护
2. 已 promote 的 AI 策略（``llm.strategy.store``，promoted=True 的最新版本）
   每个 promote 的 DSL 暴露 ``params`` 字段（不暴露 entry/exit 结构，
   因为前端表单不去编辑 DSL 树，只调参数 + 跑回测）。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends

from api.auth import require_token
from api.envelope import Envelope, success

logger = logging.getLogger(__name__)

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
        "kind": "static",
        "description": "金叉买入，死叉卖出。仅做多。趋势跟踪经典策略，适合中长线持有.",
        "scan_kinds": ["eod"],
        "params": [
            {"name": "fast", "type": "int", "default": 5, "min": 2, "max": 60, "label": "快线周期"},
            {"name": "slow", "type": "int", "default": 20, "min": 5, "max": 120, "label": "慢线周期"},
            {"name": "stake", "type": "int", "default": 100, "min": 100, "step": 100, "label": "每笔股数"},
        ],
    },
    {
        "id": "mean_reversion",
        "name": "MeanReversion 布林带",
        "kind": "static",
        "description": "触及布林带下轨买入，回到中/上轨卖出。震荡市偏好.",
        "scan_kinds": ["eod"],
        "params": [
            {"name": "period", "type": "int", "default": 20, "min": 5, "max": 60, "label": "布林带周期"},
            {"name": "devfactor", "type": "float", "default": 2.0, "min": 0.5, "max": 4.0, "step": 0.1, "label": "标准差倍数"},
            {"name": "stake", "type": "int", "default": 100, "min": 100, "step": 100, "label": "每笔股数"},
        ],
    },
    {
        "id": "rsi_reversal",
        "name": "RsiReversal 超买超卖",
        "kind": "static",
        "description": "RSI 跌破 oversold 买入，涨破 overbought 卖出。震荡市表现较好.",
        "scan_kinds": ["eod"],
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
        "kind": "static",
        "description": "MACD 上穿 signal 时买入（可选限定 MACD<0），下穿时卖出。趋势市偏好.",
        "scan_kinds": ["eod"],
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
        "kind": "static",
        "description": "收盘创 N 日新高时突破买入，跌破 M 日新低时止盈/止损。Turtle 经典思路.",
        "scan_kinds": ["eod"],
        "params": [
            {"name": "entry_period", "type": "int", "default": 20, "min": 5, "max": 60, "label": "入场窗口（日新高）"},
            {"name": "exit_period", "type": "int", "default": 10, "min": 3, "max": 30, "label": "出场窗口（日新低）"},
            {"name": "stake", "type": "int", "default": 100, "min": 100, "step": 100, "label": "每笔股数"},
        ],
    },
]


def _list_promoted_dsl_strategies() -> list[dict[str, Any]]:
    """把已 promote 的 AI 策略转成与 ``_STRATEGIES`` 相同的形状.

    DSL 的 ``params`` 是 ``{name: float|int}``；可选的 ``param_meta`` 提供
    每个参数的中文 label / description / unit / min / max。两者都给前端
    表单消费 —— 漏配的字段用 key 名兜底，不影响渲染. 永不抛.
    """

    try:
        from llm.strategy.store import get_strategy_store

        items: list[dict[str, Any]] = []
        for s in get_strategy_store().list(latest_per_name=True):
            if not s.promoted:
                continue
            params_dict = s.dsl.get("params") or {}
            meta_dict: dict[str, dict[str, Any]] = s.dsl.get("param_meta") or {}
            params: list[dict[str, Any]] = []
            for k, v in params_dict.items():
                meta = meta_dict.get(k) or {}
                params.append(
                    {
                        "name": k,
                        "type": "float" if isinstance(v, float) else "int",
                        "default": v,
                        "label": meta.get("label") or k,
                        "description": meta.get("description") or "",
                        "unit": meta.get("unit") or "",
                        "min": meta.get("min"),
                        "max": meta.get("max"),
                        "step": meta.get("step"),
                        "advanced": bool(meta.get("advanced", False)),
                    }
                )
            items.append(
                {
                    "id": s.runtime_id(),  # ``dsl_<id>``
                    "name": f"AI · {s.name} v{s.version}",
                    "kind": "ai",
                    "description": s.explanation or s.description or "AI 生成策略",
                    "scan_kinds": ["intraday"],
                    "promoted": True,
                    "version": s.version,
                    "raw_id": s.id,
                    "raw_name": s.name,
                    "params": params,
                    # 适用标的白名单（None / 空 = 无限制）
                    "applicable_codes": s.dsl.get("applicable_codes") or None,
                }
            )
        return items
    except Exception as exc:  # noqa: BLE001
        logger.warning("加载 promoted DSL 策略失败: %s", exc)
        return []


@router.get("", response_model=Envelope, summary="可用策略列表（含 AI 策略）")
def list_strategies() -> Envelope:
    items = list(_STRATEGIES) + _list_promoted_dsl_strategies()
    return success({"items": items, "total": len(items)})
