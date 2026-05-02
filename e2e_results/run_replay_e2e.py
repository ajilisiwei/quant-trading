"""Sprint 11 完整回放端到端验证脚本.

跑三轮 replay (v1 baseline / v2 after reset / v3 strategy swap), 比较 v1 vs v2
一致性, 落地各类工件供人工 review.

实现要点:
- ReplaySession 内部用 ``temporary_manager`` 创建账户, 但 eod_pipeline / eod_match
  通过 ``get_default_manager()`` / ``get_default_store()`` 读取数据, 因此本脚本必须
  在 run_replay 之前手动把 ``_DEFAULT`` 替换为同一个隔离实例, 否则 pipeline 看不到
  新建账户. 使用 ``use_temporary_dir=False`` 让 ReplaySession 直接复用我们注入的
  isolated default manager.
- watchlist / pending_orders / signal store 同样需要重定向到隔离临时目录.
- 所有外部 IO (akshare 停牌 / HS300 指数 / feishu) 离线时静默失败, 不阻塞.
"""
from __future__ import annotations

import csv
import json
import logging
import os
import shutil
import sys
import tempfile
import traceback

# 离线运行时, 让 akshare 立即失败而非走 60s 代理超时
os.environ.setdefault("NO_PROXY", "*")
os.environ.setdefault("no_proxy", "*")
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any, Iterator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from broker import accounts as accounts_mod  # noqa: E402
from data import pending_orders as pending_mod  # noqa: E402
from data import watchlist_store as wl_store_mod  # noqa: E402
from replay.runner import (  # noqa: E402
    AccountConfig,
    ReplayConfig,
    run_replay,
)
from signals import store as signal_store_mod  # noqa: E402

logger = logging.getLogger("replay_e2e")

ROOT = Path(__file__).resolve().parent

ACCOUNTS_V1 = (
    AccountConfig(
        name="保守-银行",
        initial_cash=100_000.0,
        strategy_id="sma_cross",
        description="银行股趋势跟随",
    ),
    AccountConfig(
        name="进攻-成长",
        initial_cash=100_000.0,
        strategy_id="macd",
        description="新能源/电池趋势",
    ),
    AccountConfig(
        name="均值回归-蓝筹",
        initial_cash=100_000.0,
        strategy_id="mean_reversion",
        description="消费医药震荡",
    ),
    AccountConfig(
        name="HS300-基准",
        initial_cash=100_000.0,
        strategy_id="benchmark_hs300",
        description="510300 ETF 基准",
    ),
)

ACCOUNTS_V3 = (
    AccountConfig(
        name="保守→MACD",
        initial_cash=100_000.0,
        strategy_id="macd",
        description="原保守账户改用 MACD",
    ),
    AccountConfig(
        name="进攻→均值回归",
        initial_cash=100_000.0,
        strategy_id="mean_reversion",
        description="原进攻账户改用 mean_reversion",
    ),
    AccountConfig(
        name="均值回归→SMA",
        initial_cash=100_000.0,
        strategy_id="sma_cross",
        description="原均值回归改用 SMA",
    ),
    AccountConfig(
        name="HS300-基准",
        initial_cash=100_000.0,
        strategy_id="benchmark_hs300",
        description="510300 ETF 基准",
    ),
)

WATCHLIST: tuple[str, ...] = (
    # 保守
    "600036", "000001", "601318",
    # 进攻
    "002594", "300750", "601012",
    # 均值回归
    "600519", "000333", "600276",
)

CODE_NAMES: dict[str, str] = {
    "600036": "招商银行",
    "000001": "平安银行",
    "601318": "中国平安",
    "002594": "比亚迪",
    "300750": "宁德时代",
    "601012": "隆基绿能",
    "600519": "贵州茅台",
    "000333": "美的集团",
    "600276": "恒瑞医药",
}


