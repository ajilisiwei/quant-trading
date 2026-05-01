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
# 注意：qty 类型为 REAL —— A 股仍存整数，加密货币存浮点（如 0.0001 BTC）。
# market / currency 字段为多市场扩展预留；旧 db 通过 _migrate() 自动补齐。
_SCHEMA = """
CREATE TABLE IF NOT EXISTS account (
    key TEXT PRIMARY KEY,
    value REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS positions (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    qty REAL NOT NULL,
    avg_cost REAL NOT NULL,
    market TEXT NOT NULL DEFAULT 'ASHARE',
    currency TEXT NOT NULL DEFAULT 'RMB',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    side TEXT NOT NULL,
    price REAL NOT NULL,
    qty REAL NOT NULL,
    commission REAL NOT NULL,
    cash_delta REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    submitted_at TEXT NOT NULL,
    market TEXT NOT NULL DEFAULT 'ASHARE',
    currency TEXT NOT NULL DEFAULT 'RMB'
);

CREATE INDEX IF NOT EXISTS idx_trades_submitted_at ON trades(submitted_at);

CREATE TABLE IF NOT EXISTS daily_snapshots (
    date TEXT PRIMARY KEY,
    portfolio_value REAL NOT NULL,
    cash REAL NOT NULL,
    positions_value REAL NOT NULL,
    created_at TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'RMB'
);
"""


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }


