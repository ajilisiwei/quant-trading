"""Sprint 11 完整回放端到端验证脚本 (v1/v2/v3)."""
from __future__ import annotations

import csv
import json
import time
from dataclasses import asdict
from datetime import date
from pathlib import Path

from replay.runner import AccountConfig, ReplayConfig, run_replay

ROOT = Path(__file__).parent

# 三个策略账户 + 1 个 HS300 基准 — 全部 100k 初始
ACCOUNTS_V1 = (
    AccountConfig(
        name="保守-银行",
        initial_cash=100_000.0,
        strategy_id="sma_cross",
        description="600036 招商 / 000001 平安 / 601318 中国平安",
    ),
    AccountConfig(
        name="进攻-成长",
        initial_cash=100_000.0,
        strategy_id="macd",
        description="002594 比亚迪 / 300750 宁德 / 601012 隆基",
    ),
    AccountConfig(
        name="均值回归-蓝筹",
        initial_cash=100_000.0,
        strategy_id="mean_reversion",
        description="600519 茅台 / 000333 美的 / 600276 恒瑞",
    ),
    AccountConfig(
        name="HS300-基准",
        initial_cash=100_000.0,
        strategy_id="benchmark_hs300",
        description="510300 ETF 等权基准",
    ),
)

# v3: 三策略账户互换策略
ACCOUNTS_V3 = (
    AccountConfig(
        name="保守-银行→MACD",
        initial_cash=100_000.0,
        strategy_id="macd",
        description="原保守账户改用 MACD",
    ),
    AccountConfig(
        name="进攻-成长→MR",
        initial_cash=100_000.0,
        strategy_id="mean_reversion",
        description="原进攻账户改用 mean_reversion",
    ),
    AccountConfig(
        name="均值回归→SMA",
        initial_cash=100_000.0,
        strategy_id="sma_cross",
        description="原均值回归改用 sma_cross",
    ),
    AccountConfig(
        name="HS300-基准",
        initial_cash=100_000.0,
        strategy_id="benchmark_hs300",
        description="510300 ETF 等权基准",
    ),
)

# 9 只测试股票
WATCHLIST = (
    "600036", "000001", "601318",  # 银行 (保守)
    "002594", "300750", "601012",  # 成长 (进攻)
    "600519", "000333", "600276",  # 蓝筹 (均值回归)
)