@contextmanager
def isolated_data_stores(tmp_root: Path) -> Iterator[Path]:
    """临时把全局 ``_DEFAULT`` 单例重定向到 ``tmp_root`` 下的隔离目录.

    覆盖: accounts manager, pending_orders store, watchlist store, signal store.
    退出时还原原始单例引用.
    """
    tmp_root.mkdir(parents=True, exist_ok=True)

    # 备份原 _DEFAULT
    orig_acc = accounts_mod._DEFAULT
    orig_pending = pending_mod._DEFAULT
    orig_wl = wl_store_mod._DEFAULT
    orig_sig = signal_store_mod._DEFAULT

    accounts_mod._DEFAULT = accounts_mod.AccountManager(
        registry_path=tmp_root / "accounts.db",
        accounts_dir=tmp_root / "accounts",
    )
    pending_mod._DEFAULT = pending_mod.PendingOrderStore(
        db_path=tmp_root / "pending.db"
    )
    # 注意: WatchlistStore 默认会从 config.yaml seed; 我们不希望那样
    wl_store_mod._DEFAULT = wl_store_mod.WatchlistStore(
        db_path=tmp_root / "watchlist.db",
        seed_config=None,
    )
    signal_store_mod._DEFAULT = signal_store_mod.SignalStore(
        db_path=tmp_root / "signals.db"
    )

    try:
        yield tmp_root
    finally:
        accounts_mod._DEFAULT = orig_acc
        pending_mod._DEFAULT = orig_pending
        wl_store_mod._DEFAULT = orig_wl
        signal_store_mod._DEFAULT = orig_sig