def _migrate(conn: sqlite3.Connection) -> None:
    """对已有 v1 数据库做最小幅度结构升级（幂等）.

    历史变化：
        v1 → v2: positions / trades / daily_snapshots 三张表加 market/currency 列
    """
    # positions
    cols = _table_columns(conn, "positions")
    if cols and "market" not in cols:
        conn.execute("ALTER TABLE positions ADD COLUMN market TEXT NOT NULL DEFAULT 'ASHARE'")
    if cols and "currency" not in cols:
        conn.execute("ALTER TABLE positions ADD COLUMN currency TEXT NOT NULL DEFAULT 'RMB'")

    # trades
    cols = _table_columns(conn, "trades")
    if cols and "market" not in cols:
        conn.execute("ALTER TABLE trades ADD COLUMN market TEXT NOT NULL DEFAULT 'ASHARE'")
    if cols and "currency" not in cols:
        conn.execute("ALTER TABLE trades ADD COLUMN currency TEXT NOT NULL DEFAULT 'RMB'")

    # daily_snapshots
    cols = _table_columns(conn, "daily_snapshots")
    if cols and "currency" not in cols:
        conn.execute("ALTER TABLE daily_snapshots ADD COLUMN currency TEXT NOT NULL DEFAULT 'RMB'")

    # 在所有列就位后再建依赖新列的索引
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_trades_market_code ON trades(market, code)"
    )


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
        currency: str = "RMB",
    ) -> None:
        if initial_cash < 0:
            raise ValueError(f"initial_cash 不能为负: {initial_cash}")
        if commission < 0 or commission > 1:
            raise ValueError(f"commission 必须在 [0, 1] 之间: {commission}")

        self.db_path = Path(db_path)
        self.commission = commission
        self.currency = currency
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        # 初始化表 + 首次写入初始资金；旧 db 同时跑一次结构升级
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            _migrate(conn)
            cur = conn.execute("SELECT value FROM account WHERE key='cash'")
            row = cur.fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO account (key, value) VALUES (?, ?), (?, ?)",
                    ("cash", initial_cash, "initial_cash", initial_cash),
                )
                logger.info(
                    "初始化模拟账户 db=%s 初始资金=%.2f currency=%s",
                    self.db_path, initial_cash, currency,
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

        :param prices: ``{code: last_close}``（也支持 ``MARKET:code`` 完全限定形式）。
            缺失代码默认用成本价兜底估值。
        """
        prices = prices or {}
        out: dict[str, Position] = {}
        with closing(self._connect()) as conn:
            for row in conn.execute(
                "SELECT code, name, qty, avg_cost, market, currency "
                "FROM positions WHERE qty != 0"
            ):
                code = row["code"]
                market = (row["market"] if "market" in row.keys() else None) or "ASHARE"
                currency = (row["currency"] if "currency" in row.keys() else None) or "RMB"
                fq = f"{market}:{code}"
                last_price = prices.get(code, prices.get(fq, row["avg_cost"]))
                qty = float(row["qty"])
                out[code] = Position(
                    code=code,
                    name=row["name"],
                    qty=qty,
                    cost=float(row["avg_cost"]),
                    market_value=float(last_price) * qty,
                    market=market,
                    currency=currency,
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

    def list_trades(self, limit: int = 50, offset: int = 0) -> list[Trade]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, code, name, side, price, qty, commission, "
                "cash_delta, note, submitted_at, market, currency FROM trades "
                "ORDER BY id DESC LIMIT ? OFFSET ?",
                (max(0, limit), max(0, offset)),
            ).fetchall()
        return [
            Trade(
                id=int(r["id"]),
                code=r["code"],
                name=r["name"],
                side=r["side"],
                price=float(r["price"]),
                qty=float(r["qty"]),
                commission=float(r["commission"]),
                cash_delta=float(r["cash_delta"]),
                note=r["note"],
                submitted_at=datetime.fromisoformat(r["submitted_at"]),
                market=(r["market"] if "market" in r.keys() else None) or "ASHARE",
                currency=(r["currency"] if "currency" in r.keys() else None) or "RMB",
            )
            for r in rows
        ]

    def count_trades(self) -> int:
        """全表 trades 行数（用于分页 total）."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM trades").fetchone()
            return int(row["n"]) if row else 0

    # ------------------------------------------------------------------ #
    # 写操作
    # ------------------------------------------------------------------ #
    def submit_order(
        self,
        code: str,
        name: str,
        side: str,
        price: float,
        qty: float,
        note: str = "",
        *,
        market: str = "ASHARE",
        currency: str = "RMB",
    ) -> Trade:
        side_norm = side.upper().strip()
        if side_norm not in VALID_SIDES:
            raise InvalidOrder(f"未知的 side: {side!r}")
        qty_f = float(qty)
        if qty_f <= 0:
            raise InvalidOrder(f"qty 必须为正: {qty}")
        if price <= 0:
            raise InvalidOrder(f"price 必须为正: {price}")

        gross = price * qty_f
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
                self._apply_buy(conn, code, name, qty_f, price, market, currency)
            else:  # SELL
                pos = conn.execute(
                    "SELECT qty FROM positions WHERE code = ?", (code,)
                ).fetchone()
                held = float(pos["qty"]) if pos else 0.0
                if held < qty_f - 1e-9:
                    raise InsufficientPosition(
                        f"SELL 需要 {qty_f} {code}，账户仅持有 {held}"
                    )
                self._apply_sell(conn, code, qty_f)

            # 更新现金
            conn.execute(
                "UPDATE account SET value = value + ? WHERE key='cash'",
                (cash_delta,),
            )
            # 写流水
            cur = conn.execute(
                "INSERT INTO trades (code, name, side, price, qty, commission, "
                "cash_delta, note, submitted_at, market, currency) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    side_norm,
                    price,
                    qty_f,
                    commission,
                    cash_delta,
                    note,
                    submitted_at,
                    market,
                    currency,
                ),
            )
            trade_id = int(cur.lastrowid or 0)

        logger.info(
            "成交 %s %s(%s) %s @ %.4f comm=%.4f cash_delta=%+.2f [%s/%s]",
            side_norm,
            name,
            code,
            qty_f,
            price,
            commission,
            cash_delta,
            market,
            currency,
        )
        return Trade(
            id=trade_id,
            code=code,
            name=name,
            side=side_norm,
            price=price,
            qty=qty_f,
            commission=commission,
            cash_delta=cash_delta,
            note=note,
            submitted_at=datetime.fromisoformat(submitted_at),
            market=market,
            currency=currency,
        )

    def _apply_buy(
        self,
        conn: sqlite3.Connection,
        code: str,
        name: str,
        qty: float,
        price: float,
        market: str,
        currency: str,
    ) -> None:
        existing = conn.execute(
            "SELECT qty, avg_cost FROM positions WHERE code = ?", (code,)
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO positions "
                "(code, name, qty, avg_cost, updated_at, market, currency) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (code, name, qty, price, self._now_iso(), market, currency),
            )
            return
        old_qty = float(existing["qty"])
        old_cost = float(existing["avg_cost"])
        new_qty = old_qty + qty
        new_cost = (
            (old_qty * old_cost + qty * price) / new_qty if new_qty != 0 else 0.0
        )
        conn.execute(
            "UPDATE positions SET name = ?, qty = ?, avg_cost = ?, "
            "updated_at = ?, market = ?, currency = ? WHERE code = ?",
            (name, new_qty, new_cost, self._now_iso(), market, currency, code),
        )

    def _apply_sell(self, conn: sqlite3.Connection, code: str, qty: float) -> None:
        row = conn.execute(
            "SELECT qty FROM positions WHERE code = ?", (code,)
        ).fetchone()
        # 已经在 submit_order 内做过持仓检查，这里只是做更新
        new_qty = float(row["qty"]) - qty
        # 浮点容差：归零阈值
        if abs(new_qty) < 1e-9:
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
                "positions_value, created_at, currency) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(date) DO UPDATE SET "
                "portfolio_value = excluded.portfolio_value, "
                "cash = excluded.cash, "
                "positions_value = excluded.positions_value, "
                "created_at = excluded.created_at, "
                "currency = excluded.currency",
                (
                    snap_date,
                    portfolio_value,
                    cash,
                    positions_value,
                    self._now_iso(),
                    self.currency,
                ),
            )
        return AccountSnapshot(
            date=snap_date,
            portfolio_value=portfolio_value,
            cash=cash,
            positions_value=positions_value,
            currency=self.currency,
        )

    def reset(self) -> None:
        """**危险操作** —— 把模拟账户回到初始状态.

        - 清空 ``trades`` / ``positions`` / ``daily_snapshots``
        - ``cash`` 重置回 ``initial_cash``
        - ``initial_cash`` / ``currency`` 不变

        所有写操作放在单事务里，失败回滚。无返回值；调用方自行 ``get_cash()``
        / ``list_trades()`` 验证。
        """
        initial = self.get_initial_cash()
        with closing(self._connect()) as conn:
            with conn:  # 事务
                conn.execute("DELETE FROM trades")
                conn.execute("DELETE FROM positions")
                conn.execute("DELETE FROM daily_snapshots")
                conn.execute(
                    "UPDATE account SET value = ? WHERE key = 'cash'",
                    (initial,),
                )
        logger.warning(
            "PaperBroker reset · cash → %.2f · trades/positions/snapshots cleared",
            initial,
        )

    def list_snapshots(self, limit: int = 30) -> list[AccountSnapshot]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT date, portfolio_value, cash, positions_value, currency "
                "FROM daily_snapshots ORDER BY date DESC LIMIT ?",
                (max(0, limit),),
            ).fetchall()
        return [
            AccountSnapshot(
                date=r["date"],
                portfolio_value=float(r["portfolio_value"]),
                cash=float(r["cash"]),
                positions_value=float(r["positions_value"]),
                currency=(r["currency"] if "currency" in r.keys() else None) or "RMB",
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
