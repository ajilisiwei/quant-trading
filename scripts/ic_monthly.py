"""每月 1 号 02:00 自动跑 IC 监控 — Sprint 11 §4.8.

用法::

    .venv/bin/python -m scripts.ic_monthly                       # 默认推送 + 仅生成提议
    .venv/bin/python -m scripts.ic_monthly --no-push             # 静默跑
    .venv/bin/python -m scripts.ic_monthly --period 2026-04-30   # 指定截止日

cron 配置示例（每月 1 号 02:00）::

    0 2 1 * * cd /path/to/quant-trading && .venv/bin/python -m scripts.ic_monthly
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime

from research.ic_monitor import main as ic_main

logger = logging.getLogger(__name__)


def _parse_period(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:  # pragma: no cover - argparse 上层校验
        raise argparse.ArgumentTypeError(
            f"--period 必须是 YYYY-MM-DD，收到: {value!r}"
        ) from exc


def main() -> int:
    parser = argparse.ArgumentParser(description="每月 IC 监控")
    parser.add_argument(
        "--period",
        type=str,
        default=None,
        help="截止日 YYYY-MM-DD（默认今天）",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="不推送飞书（CI / 本地调试）",
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    result = ic_main(
        period_end=_parse_period(args.period),
        push=not args.no_push,
        auto_apply_weights=False,
    )
    print(
        f"IC 报告：{result.period_label}, "
        f"失效因子：{result.failing_factors}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
