"""AI 账户健康检查：扫描所有活跃账户，标红『久不入场』『snapshot 断档』.

用法::

    .venv/bin/python -m scripts._check_account_health
    .venv/bin/python -m scripts._check_account_health --json   # 机器可读
    .venv/bin/python -m scripts._check_account_health \\
        --max-no-trade-days 5 --max-snapshot-gap-days 2        # 自定义阈值

输出每个账户：
- cash / 持仓数 / 最近一笔 trade 日期 / 最近 snapshot 日期 / strategy_id
- 红旗：超 N 个交易日无入场；snapshot 断档 > M 日

非零退出码表示有红旗（可用于 cron 报警）。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Any

from broker.accounts import AccountManager, AccountSpec, get_default_manager
from broker.paper import PaperBroker
from utils.clock import today as clock_today

logger = logging.getLogger(__name__)

DEFAULT_MAX_NO_TRADE_DAYS = 5
DEFAULT_MAX_SNAPSHOT_GAP_DAYS = 2


# ---------------------------------------------------------------------- #
# 不可变数据
# ---------------------------------------------------------------------- #
@dataclass(frozen=True)
class AccountHealth:
    """单账户健康摘要（immutable, JSON-serializable）."""

    account_id: int
    name: str
    strategy_id: str
    cash: float
    positions_count: int
    last_trade_date: str | None
    last_snapshot_date: str | None
    no_trade_business_days: int | None
    snapshot_gap_days: int | None
    flags: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------- #
# 交易日数学
# ---------------------------------------------------------------------- #
def _business_days_between(start: date, end: date) -> int:
    """简化交易日：仅扣除周末（不含节假日）；end<=start 返回 0."""

    if end <= start:
        return 0
    days = 0
    cur = start
    while cur < end:
        cur = cur + timedelta(days=1)
        if cur.weekday() < 5:  # Mon-Fri
            days += 1
    return days


def _parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        # ISO 'YYYY-MM-DD' or 'YYYY-MM-DDTHH:MM:SS'
        return date.fromisoformat(raw.split("T", 1)[0])
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------- #
# 单账户检查
# ---------------------------------------------------------------------- #
def _evaluate(
    spec: AccountSpec,
    broker: PaperBroker,
    *,
    today_d: date,
    max_no_trade_days: int,
    max_snapshot_gap_days: int,
) -> AccountHealth:
    cash_fn = getattr(broker, "get_cash", None)
    cash = float(cash_fn()) if callable(cash_fn) else 0.0

    raw_positions = broker.get_positions({})
    positions_count = len(raw_positions)

    trades = broker.list_trades(limit=1)
    last_trade_date: date | None = None
    if trades:
        ts = trades[0].submitted_at
        last_trade_date = ts.date() if isinstance(ts, datetime) else _parse_date(str(ts))

    snapshots = broker.list_snapshots(limit=1)
    last_snapshot_date: date | None = (
        _parse_date(snapshots[0].date) if snapshots else None
    )

    no_trade_business_days = (
        _business_days_between(last_trade_date, today_d) if last_trade_date else None
    )
    snapshot_gap_days = (
        (today_d - last_snapshot_date).days if last_snapshot_date else None
    )

    flags: list[str] = []
    # 红旗 1：久不入场（且账户为空仓 — 持仓中的账户不算异常）
    if (
        positions_count == 0
        and (
            last_trade_date is None
            or (no_trade_business_days is not None and no_trade_business_days > max_no_trade_days)
        )
    ):
        flags.append(
            f"NO_ENTRY_OVER_{max_no_trade_days}_BDAYS"
            if last_trade_date
            else "NEVER_TRADED"
        )

    # 红旗 2：snapshot 断档
    if last_snapshot_date is None:
        flags.append("NO_SNAPSHOT")
    elif snapshot_gap_days is not None and snapshot_gap_days > max_snapshot_gap_days:
        flags.append(f"SNAPSHOT_GAP_{snapshot_gap_days}D")

    return AccountHealth(
        account_id=spec.id,
        name=spec.name,
        strategy_id=spec.strategy_id,
        cash=round(cash, 2),
        positions_count=positions_count,
        last_trade_date=last_trade_date.isoformat() if last_trade_date else None,
        last_snapshot_date=(
            last_snapshot_date.isoformat() if last_snapshot_date else None
        ),
        no_trade_business_days=no_trade_business_days,
        snapshot_gap_days=snapshot_gap_days,
        flags=flags,
    )


# ---------------------------------------------------------------------- #
# 汇总扫描
# ---------------------------------------------------------------------- #
def collect_health(
    *,
    manager: AccountManager | None = None,
    today_d: date | None = None,
    max_no_trade_days: int = DEFAULT_MAX_NO_TRADE_DAYS,
    max_snapshot_gap_days: int = DEFAULT_MAX_SNAPSHOT_GAP_DAYS,
) -> list[AccountHealth]:
    """跑健康检查；返回不可变摘要列表。"""

    mgr = manager or get_default_manager()
    when = today_d or clock_today()
    out: list[AccountHealth] = []
    for spec in mgr.list(include_archived=False):
        try:
            broker = mgr.get_broker(spec.id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("账户 #%d get_broker 失败（跳过）: %s", spec.id, exc)
            continue
        try:
            out.append(
                _evaluate(
                    spec,
                    broker,
                    today_d=when,
                    max_no_trade_days=max_no_trade_days,
                    max_snapshot_gap_days=max_snapshot_gap_days,
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("账户 #%d 健康检查失败（跳过）: %s", spec.id, exc)
    return out


# ---------------------------------------------------------------------- #
# CLI 输出
# ---------------------------------------------------------------------- #
_RED = "\033[31m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"
_RESET = "\033[0m"


def _color(text: str, color: str, *, enabled: bool) -> str:
    return f"{color}{text}{_RESET}" if enabled else text


def render_text(rows: list[AccountHealth], *, color: bool = True) -> str:
    lines: list[str] = []
    header = (
        f"{'ID':>3}  {'NAME':<30}  {'STRAT':<10}  "
        f"{'CASH':>10}  {'POS':>3}  {'LAST_TRADE':>10}  {'LAST_SNAP':>10}  FLAGS"
    )
    lines.append(header)
    lines.append("-" * len(header))
    for r in rows:
        flag_str = ",".join(r.flags) if r.flags else "ok"
        flag_text = (
            _color(flag_str, _RED, enabled=color) if r.flags
            else _color(flag_str, _GREEN, enabled=color)
        )
        lines.append(
            f"{r.account_id:>3}  {r.name[:30]:<30}  {r.strategy_id[:10]:<10}  "
            f"{r.cash:>10.2f}  {r.positions_count:>3}  "
            f"{(r.last_trade_date or '-'):>10}  "
            f"{(r.last_snapshot_date or '-'):>10}  {flag_text}"
        )
    flagged = sum(1 for r in rows if r.flags)
    summary = f"\n汇总：{len(rows)} 账户，{flagged} 个红旗。"
    lines.append(
        _color(summary, _RED if flagged else _GREEN, enabled=color)
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    parser = argparse.ArgumentParser(
        prog="check_account_health",
        description="扫描活跃账户，列出 cash/持仓/最近 trade/snapshot 并标红异常。",
    )
    parser.add_argument(
        "--max-no-trade-days",
        type=int,
        default=DEFAULT_MAX_NO_TRADE_DAYS,
        help=f"空仓账户超过 N 个交易日无入场即报警（默认 {DEFAULT_MAX_NO_TRADE_DAYS}）",
    )
    parser.add_argument(
        "--max-snapshot-gap-days",
        type=int,
        default=DEFAULT_MAX_SNAPSHOT_GAP_DAYS,
        help=f"snapshot 距今 > M 日即报警（默认 {DEFAULT_MAX_SNAPSHOT_GAP_DAYS}）",
    )
    parser.add_argument("--json", action="store_true", help="JSON 输出")
    parser.add_argument(
        "--no-color", action="store_true", help="禁用 ANSI 着色（管道/CI 用）"
    )
    args = parser.parse_args(argv)

    rows = collect_health(
        max_no_trade_days=args.max_no_trade_days,
        max_snapshot_gap_days=args.max_snapshot_gap_days,
    )

    if args.json:
        payload = {
            "as_of": clock_today().isoformat(),
            "accounts": [r.to_dict() for r in rows],
            "flagged_count": sum(1 for r in rows if r.flags),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render_text(rows, color=not args.no_color))

    return 1 if any(r.flags for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
