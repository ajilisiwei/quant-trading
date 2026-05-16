"""Sprint 18 Phase B · M3+M4 · 后处理 pipeline（情绪 / LLM / 飞书）.

入口：

    python -m scripts.market_brief_post_pipeline --date 2026-05-07
    python -m scripts.market_brief_post_pipeline --no-llm           # 跳过 LLM
    python -m scripts.market_brief_post_pipeline --no-push          # 跳过飞书推送

读 ``data/market_brief/{date}.json``（M2 backend agent 生成的原始 snapshot）→
计算 sentiment / risk_warnings / ai_summary_md → 回写 JSON → 推飞书。

注意：本脚本**只做后处理**，不抓数据；M1/M2 由 ``scripts.market_brief_pipeline``
（backend agent 在写）负责。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

import scripts  # noqa: F401  load .env

from utils.clock import today as clock_today

from analytics.market_brief_llm import generate_ai_summary
from analytics.market_brief_schema import MarketBriefSnapshot
from analytics.sentiment import compute_risk_warnings, compute_sentiment
from signals.feishu_market_brief import send_market_brief

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("market_brief_post_pipeline")


# 项目根目录：本文件位于 <root>/scripts/...
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT_DIR = PROJECT_ROOT / "data" / "market_brief"


def _resolve_snapshot_path(target: str) -> Path:
    """``data/market_brief/{date}.json``，date 接受 YYYY-MM-DD / YYYYMMDD."""
    norm = target.replace("/", "-")
    if len(norm) == 8 and norm.isdigit():
        norm = f"{norm[:4]}-{norm[4:6]}-{norm[6:]}"
    return DEFAULT_SNAPSHOT_DIR / f"{norm}.json"


def _load_snapshot(path: Path) -> MarketBriefSnapshot:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return MarketBriefSnapshot.model_validate(raw)


def _save_snapshot(snap: MarketBriefSnapshot, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        snap.model_dump_json(indent=2, exclude_none=False),
        encoding="utf-8",
    )


def run(
    *,
    target: str,
    skip_llm: bool = False,
    skip_push: bool = False,
    web_base_url: str | None = None,
) -> int:
    """完整后处理流程；返回 exit code (0 成功)."""
    path = _resolve_snapshot_path(target)
    if not path.exists():
        logger.error("未找到 snapshot: %s（请先跑 market_brief_pipeline 生成）", path)
        return 2

    logger.info("加载 snapshot: %s", path)
    snap = _load_snapshot(path)

    # ---------- M3: sentiment + risk_warnings ---------- #
    logger.info("计算情绪指数 + 风险规则…")
    snap.sentiment = compute_sentiment(snap)
    snap.risk_warnings = compute_risk_warnings(snap)
    logger.info(
        "情绪 %s (%d/100) · risk=%d 条 · rationale=%s",
        snap.sentiment.label,
        snap.sentiment.score,
        len(snap.risk_warnings),
        snap.sentiment.rationale,
    )

    # ---------- M4: LLM ai_summary_md ---------- #
    if skip_llm:
        logger.info("--no-llm 启用，跳过 LLM 分析")
    else:
        logger.info("生成 AI markdown 摘要…")
        snap.ai_summary_md = generate_ai_summary(snap)
        logger.info("AI 摘要长度 %d 字符", len(snap.ai_summary_md))

    # ---------- 回写 JSON ---------- #
    _save_snapshot(snap, path)
    logger.info("snapshot 已更新: %s", path)

    # ---------- 飞书推送 ---------- #
    if skip_push:
        logger.info("--no-push 启用，跳过飞书推送")
    else:
        logger.info("推送飞书市场速览卡片…")
        ok = send_market_brief(snap, web_base_url=web_base_url)
        logger.info("飞书推送结果: %s", "成功" if ok else "失败/未配置")

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--date",
        help="指定交易日（YYYY-MM-DD 或 YYYYMMDD）；默认今天",
    )
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="跳过 LLM 生成 ai_summary_md",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="跳过飞书推送（仅算 sentiment / LLM 并回写 snapshot）",
    )
    parser.add_argument(
        "--web-base-url",
        default=os.environ.get("QT_WEB_BASE_URL"),
        help="Web 完整报告链接 base（默认读 QT_WEB_BASE_URL）",
    )
    args = parser.parse_args(argv)

    target = args.date or clock_today().isoformat()
    return run(
        target=target,
        skip_llm=args.no_llm,
        skip_push=args.no_push,
        web_base_url=args.web_base_url,
    )


if __name__ == "__main__":
    sys.exit(main())