def setup_watchlist(codes: tuple[str, ...]) -> None:
    """清空当前 (隔离) watchlist, 加入指定的 codes."""
    store = wl_store_mod.get_default_store()
    # 清空所有
    for item in list(store.list_all()):
        try:
            store.remove(item["code"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("清空 watchlist %s 失败: %s", item["code"], exc)
    for i, code in enumerate(codes):
        name = CODE_NAMES.get(code, code)
        try:
            store.add(code=code, name=name, market="ASHARE", sort_order=i)
        except Exception as exc:  # noqa: BLE001
            logger.warning("加入 watchlist %s 失败: %s", code, exc)


def progress_printer(label: str, log: list[dict[str, Any]]):
    def cb(p):
        if p.days_processed % 20 == 0 or p.days_processed >= p.total_days:
            print(
                f"  [{label}] day {p.days_processed}/{p.total_days} "
                f"({p.elapsed_seconds:.1f}s) {p.current_date}",
                flush=True,
            )
        log.append(
            {
                "day_idx": p.days_processed,
                "total": p.total_days,
                "date": p.current_date.isoformat(),
                "elapsed_s": round(p.elapsed_seconds, 3),
            }
        )
    return cb


def run_one(
    label: str,
    accounts: tuple[AccountConfig, ...],
    watchlist: tuple[str, ...],
    out_dir: Path,
    isolation_root: Path,
):
    out_dir.mkdir(parents=True, exist_ok=True)
    isolation_root.mkdir(parents=True, exist_ok=True)

    print(f"\n=== Replay: {label} ===", flush=True)
    print(f"  isolation root: {isolation_root}", flush=True)

    progress_log: list[dict[str, Any]] = []

    with isolated_data_stores(isolation_root):
        setup_watchlist(watchlist)
        # 验证 watchlist 已写入隔离 DB
        wl_after = wl_store_mod.get_default_store().list_all()
        print(f"  watchlist size: {len(wl_after)} -> "
              f"{[w['code'] for w in wl_after]}", flush=True)

        config = ReplayConfig(
            start_date=date(2025, 1, 2),
            end_date=date(2025, 12, 31),
            accounts=accounts,
            watchlist=watchlist,
            push_to_feishu=False,
            # 关键: False 让 ReplaySession 用 get_default_manager() == 我们注入的隔离 mgr
            use_temporary_dir=False,
        )

        report = run_replay(config, progress_callback=progress_printer(label, progress_log))

    # 落工件
    config_dict = {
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
        "watchlist": list(watchlist),
        "isolation_root": str(isolation_root),
    }
    (out_dir / "config.json").write_text(
        json.dumps(config_dict, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    (out_dir / "progress.json").write_text(
        json.dumps(progress_log, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    metrics_dict = {
        str(aid): asdict(m) for aid, m in report.metrics.items()
    }
    (out_dir / "metrics.json").write_text(
        json.dumps(metrics_dict, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )

    finals: dict[str, dict[str, Any]] = {}
    for aid, spec in report.accounts_final.items():
        finals[str(aid)] = {
            "id": spec.id,
            "name": spec.name,
            "initial_cash": spec.initial_cash,
            "strategy_id": spec.strategy_id,
        }
    (out_dir / "accounts_final.json").write_text(
        json.dumps(finals, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 逐日 CSV
    account_ids = list(report.accounts_final.keys())
    with (out_dir / "days.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        header = ["date", "pipeline_signals", "matched", "cancelled", "partial", "error"]
        for aid in account_ids:
            name = report.accounts_final[aid].name
            header += [f"{name}_value", f"{name}_cash"]
        writer.writerow(header)
        for d in report.days:
            row: list[Any] = [
                d.date.isoformat(),
                d.pipeline_signals,
                d.matched,
                d.cancelled,
                d.partial,
                d.error or "",
            ]
            for aid in account_ids:
                snap = d.account_snapshots.get(aid)
                if snap:
                    row += [f"{snap.portfolio_value:.2f}", f"{snap.cash:.2f}"]
                else:
                    row += ["", ""]
            writer.writerow(row)

    # Summary
    lines = [
        f"# Replay {label} 摘要",
        "",
        f"- 区间: {config.start_date} → {config.end_date}",
        f"- 总交易日: {len(report.days)}",
        f"- 总耗时: {report.elapsed_seconds:.1f}s",
        f"- 隔离目录: {isolation_root}",
        "",
        "## 各账户表现",
        "",
    ]
    total_signals = sum(d.pipeline_signals for d in report.days)
    total_matched = sum(d.matched for d in report.days)
    total_cancelled = sum(d.cancelled for d in report.days)
    error_days = sum(1 for d in report.days if d.error)
    lines.append(f"- 信号总数: {total_signals}")
    lines.append(f"- 撮合成功: {total_matched}")
    lines.append(f"- 撤单: {total_cancelled}")
    lines.append(f"- 错误日: {error_days}/{len(report.days)}")
    lines.append("")
    for aid, m in report.metrics.items():
        spec = report.accounts_final[aid]
        lines.append(
            f"- **{spec.name}** ({spec.strategy_id}): "
            f"总收益 {m.total_return_pct:+.2f}% · "
            f"年化 {m.annual_return_pct:+.2f}% · "
            f"最大回撤 {m.max_drawdown_pct:.2f}% · "
            f"夏普 {m.sharpe_ratio:.2f}"
        )
    (out_dir / "summary.md").write_text(
        "\n".join(lines), encoding="utf-8"
    )

    return report


def main() -> int:
    logging.basicConfig(
        level=logging.WARNING,  # 减少噪声; ERROR/EXCEPTION 仍可见
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # 屏蔽离线下 AKShare 网络重试 / 停牌接口失败的高噪日志
    for noisy in (
        "data.index_fetcher",
        "data.halts",
        "urllib3",
        "urllib3.connectionpool",
        "akshare",
        "replay.runner",
    ):
        logging.getLogger(noisy).setLevel(logging.ERROR)

    isolation_v1 = Path(tempfile.mkdtemp(prefix="replay_e2e_v1_"))
    isolation_v2 = Path(tempfile.mkdtemp(prefix="replay_e2e_v2_"))
    isolation_v3 = Path(tempfile.mkdtemp(prefix="replay_e2e_v3_"))

    try:
        report_v1 = run_one(
            "v1_baseline",
            ACCOUNTS_V1,
            WATCHLIST,
            ROOT / "replay_v1_baseline",
            isolation_v1,
        )
        report_v2 = run_one(
            "v2_after_reset",
            ACCOUNTS_V1,
            WATCHLIST,
            ROOT / "replay_v2_after_reset",
            isolation_v2,
        )

        # V1 vs V2 一致性
        diff = []
        for aid in report_v1.metrics:
            m1 = report_v1.metrics[aid]
            spec1 = report_v1.accounts_final[aid]
            # v2 的 account_id 可能不同, 按 name 匹配
            matched = None
            for aid2, m2 in report_v2.metrics.items():
                if report_v2.accounts_final[aid2].name == spec1.name:
                    matched = (aid2, m2)
                    break
            if matched is None:
                diff.append({
                    "account_name": spec1.name,
                    "v1_return": m1.total_return_pct,
                    "v2_return": None,
                    "delta": None,
                    "match_failed": True,
                })
                continue
            _, m2 = matched
            diff.append({
                "account_name": spec1.name,
                "v1_return": m1.total_return_pct,
                "v2_return": m2.total_return_pct,
                "v1_dd": m1.max_drawdown_pct,
                "v2_dd": m2.max_drawdown_pct,
                "delta": abs(m1.total_return_pct - m2.total_return_pct),
            })
        (ROOT / "v1_vs_v2_diff.json").write_text(
            json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("\n=== V1 vs V2 一致性 ===", flush=True)
        for d in diff:
            if d.get("match_failed"):
                print(f"  ! {d['account_name']}: v2 中没找到", flush=True)
                continue
            marker = "OK" if d["delta"] < 0.01 else "DIFF"
            print(
                f"  [{marker}] {d['account_name']}: "
                f"v1={d['v1_return']:+.2f}% v2={d['v2_return']:+.2f}% "
                f"Δ={d['delta']:.4f}",
                flush=True,
            )

        report_v3 = run_one(
            "v3_strategy_swap",
            ACCOUNTS_V3,
            WATCHLIST,
            ROOT / "replay_v3_adjusted",
            isolation_v3,
        )

        # 总结
        summary_lines = [
            "# 完整回放验证总结",
            "",
            f"- 区间: 2025-01-02 → 2025-12-31",
            f"- watchlist: {len(WATCHLIST)} 只 ({', '.join(WATCHLIST)})",
            "",
            "## V1 baseline 表现",
            "",
        ]
        for aid, m in report_v1.metrics.items():
            spec = report_v1.accounts_final[aid]
            summary_lines.append(
                f"- {spec.name} ({spec.strategy_id}): "
                f"收益 {m.total_return_pct:+.2f}% · "
                f"回撤 {m.max_drawdown_pct:.2f}% · "
                f"夏普 {m.sharpe_ratio:.2f}"
            )

        summary_lines.append("")
        summary_lines.append("## V1 vs V2 一致性 (验证 replay 可重复)")
        summary_lines.append("")
        for d in diff:
            if d.get("match_failed"):
                summary_lines.append(f"- {d['account_name']}: v2 缺失")
                continue
            marker = "一致" if d["delta"] < 0.01 else "不一致"
            summary_lines.append(
                f"- {d['account_name']}: {marker} "
                f"(v1={d['v1_return']:+.2f}%, v2={d['v2_return']:+.2f}%, "
                f"Δ={d['delta']:.4f}%)"
            )

        summary_lines.append("")
        summary_lines.append("## V3 策略调整后表现")
        summary_lines.append("")
        for aid, m in report_v3.metrics.items():
            spec = report_v3.accounts_final[aid]
            summary_lines.append(
                f"- {spec.name} ({spec.strategy_id}): "
                f"收益 {m.total_return_pct:+.2f}% · "
                f"回撤 {m.max_drawdown_pct:.2f}% · "
                f"夏普 {m.sharpe_ratio:.2f}"
            )

        (ROOT / "FINAL_SUMMARY.md").write_text(
            "\n".join(summary_lines), encoding="utf-8"
        )
        print("\n=== 完成 ===", flush=True)
        print((ROOT / "FINAL_SUMMARY.md").read_text(), flush=True)
        return 0

    except Exception:
        traceback.print_exc()
        return 1
    finally:
        # 清理隔离目录
        for d in (isolation_v1, isolation_v2, isolation_v3):
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
