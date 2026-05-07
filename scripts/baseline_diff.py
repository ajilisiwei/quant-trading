"""Sprint 18 P0-7 · Baseline Diff —— 两份 baseline_snapshot 输出对比.

**目的**：在 P0-4（fee 改造）前后各跑一份 ``baseline_snapshot``，用本工具
输出 markdown 表格 + 整体收益降幅，让用户清楚看到『+120% → +85%』。

**用法**::

    python -m scripts.baseline_diff \\
        --before docs/baselines/sprint-17-final.json \\
        --after  docs/baselines/sprint-18-realistic.json

    # 输出可选 markdown 文件
    python -m scripts.baseline_diff \\
        --before before.json --after after.json \\
        --output docs/baselines/diff-report.md

输出长这样::

    📊 Baseline Diff: before-fee-rework → after-fee-rework
    ============================================================

    Strategy        | Code   | Period | Total ret             | Sharpe          | MaxDD
    ────────────────┼────────┼────────┼───────────────────────┼─────────────────┼─────────
    smoke_in_range  | 601866 | 3m     | +120.48% → +84.32%    | 1.47 → 1.05     | 17.26% → 21.04%
                    |        |        | (-36.16% / -30.0%)    | (-0.42)         | (+3.78)
    ...

    Aggregate (over 38 ok runs):
      Total return:  avg drop -28.4% (median -30.1%)
      Sharpe ratio:  avg drop -0.34
      Max drawdown:  avg increase +3.2%
"""

from __future__ import annotations

import argparse
import json
import logging
import statistics
import sys
from pathlib import Path
from typing import Any

import scripts  # noqa: F401  load .env

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("baseline_diff")


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _key(run: dict[str, Any]) -> tuple[str, str, str]:
    return (run["strategy_id"], run["code"], run["period_label"])


def _safe(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fmt_pct(v: float | None, sign: bool = True) -> str:
    if v is None:
        return "—"
    return f"{v:+.2f}%" if sign else f"{v:.2f}%"


def _fmt(v: float | None, digits: int = 2) -> str:
    if v is None:
        return "—"
    return f"{v:.{digits}f}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--before", required=True, help="改前 snapshot JSON")
    parser.add_argument("--after", required=True, help="改后 snapshot JSON")
    parser.add_argument(
        "--output", help="可选：把 markdown diff 写到文件",
    )
    args = parser.parse_args()

    before = _load(Path(args.before))
    after = _load(Path(args.after))

    before_runs = {_key(r): r for r in before["runs"] if r.get("ok")}
    after_runs = {_key(r): r for r in after["runs"] if r.get("ok")}

    common_keys = sorted(before_runs.keys() & after_runs.keys())
    only_before = sorted(before_runs.keys() - after_runs.keys())
    only_after = sorted(after_runs.keys() - before_runs.keys())

    lines: list[str] = []

    def _line(s: str = "") -> None:
        lines.append(s)

    label_before = before["metadata"].get("label") or "before"
    label_after = after["metadata"].get("label") or "after"
    fee_before = before["metadata"].get("fee_model_version", "?")
    fee_after = after["metadata"].get("fee_model_version", "?")

    _line(f"# Baseline Diff: `{label_before}` → `{label_after}`")
    _line()
    _line(f"- Before: {args.before}  (fee_model_version={fee_before}, "
          f"captured {before['metadata'].get('captured_at')})")
    _line(f"- After:  {args.after}  (fee_model_version={fee_after}, "
          f"captured {after['metadata'].get('captured_at')})")
    _line(f"- Common runs: **{len(common_keys)}**")
    if only_before:
        _line(f"- Only in before (after lost): {len(only_before)} runs")
    if only_after:
        _line(f"- Only in after (after gained): {len(only_after)} runs")
    _line()

    # 表格 header
    _line("| Strategy | Code | Period | Total return | Sharpe | Max DD | Trades |")
    _line("| --- | --- | --- | --- | --- | --- | --- |")

    diffs_total: list[float] = []
    diffs_sharpe: list[float] = []
    diffs_dd: list[float] = []
    for key in common_keys:
        b = before_runs[key]["metrics"]
        a = after_runs[key]["metrics"]
        bt_total = _safe(b.get("total_return_pct"))
        at_total = _safe(a.get("total_return_pct"))
        bt_sh = _safe(b.get("sharpe_ratio"))
        at_sh = _safe(a.get("sharpe_ratio"))
        bt_dd = _safe(b.get("max_drawdown_pct"))
        at_dd = _safe(a.get("max_drawdown_pct"))
        bt_n = b.get("total_trades")
        at_n = a.get("total_trades")

        d_total = at_total - bt_total if (bt_total is not None and at_total is not None) else None
        d_sh = at_sh - bt_sh if (bt_sh is not None and at_sh is not None) else None
        d_dd = at_dd - bt_dd if (bt_dd is not None and at_dd is not None) else None
        if d_total is not None:
            diffs_total.append(d_total)
        if d_sh is not None:
            diffs_sharpe.append(d_sh)
        if d_dd is not None:
            diffs_dd.append(d_dd)

        sid, code, period = key
        _line(
            f"| {sid} | {code} | {period} | "
            f"{_fmt_pct(bt_total, sign=False)} → {_fmt_pct(at_total, sign=False)} "
            f"({_fmt_pct(d_total)}) | "
            f"{_fmt(bt_sh)} → {_fmt(at_sh)} "
            f"({_fmt(d_sh) if d_sh is None or d_sh < 0 else '+' + _fmt(d_sh)}) | "
            f"{_fmt_pct(bt_dd, sign=False)} → {_fmt_pct(at_dd, sign=False)} | "
            f"{bt_n} → {at_n} |"
        )

    _line()
    _line("## 📊 Aggregate (over common runs)")
    _line()
    if diffs_total:
        _line(
            f"- Total return: mean drop **{statistics.mean(diffs_total):+.2f}%** · "
            f"median **{statistics.median(diffs_total):+.2f}%** · "
            f"min/max [{min(diffs_total):+.2f}% / {max(diffs_total):+.2f}%]"
        )
    if diffs_sharpe:
        _line(
            f"- Sharpe ratio: mean drop **{statistics.mean(diffs_sharpe):+.2f}** · "
            f"median **{statistics.median(diffs_sharpe):+.2f}**"
        )
    if diffs_dd:
        _line(
            f"- Max drawdown: mean change **{statistics.mean(diffs_dd):+.2f}%** · "
            f"median **{statistics.median(diffs_dd):+.2f}%**"
        )
    _line()
    _line("---")
    _line("> 改造前后差距越小，说明费用对策略影响越小（适合 A 股低频）；")
    _line("> 差距越大，说明策略本来就在依赖『零摩擦』假设来赚钱（不真实）。")

    output = "\n".join(lines)
    print(output)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(output, encoding="utf-8")
        logger.info("写入 %s", args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