def run_one(label: str, accounts, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    config = ReplayConfig(
        start_date=date(2025, 1, 2),
        end_date=date(2025, 12, 31),
        accounts=accounts,
        watchlist=WATCHLIST,
        push_to_feishu=False,
        use_temporary_dir=True,
    )

    progress_log = []

    def on_progress(p):
        progress_log.append({
            "day_idx": p.days_processed,
            "total": p.total_days,
            "date": p.current_date.isoformat(),
            "elapsed_s": round(p.elapsed_seconds, 2),
            "event": p.last_event,
        })
        # 每 50 天打一次 → 跑完约 5 次提示
        if p.last_event == "day completed" and p.days_processed % 50 == 0:
            print(f"  [{label}] {p.days_processed}/{p.total_days} ({p.elapsed_seconds:.1f}s)")

    print(f"\n=== Replay: {label} ===")
    t0 = time.time()
    report = run_replay(config, progress_callback=on_progress)
    elapsed = time.time() - t0
    print(f"  完成 {report.elapsed_seconds:.1f}s ({len(report.days)} days)")

    # 保存配置
    (out_dir / "config.json").write_text(
        json.dumps(
            {
                "label": label,
                "start_date": str(config.start_date),
                "end_date": str(config.end_date),
                "accounts": [
                    {
                        "name": a.name,
                        "initial_cash": a.initial_cash,
                        "strategy_id": a.strategy_id,
                        "description": a.description,
                    }
                    for a in accounts
                ],
                "watchlist": list(WATCHLIST),
                "wall_elapsed_seconds": round(elapsed, 2),
            },
            ensure_ascii=False, indent=2,
        ),
        encoding="utf-8",
    )

    # 保存进度日志
    (out_dir / "progress.json").write_text(
        json.dumps(progress_log, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # metrics
    metrics_dict = {
        str(aid): {**asdict(m)}
        for aid, m in report.metrics.items()
    }
    (out_dir / "metrics.json").write_text(
        json.dumps(metrics_dict, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )

    # accounts_final
    finals = {
        str(aid): {
            "id": spec.id,
            "name": spec.name,
            "initial_cash": spec.initial_cash,
            "strategy_id": spec.strategy_id,
        }
        for aid, spec in report.accounts_final.items()
    }
    (out_dir / "accounts_final.json").write_text(
        json.dumps(finals, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 逐日 CSV
    account_ids = list(report.accounts_final.keys())
    with (out_dir / "days.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        header = ["date", "pipeline_signals", "matched", "cancelled", "partial"]
        for aid in account_ids:
            name = report.accounts_final[aid].name
            header += [f"{name}_value", f"{name}_cash"]
        writer.writerow(header)
        for d in report.days:
            row = [
                d.date.isoformat(),
                d.pipeline_signals,
                d.matched,
                d.cancelled,
                d.partial,
            ]
            for aid in account_ids:
                snap = d.account_snapshots.get(aid)
                if snap:
                    row += [f"{snap.portfolio_value:.2f}", f"{snap.cash:.2f}"]
                else:
                    row += ["", ""]
            writer.writerow(row)

    # 摘要 markdown
    lines = [
        f"# Replay {label} 摘要",
        "",
        f"- 区间: {config.start_date} → {config.end_date}",
        f"- 总交易日: {len(report.days)}",
        f"- 总耗时: {report.elapsed_seconds:.1f}s (墙钟 {elapsed:.1f}s)",
        "",
        "## 各账户表现",
        "",
        "| 账户 | 策略 | 收益% | 年化% | 回撤% | 夏普 |",
        "|---|---|---|---|---|---|",
    ]
    for aid in account_ids:
        m = report.metrics[aid]
        spec = report.accounts_final[aid]
        lines.append(
            f"| {spec.name} | `{spec.strategy_id}` | "
            f"{m.total_return_pct:+.2f}% | {m.annual_return_pct:+.2f}% | "
            f"{m.max_drawdown_pct:.2f}% | {m.sharpe_ratio:.2f} |"
        )
    (out_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    return report


def diff_v1_v2(report_v1, report_v2, out_path: Path):
    diff = []
    for aid in report_v1.metrics:
        m1 = report_v1.metrics[aid]
        m2 = report_v2.metrics.get(aid)
        if m2 is None:
            continue
        diff.append({
            "account_id": aid,
            "v1_name": report_v1.accounts_final[aid].name,
            "v2_name": report_v2.accounts_final[aid].name,
            "v1_return_pct": m1.total_return_pct,
            "v2_return_pct": m2.total_return_pct,
            "delta_pct": abs(m1.total_return_pct - m2.total_return_pct),
            "v1_max_dd_pct": m1.max_drawdown_pct,
            "v2_max_dd_pct": m2.max_drawdown_pct,
            "v1_sharpe": m1.sharpe_ratio,
            "v2_sharpe": m2.sharpe_ratio,
        })
    out_path.write_text(json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8")
    return diff


def main():
    print("=" * 60)
    print("Sprint 11 完整回放验证 — 2025-01-02 → 2025-12-31")
    print("3 策略账户 + 1 HS300 基准 (各 100k 初始)")
    print("watchlist: 9 只 (银行/成长/蓝筹各 3)")
    print("=" * 60)

    # ============ V1: baseline ============
    report_v1 = run_one("v1_baseline", ACCOUNTS_V1, ROOT / "replay_v1_baseline")

    # ============ V2: 重置 + 再回放 (验证 use_temporary_dir 隔离 + 可重复) ============
    report_v2 = run_one("v2_after_reset", ACCOUNTS_V1, ROOT / "replay_v2_after_reset")

    # 对比 v1 vs v2
    diff = diff_v1_v2(report_v1, report_v2, ROOT / "v1_vs_v2_diff.json")
    print("\n=== V1 vs V2 一致性 ===")
    all_consistent = True
    for d in diff:
        marker = "✓" if d["delta_pct"] < 0.01 else "⚠"
        print(
            f"  {marker} {d['v1_name']}: "
            f"v1={d['v1_return_pct']:+.2f}% "
            f"v2={d['v2_return_pct']:+.2f}% "
            f"Δ={d['delta_pct']:.4f}"
        )
        if d["delta_pct"] >= 0.01:
            all_consistent = False
    print(f"  → 总评: {'✓ 完全一致' if all_consistent else '⚠ 有差异，需排查'}")

    # ============ V3: 调整策略再跑 ============
    report_v3 = run_one("v3_strategy_swap", ACCOUNTS_V3, ROOT / "replay_v3_adjusted")

    # ============ FINAL SUMMARY ============
    summary_lines = [
        "# 完整回放验证总结",
        "",
        "**区间**: 2025-01-02 → 2025-12-31",
        "**Watchlist**: 600036 / 000001 / 601318 / 002594 / 300750 / 601012 / 600519 / 000333 / 600276 (9 只)",
        f"**总耗时**: v1 {report_v1.elapsed_seconds:.0f}s + v2 {report_v2.elapsed_seconds:.0f}s + v3 {report_v3.elapsed_seconds:.0f}s",
        "",
        "## V1 — Baseline (3 策略 + HS300 基准, 各 100k)",
        "",
        "| 账户 | 策略 | 收益% | 年化% | 回撤% | 夏普 |",
        "|---|---|---|---|---|---|",
    ]
    for aid in report_v1.metrics:
        m = report_v1.metrics[aid]
        spec = report_v1.accounts_final[aid]
        summary_lines.append(
            f"| {spec.name} | `{spec.strategy_id}` | "
            f"{m.total_return_pct:+.2f}% | {m.annual_return_pct:+.2f}% | "
            f"{m.max_drawdown_pct:.2f}% | {m.sharpe_ratio:.2f} |"
        )

    summary_lines += [
        "",
        "## V2 — 临时目录隔离重放 (验证可重复性)",
        "",
        "| 账户 | V1 收益% | V2 收益% | Δ |",
        "|---|---|---|---|",
    ]
    for d in diff:
        marker = "✓" if d["delta_pct"] < 0.01 else "⚠"
        summary_lines.append(
            f"| {d['v1_name']} | {d['v1_return_pct']:+.2f}% | "
            f"{d['v2_return_pct']:+.2f}% | {marker} {d['delta_pct']:.4f} |"
        )

    summary_lines += [
        "",
        f"**结论**: {'✓ V1/V2 完全一致 — replay 可重复' if all_consistent else '⚠ V1/V2 差异 ≥ 0.01% — 排查随机性来源'}",
        "",
        "## V3 — 策略调整后再跑 (3 策略两两互换)",
        "",
        "| 账户 | 策略 | 收益% | 回撤% | 夏普 |",
        "|---|---|---|---|---|",
    ]
    for aid in report_v3.metrics:
        m = report_v3.metrics[aid]
        spec = report_v3.accounts_final[aid]
        summary_lines.append(
            f"| {spec.name} | `{spec.strategy_id}` | "
            f"{m.total_return_pct:+.2f}% | "
            f"{m.max_drawdown_pct:.2f}% | {m.sharpe_ratio:.2f} |"
        )

    summary_lines += [
        "",
        "## 文件清单",
        "",
        "- `replay_v1_baseline/`: config / metrics / days.csv / progress / summary",
        "- `replay_v2_after_reset/`: 同上结构",
        "- `replay_v3_adjusted/`: 同上结构",
        "- `v1_vs_v2_diff.json`: 一致性对比明细",
        "- `run_replay_e2e.py`: 本脚本（可重跑）",
    ]

    (ROOT / "FINAL_SUMMARY.md").write_text("\n".join(summary_lines), encoding="utf-8")
    print("\n" + "=" * 60)
    print("=== 完成 ===")
    print((ROOT / "FINAL_SUMMARY.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
