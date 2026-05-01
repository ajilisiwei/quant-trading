"""本地模拟券商：纯 SQLite 实现.

核心设计:

- 单文件 SQLite 持久化：cash + positions + trades + daily_snapshots
- 立即成交模式（不撮合、不滑点）：``submit_order`` 提交即按 ``price`` 成交
- 双边手续费：BUY 与 SELL 各扣一次（默认万 2.5）
- 资金/持仓不足时抛 :class:`InsufficientCash` / :class:`InsufficientPosition`
  —— 调用方决定是吞掉还是上抛

不可变性:
    所有对外返回的对象都是 ``@dataclass(frozen=True)``，调用方拿到值后自己持有，
    与 broker 内部状态彻底解耦。

事务:
    每个写操作（submit_order / take_snapshot）使用一个 ``with conn:`` 事务，
    保证持仓更新 + 现金更新 + 流水写入要么全部成功，要么全部回滚。
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from broker.protocol import AccountSnapshot, Trade
from risk.types import Position, RiskContext

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 异常
# ---------------------------------------------------------------------- #
class BrokerError(Exception):
    """所有 broker 异常的基类."""


class InsufficientCash(BrokerError):
    """现金不足以执行 BUY."""


class InsufficientPosition(BrokerError):
    """持仓不足以执行 SELL."""


class InvalidOrder(BrokerError):
    """非法订单参数（数量 ≤ 0、价格 ≤ 0、未知 side 等）."""


# ---------------------------------------------------------------------- #
# 默认值
# ---------------------------------------------------------------------- #
DEFAULT_INITIAL_CASH = 1_000_000.0
DEFAULT_COMMISSION = 2.5e-4
VALID_SIDES = frozenset({"BUY", "SELL"})

# 表结构（SQL 语句保持简短，便于 grep）
_SCHEMA = """
CREATE TABLE IF NOT EXISTS account (
    key TEXT PRIMARY KEY,
    value REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS positions (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    qty INTEGER NOT NULL,
    avg_cost REAL NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    side TEXT NOT NULL,
    price REAL NOT NULL,
    qty INTEGER NOT NULL,
    commission REAL NOT NULL,
    cash_delta REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    submitted_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trades_submitted_at ON trades(submitted_at);

CREATE TABLE IF NOT EXISTS daily_snapshots (
    date TEXT PRIMARY KEY,
    portfolio_value REAL NOT NULL,
    cash REAL NOT NULL,
    positions_value REAL NOT NULL,
    created_at TEXT NOT NULL
);
"""


# ---------------------------------------------------------------------- #
# PaperBroker
# ---------------------------------------------------------------------- #
class PaperBroker:
    """SQLite 持久化的模拟账户."""

    def __init__(
        self,
        db_path: Path | str,
        initial_cash: float = DEFAULT_INITIAL_CASH,
        commission: float = DEFAULT_COMMISSION,
    ) -> None:
        if initial_cash < 0:
            raise ValueError(f"initial_cash 不能为负: {initial_cash}")
        if commission < 0 or commission > 1:
            raise ValueError(f"commission 必须在 [0, 1] 之间: {commission}")

        self.db_path = Path(db_path)
        self.commission = commission
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        # 初始化表 + 首次写入初始资金
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            cur = conn.execute("SELECT value FROM account WHERE key='cash'")
            row = cur.fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO account (key, value) VALUES (?, ?), (?, ?)",
                    ("cash", initial_cash, "initial_cash", initial_cash),
                )
                logger.info(
                    "初始化模拟账户 db=%s 初始资金=%.2f", self.db_path, initial_cash
                )

    # ------------------------------------------------------------------ #
    # 内部工具
    # ------------------------------------------------------------------ #
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, isolation_level="DEFERRED")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _scalar(self, conn: sqlite3.Connection, sql: str, params: tuple = ()) -> Any:
        cur = conn.execute(sql, params)
        row = cur.fetchone()
        return row[0] if row else None

    @staticmethod
    def _now_iso() -> str:
        return datetime.now().isoformat(timespec="seconds")

    @staticmethod
    def _today_str() -> str:
        return datetime.now().strftime("%Y-%m-%d")

    # ------------------------------------------------------------------ #
    # 查询
    # ------------------------------------------------------------------ #
    def get_cash(self) -> float:
        with closing(self._connect()) as conn:
            value = self._scalar(conn, "SELECT value FROM account WHERE key='cash'")
            return float(value or 0.0)

    def get_initial_cash(self) -> float:
        with closing(self._connect()) as conn:
            value = self._scalar(
                conn, "SELECT value FROM account WHERE key='initial_cash'"
            )
            return float(value or 0.0)

    def get_positions(self, prices: dict[str, float]) -> dict[str, Position]:
        """读取当前所有持仓，按 ``prices`` 中提供的收盘价计算市值.

        :param prices: ``{code: last_close}``。缺失代码默认市值为 0（无法计算时
            退化为成本价 × 数量，便于在没有实时行情时仍能给出近似净值）。
        """
        prices = prices or {}
        out: dict[str, Position] = {}
        with closing(self._connect()) as conn:
            for row in conn.execute(
                "SELECT code, name, qty, avg_cost FROM positions WHERE qty != 0"
            ):
                code = row["code"]
                last_price = prices.get(code, row["avg_cost"])
                out[code] = Position(
                    code=code,
                    name=row["name"],
                    qty=int(row["qty"]),
                    cost=float(row["avg_cost"]),
                    market_value=float(last_price) * int(row["qty"]),
                )
        return out

    def get_portfolio_value(self, prices: dict[str, float]) -> float:
        positions = self.get_positions(prices)
        positions_value = sum(p.market_value for p in positions.values())
        return self.get_cash() + positions_value

    def get_daily_pnl_pct(self, prices: dict[str, float]) -> float:
        """当日盈亏百分比 = (当前组合净值 - 上一日快照净值) / 上一日快照净值 × 100.

        若无任何快照（账户刚开），用初始资金作基线。
        """
        current = self.get_portfolio_value(prices)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT portfolio_value FROM daily_snapshots "
                "ORDER BY date DESC LIMIT 1"
            ).fetchone()
        baseline = float(row["portfolio_value"]) if row else self.get_initial_cash()
        if baseline <= 0:
            return 0.0
        return (current - baseline) / baseline * 100.0

    def get_risk_context(self, prices: dict[str, float]) -> RiskContext:
        """直接拼装为 :class:`RiskContext`，可丢给 ``risk.filter_signals``."""
        return RiskContext(
            portfolio_value=self.get_portfolio_value(prices),
            daily_pnl_pct=self.get_daily_pnl_pct(prices),
            positions=self.get_positions(prices),
        )

    def list_trades(self, limit: int = 50) -> list[Trade]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, code, name, side, price, qty, commission, "
                "cash_delta, note, submitted_at FROM trades "
                "ORDER BY id DESC LIMIT ?",
                (max(0, limit),),
            ).fetchall()
        return [
            Trade(
                id=int(r["id"]),
                code=r["code"],
                name=r["name"],
                side=r["side"],
                price=float(r["price"]),
                qty=int(r["qty"]),
                commission=float(r["commission"]),
                cash_delta=float(r["cash_delta"]),
                note=r["note"],
                submitted_at=datetime.fromisoformat(r["submitted_at"]),
            )
            for r in rows
        ]

    # ------------------------------------------------------------------ #
    # 写操作
    # ------------------------------------------------------------------ #
    def submit_order(
        self,
        code: str,
        name: str,
        side: str,
        price: float,
        qty: int,
        note: str = "",
    ) -> Trade:
        side_norm = side.upper().strip()
        if side_norm not in VALID_SIDES:
            raise InvalidOrder(f"未知的 side: {side!r}")
        if qty <= 0:
            raise InvalidOrder(f"qty 必须为正: {qty}")
        if price <= 0:
            raise InvalidOrder(f"price 必须为正: {price}")

        gross = price * qty
        commission = gross * self.commission
        cash_delta = -(gross + commission) if side_norm == "BUY" else (gross - commission)
        submitted_at = self._now_iso()

        with self._connect() as conn:
            cash_now = float(
                self._scalar(conn, "SELECT value FROM account WHERE key='cash'") or 0
            )

            if side_norm == "BUY":
                if cash_now + cash_delta < -1e-6:
                    raise InsufficientCash(
                        f"BUY 需要 {gross + commission:.2f} 现金，账户仅有 {cash_now:.2f}"
                    )
                self._apply_buy(conn, code, name, qty, price)
            else:  # SELL
                pos = conn.execute(
                    "SELECT qty, avg_cost FROM positions WHERE code = ?", (code,)
                ).fetchone()
                if pos is None or int(pos["qty"]) < qty:
                    held = int(pos["qty"]) if pos else 0
                    raise InsufficientPosition(
                        f"SELL 需要 {qty} 股 {code}，账户仅持有 {held} 股"
                    )
                self._apply_sell(conn, code, qty)

            # 更新现金
            conn.execute(
                "UPDATE account SET value = value + ? WHERE key='cash'",
                (cash_delta,),
            )
            # 写流水
            cur = conn.execute(
                "INSERT INTO trades (code, name, side, price, qty, commission, "
                "cash_delta, note, submitted_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    side_norm,
                    price,
                    qty,
                    commission,
                    cash_delta,
                    note,
                    submitted_at,
                ),
            )
            trade_id = int(cur.lastrowid or 0)

        logger.info(
            "成交 %s %s(%s) %d @ %.2f comm=%.2f cash_delta=%+.2f",
            side_norm,
            name,
            code,
            qty,
            price,
            commission,
            cash_delta,
        )
        return Trade(
            id=trade_id,
            code=code,
            name=name,
            side=side_norm,
            price=price,
            qty=qty,
            commission=commission,
            cash_delta=cash_delta,
            note=note,
            submitted_at=datetime.fromisoformat(submitted_at),
        )

    def _apply_buy(
        self,
        conn: sqlite3.Connection,
        code: str,
        name: str,
        qty: int,
        price: float,
    ) -> None:
        existing = conn.execute(
            "SELECT qty, avg_cost FROM positions WHERE code = ?", (code,)
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO positions (code, name, qty, avg_cost, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (code, name, qty, price, self._now_iso()),
            )
            return
        old_qty = int(existing["qty"])
        old_cost = float(existing["avg_cost"])
        new_qty = old_qty + qty
        new_cost = (
            (old_qty * old_cost + qty * price) / new_qty if new_qty != 0 else 0.0
        )
        conn.execute(
            "UPDATE positions SET name = ?, qty = ?, avg_cost = ?, updated_at = ? "
            "WHERE code = ?",
            (name, new_qty, new_cost, self._now_iso(), code),
        )

    def _apply_sell(self, conn: sqlite3.Connection, code: str, qty: int) -> None:
        row = conn.execute(
            "SELECT qty FROM positions WHERE code = ?", (code,)
        ).fetchone()
        # 已经在 submit_order 内做过持仓检查，这里只是做更新
        new_qty = int(row["qty"]) - qty
        if new_qty == 0:
            conn.execute("DELETE FROM positions WHERE code = ?", (code,))
        else:
            conn.execute(
                "UPDATE positions SET qty = ?, updated_at = ? WHERE code = ?",
                (new_qty, self._now_iso(), code),
            )

    def take_snapshot(
        self, prices: dict[str, float], date: str | None = None
    ) -> AccountSnapshot:
        """记录今日（或指定日期）的账户净值快照."""
        snap_date = date or self._today_str()
        cash = self.get_cash()
        positions_value = sum(p.market_value for p in self.get_positions(prices).values())
        portfolio_value = cash + positions_value

        with self._connect() as conn:
            conn.execute(
                "INSERT INTO daily_snapshots (date, portfolio_value, cash, "
                "positions_value, created_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(date) DO UPDATE SET "
                "portfolio_value = excluded.portfolio_value, "
                "cash = excluded.cash, "
                "positions_value = excluded.positions_value, "
                "created_at = excluded.created_at",
                (
                    snap_date,
                    portfolio_value,
                    cash,
                    positions_value,
                    self._now_iso(),
                ),
            )
        return AccountSnapshot(
            date=snap_date,
            portfolio_value=portfolio_value,
            cash=cash,
            positions_value=positions_value,
        )

    def list_snapshots(self, limit: int = 30) -> list[AccountSnapshot]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT date, portfolio_value, cash, positions_value "
                "FROM daily_snapshots ORDER BY date DESC LIMIT ?",
                (max(0, limit),),
            ).fetchall()
        return [
            AccountSnapshot(
                date=r["date"],
                portfolio_value=float(r["portfolio_value"]),
                cash=float(r["cash"]),
                positions_value=float(r["positions_value"]),
            )
            for r in rows
        ]


__all__ = [
    "BrokerError",
    "InsufficientCash",
    "InsufficientPosition",
    "InvalidOrder",
    "PaperBroker",
    "DEFAULT_INITIAL_CASH",
    "DEFAULT_COMMISSION",
]
