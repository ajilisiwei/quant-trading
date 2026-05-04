"""Sprint 16-B 端到端 LLM 链路冒烟：跑真问题，看 LLM 是否调对工具.

不进单测套件 (依赖 LLM API + 网络). 手动跑::

    .venv/bin/python -m scripts._smoke_news_chat
"""

from __future__ import annotations

import logging
import os
import sys

logging.basicConfig(
    level=logging.WARNING,  # 调高，避免被 AKShare 进度条淹没
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)


def _hr(s: str) -> None:
    print(f"\n{'=' * 70}\n{s}\n{'=' * 70}")


def main() -> int:
    # 加载 .env（uvicorn 通常做的事）
    from pathlib import Path

    try:
        from dotenv import load_dotenv

        env_file = Path(__file__).resolve().parent.parent / ".env"
        if env_file.exists():
            load_dotenv(env_file, override=False)
    except ImportError:
        pass

    if not os.environ.get("QT_DEEPSEEK_KEY") and not os.environ.get(
        "QT_QWEN_KEY"
    ):
        print("⚠️  .env 中未找到任何 LLM key (QT_DEEPSEEK_KEY / QT_QWEN_KEY)")
        return 1

    from llm.qa.agent import QAContext, ask

    questions = [
        "茅台最近一份财报怎么样？营收和净利润同比变化多少？",
        "002245 蔚蓝锂芯所属概念都有哪些？",
        "最近有什么宏观政策？",
        "600519 最近有什么公告或新闻？",
    ]

    for q in questions:
        _hr(f"Q: {q}")
        try:
            response = ask(question=q, context=QAContext())
        except Exception as exc:  # noqa: BLE001
            print(f"  ❌ ask() 抛异常: {exc!r}")
            continue
        print(f"\n[A] (调用 {len(response.sources)} 次工具)")
        for inv in response.sources:
            preview_args = str(inv.args)[:80]
            preview_result = str(inv.result)[:120]
            print(f"  ⚙ {inv.name}({preview_args}) → {preview_result}…")
        print(f"\n{response.answer}\n")
        print(
            f"[stats] tokens={response.tokens_in}+{response.tokens_out} "
            f"cost=¥{response.cost_yuan:.4f}"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
