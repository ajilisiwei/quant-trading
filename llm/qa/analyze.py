"""个股结构化 AI 分析（Tier 1）.

不同于 ``llm/qa/agent.py`` 的『多轮工具调用 + 自由文本』，本模块采用：

1. 后端 prefetch 上下文（K 线 + 多因子评分 + 新闻），不让 LLM 自己调工具
2. 拼一段强约束 system prompt（含 JSON Schema）
3. 调 ``provider.chat(json_schema=...)`` 一次性出完整报告
4. Pydantic 校验 → 失败重试 1 次

输出 schema 见 :class:`StockAnalysis`，对齐截图所示『决策仪表盘』形态：
- key_insight 一句话核心结论
- sentiment_score 0-100 + label
- operation / trend
- sniper_points 4 价位（理想买入 / 二次买入 / 止损 / 止盈）
- risk_alerts / positive_catalysts 列表
- technical_summary / chips_health 文本
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from llm.provider.base import LLMProvider, Message, ProviderError
from llm.provider.factory import get_provider
from llm.qa.analyze_backtest import (
    HistoricalEvidence,
    build_fingerprint_from_code,
    compute_evidence,
)
from llm.tools.handlers import get_kline, get_stock_news, score_stock

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# Schema
# ---------------------------------------------------------------------- #
class SniperPoints(BaseModel):
    """4 个具体价位 —— 对齐截图『狙击点位』."""

    ideal_buy: float = Field(..., description="理想买入价（最优入场点）")
    ideal_buy_note: str = Field("", description="计算依据，如『前期低点支撑』")
    secondary_buy: float = Field(..., description="次优买入价（突破回踩点）")
    secondary_buy_note: str = Field("", description="计算依据，如『MA5 回踩确认』")
    stop_loss: float = Field(..., description="止损价位")
    stop_loss_note: str = Field("", description="计算依据")
    take_profit: float = Field(..., description="止盈目标价")
    take_profit_note: str = Field("", description="计算依据，如『MA20 阻力位』")


class StockAnalysis(BaseModel):
    """结构化分析报告 —— 一次 LLM 调用产出全部字段."""

    code: str
    name: str
    as_of: str = Field(..., description="基于哪一日数据，YYYY-MM-DD")
    last_close: float = Field(..., description="最近收盘价")

    # Headline
    key_insight: str = Field(
        ..., min_length=20, max_length=400,
        description="一句话核心结论（30~150 字）",
    )

    # 情绪 / 操作 / 趋势
    sentiment_score: int = Field(..., ge=0, le=100, description="0-100 综合情绪")
    sentiment_label: Literal["极度恐惧", "恐惧", "中性", "贪婪", "极度贪婪"]
    operation: Literal["买入", "加仓", "持有", "观望", "减仓", "卖出"]
    trend: Literal["看多", "震荡偏多", "震荡", "震荡偏空", "看空"]

    # 狙击点位
    sniper_points: SniperPoints

    # 风险 / 利好（列表，每项一句话）
    risk_alerts: list[str] = Field(default_factory=list, max_length=6)
    positive_catalysts: list[str] = Field(default_factory=list, max_length=6)

    # 技术 / 筹码 / 资金
    technical_summary: str = Field(..., min_length=20, max_length=600)
    chips_health: str = Field("", max_length=300)

    # 历史同场景命中率（M3 核心差异化）— None 表示样本不足或数据缺失
    historical_evidence: HistoricalEvidence | None = None

    # 元信息
    provider: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_yuan: float = 0.0


# ---------------------------------------------------------------------- #
# Prompt
# ---------------------------------------------------------------------- #
_SCHEMA_HINT = json.dumps(
    StockAnalysis.model_json_schema(), ensure_ascii=False, indent=0,
)

_SYSTEM_PROMPT = (
    "你是 A 股趋势交易分析助手，输出严格 JSON，禁止任何额外文字。\n\n"
    "## 评分标准（sentiment_score 0-100）\n\n"
    "- 80-100 强烈看多：均线多头排列 + RSI 健康 + 量价齐升 + 利好催化\n"
    "- 60-79  看多：多头排列或趋势好转 + 乖离率 < 5%\n"
    "- 40-59  中性：均线缠绕 / 乖离率过大 / 有风险事件\n"
    "- 20-39  看空：空头排列 + 跌破 MA20 + 放量下跌\n"
    "- 0-19   极度看空：技术面恶化 + 重大利空\n\n"
    "sentiment_label 必须与分数对应：\n"
    "0-19 极度恐惧 / 20-39 恐惧 / 40-59 中性 / 60-79 贪婪 / 80-100 极度贪婪\n\n"
    "## 狙击点位计算原则\n\n"
    "- ideal_buy：当前关键支撑位（MA5/MA10/MA20、前低、整数关口），优先最近的强支撑\n"
    "- secondary_buy：突破后回踩确认位（通常比 ideal_buy 略高一档）\n"
    "- stop_loss：跌破后趋势确认走坏的价位（通常 MA20 下方或前低 -X%）\n"
    "- take_profit：上方第一目标位（前高 / MA60 阻力 / 整数关口）\n\n"
    "每个价位必须填 *_note 解释。**严禁**给出超出近期波动 30% 的极端值。\n\n"
    "## 输出要求\n\n"
    "必须输出符合以下 JSON Schema 的对象（不要 wrap markdown，不要解释）：\n\n"
    f"{_SCHEMA_HINT}\n"
)


def _format_user_prompt(
    code: str, name: str, kline: dict[str, Any], score: dict[str, Any],
    news: dict[str, Any],
) -> str:
    """把 prefetch 数据塞进一段紧凑的上下文."""
    last_items = (kline.get("items") or [])[-30:]
    items_brief = [
        {
            "d": it["date"], "o": it["open"], "h": it["high"], "l": it["low"],
            "c": it["close"], "v": it.get("volume", 0),
        }
        for it in last_items
    ]
    score_brief = {
        "score": score.get("score"),
        "signal": score.get("signal"),
        "last_close": score.get("last_close"),
        "last_date": score.get("last_date"),
        "sub_scores": score.get("sub_scores"),
        "reasons": score.get("reasons"),
        "risks": score.get("risks"),
    }
    news_brief = [
        {
            "title": n.get("title", ""),
            "publish_at": n.get("publish_at", ""),
            "summary": (n.get("summary") or "")[:120],
        }
        for n in (news.get("items") or [])[:8]
    ]

    payload = {
        "stock": {"code": code, "name": name},
        "score": score_brief,
        "kline_recent": items_brief,
        "news_recent": news_brief,
    }
    return (
        f"请基于以下数据为 {name}({code}) 生成结构化分析报告：\n\n"
        f"```json\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n```"
    )


# ---------------------------------------------------------------------- #
# 主函数
# ---------------------------------------------------------------------- #
@dataclass
class _PrefetchedContext:
    name: str
    last_close: float
    as_of: str
    kline: dict[str, Any]
    score: dict[str, Any]
    news: dict[str, Any]
    fingerprint: dict[str, float] | None = None


def _prefetch(code: str) -> _PrefetchedContext:
    """同步串行 fetch（30 日 K 线 + 评分 + 7 日新闻）."""
    score = score_stock({"code": code})
    if "error" in score:
        raise ValueError(f"score_stock 失败：{score.get('error')}")

    kline = get_kline({"code": code, "days": 30})
    news = get_stock_news({"code": code, "days": 7, "limit": 8})

    # 优先 score / news 返回；都没有时查 data.stock_names 全 A 名册（24h cache）；
    # 仍未命中才退化为 code 自身。
    name = score.get("name") or news.get("name")
    if not name or name == code:
        try:
            from data.stock_names import get_name as _resolve_name

            resolved = _resolve_name(code)
            if resolved:
                name = resolved
        except Exception as exc:  # noqa: BLE001
            logger.warning("stock_names.get_name(%s) 失败: %s", code, exc)
    if not name:
        name = code
    last_close_raw = score.get("last_close")
    if last_close_raw is None or float(last_close_raw) <= 0:
        raise ValueError(
            f"score_stock 未返回有效 last_close（{last_close_raw!r}），无法生成分析"
        )
    last_close = float(last_close_raw)

    as_of = score.get("last_date") or ""
    if not as_of:
        raise ValueError("score_stock 未返回有效 last_date，无法生成分析")

    # 计算当下 fingerprint（用于后续历史同场景匹配）。失败兜底 None。
    try:
        fingerprint = build_fingerprint_from_code(code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("build_fingerprint_from_code(%s) 失败: %s", code, exc)
        fingerprint = None

    return _PrefetchedContext(
        name=name, last_close=last_close, as_of=as_of,
        kline=kline, score=score, news=news,
        fingerprint=fingerprint,
    )


def analyze_stock(
    code: str,
    *,
    provider: LLMProvider | None = None,
    max_retries: int = 1,
) -> StockAnalysis:
    """分析单只股票，返回 :class:`StockAnalysis`.

    :raises ValueError: 数据预取失败（无效 code / 数据缺失）
    :raises ProviderError: LLM 提供商错误
    :raises ValidationError: LLM 返回 JSON 不合 schema 且重试耗尽
    """
    if not (code.isdigit() and len(code) == 6):
        raise ValueError(f"非法 code: {code!r}（需 6 位 A 股代码）")

    prov = provider or get_provider()
    ctx = _prefetch(code)

    user_prompt = _format_user_prompt(
        code, ctx.name, ctx.kline, ctx.score, ctx.news,
    )
    messages: list[Message] = [
        Message(role="system", content=_SYSTEM_PROMPT),
        Message(role="user", content=user_prompt),
    ]

    last_err: str = ""
    for attempt in range(max_retries + 1):
        try:
            resp = prov.chat(
                messages,
                tools=None,
                temperature=0.2,
                max_tokens=2048,
                json_schema=StockAnalysis.model_json_schema(),
            )
        except ProviderError:
            raise

        try:
            payload = json.loads(resp.content or "{}")
        except json.JSONDecodeError as exc:
            last_err = f"JSON 解析失败: {exc}"
            logger.warning("analyze_stock(%s) attempt=%d %s", code, attempt, last_err)
            messages.append(Message(role="assistant", content=resp.content or ""))
            messages.append(Message(
                role="user",
                content=f"上一轮输出不是有效 JSON（{exc}）。请重新仅输出符合 schema 的 JSON 对象。",
            ))
            continue

        # 后端兜底字段（避免 LLM 漏写）
        payload.setdefault("code", code)
        payload.setdefault("name", ctx.name)
        payload.setdefault("as_of", ctx.as_of)
        payload.setdefault("last_close", ctx.last_close)

        try:
            analysis = StockAnalysis(**payload)
        except ValidationError as exc:
            last_err = f"schema 校验失败: {exc.errors()[:2]}"
            logger.warning("analyze_stock(%s) attempt=%d %s", code, attempt, last_err)
            messages.append(Message(role="assistant", content=resp.content or ""))
            messages.append(Message(
                role="user",
                content=f"上一轮 JSON 字段不合规（{exc.errors()[:2]}）。请按 schema 修正后重新输出。",
            ))
            continue

        analysis.provider = getattr(prov, "name", "")
        analysis.tokens_in = resp.tokens_in
        analysis.tokens_out = resp.tokens_out
        analysis.cost_yuan = resp.cost_yuan

        # M3：基于 LLM 给出的 operation + 当前 fingerprint 算历史命中率。
        # 失败 / 样本不足 / 持有观望 → None，不影响主流程。
        if ctx.fingerprint is not None:
            try:
                evidence = compute_evidence(
                    code, analysis.operation, ctx.fingerprint,
                )
                if evidence is not None:
                    analysis.historical_evidence = evidence
            except Exception as exc:  # noqa: BLE001
                logger.warning("compute_evidence(%s) 失败: %s", code, exc)

        return analysis

    raise ValueError(
        f"analyze_stock({code}) 重试 {max_retries + 1} 次后仍失败：{last_err}",
    )


__all__ = [
    "analyze_stock",
    "StockAnalysis",
    "SniperPoints",
    "HistoricalEvidence",
]
