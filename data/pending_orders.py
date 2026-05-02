"""待执行订单队列 — Sprint 11 Phase B4.

桥接 EOD 信号生成（T 17:30）与次日开盘撮合（T+1 09:35）的持久化层。

设计原则：
- **叶子模块**：不导入 broker / paper / accounts，避免循环依赖；
- **时间通过 utils.clock 注入**：``as_of`` / ``created_at`` / ``updated_at``
  全部走 :func:`utils.clock.now_iso`，便于回放与单测；
- **状态机**：pending → filled / partial / cancelled_* / expired，
  终态不可再次变更；
- **索引为读优化**：``ix_pending_state (state, match_date)`` 支撑次日开盘
  撮合脚本秒级取出待执行订单；``ix_pending_account (account_id, match_date)``
  支撑账户维度查询；``ix_pending_code (code, match_date)`` 支撑按代码追踪。

表结构（参见 §7 数据模型）::

    CREATE TABLE pending_orders (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id      INTEGER NOT NULL,
        signal_id       INTEGER,
        code            TEXT NOT NULL,
        name            TEXT NOT NULL DEFAULT '',
        side            TEXT NOT NULL,
        qty             REAL NOT NULL,
        target_price    REAL NOT NULL,
        stop_loss       REAL,
        take_profit     REAL,
        as_of           TEXT NOT NULL,
        match_date      TEXT NOT NULL,
        state           TEXT NOT NULL DEFAULT 'pending',
        fill_price      REAL,
        fill_qty        REAL,
        cancelled_reason TEXT,
        filled_trade_id INTEGER,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    );
"""

from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Iterable

from utils.clock import now_iso, today_str

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "pending.db"

_MATCH_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_VALID_SIDES = ("BUY", "SELL")


class OrderState(str, Enum):
    """pending_orders.state 枚举。

    继承 ``str`` 使得 JSON 序列化与 SQLite 存储天然兼容
    （直接落库为字符串，反序列化通过 ``OrderState(value)`` 还原）。
    """

    PENDING = "pending"
    FILLED = "filled"
    PARTIAL = "partial"
    CANCELLED_HALTED = "cancelled_halted"
    CANCELLED_LIMIT_UP = "cancelled_limit_up"
    CANCELLED_LIMIT_DOWN = "cancelled_limit_down"
    CANCELLED_LIQUIDITY = "cancelled_liquidity"
    CANCELLED_INSUFFICIENT_CASH = "cancelled_insufficient_cash"
    CANCELLED_INSUFFICIENT_POSITION = "cancelled_insufficient_position"
    CANCELLED_MANUAL = "cancelled_manual"
    CANCELLED_DATA_MISSING = "cancelled_data_missing"
    EXPIRED = "expired"


_TERMINAL_STATES = frozenset(
    {
        OrderState.FILLED,
        OrderState.CANCELLED_HALTED,
        OrderState.CANCELLED_LIMIT_UP,
        OrderState.CANCELLED_LIMIT_DOWN,
        OrderState.CANCELLED_LIQUIDITY,
        OrderState.CANCELLED_INSUFFICIENT_CASH,
        OrderState.CANCELLED_INSUFFICIENT_POSITION,
        OrderState.CANCELLED_MANUAL,
        OrderState.CANCELLED_DATA_MISSING,
        OrderState.EXPIRED,
    }
)

_CANCELLED_STATES = frozenset(
    {
        OrderState.CANCELLED_HALTED,
        OrderState.CANCELLED_LIMIT_UP,
        OrderState.CANCELLED_LIMIT_DOWN,
        OrderState.CANCELLED_LIQUIDITY,
        OrderState.CANCELLED_INSUFFICIENT_CASH,
        OrderState.CANCELLED_INSUFFICIENT_POSITION,
        OrderState.CANCELLED_MANUAL,
        OrderState.CANCELLED_DATA_MISSING,
    }
)


@dataclass(frozen=True)
class PendingOrder:
    """单条待执行订单（不可变）。"""

    id: int
    account_id: int
    signal_id: int | None
    code: str
    name: str
    side: str
    qty: float
    target_price: float
    stop_loss: float | None
    take_profit: float | None
    as_of: str
    match_date: str
    state: OrderState
    fill_price: float | None
    fill_qty: float | None
    cancelled_reason: str | None
    filled_trade_id: int | None
    created_at: str
    updated_at: str


_SCHEMA = """
CREATE TABLE IF NOT EXISTS pending_orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER NOT NULL,
    signal_id       INTEGER,
    code            TEXT NOT NULL,
    name            TEXT NOT NULL DEFAULT '',
    side            TEXT NOT NULL,
    qty             REAL NOT NULL,
    target_price    REAL NOT NULL,
    stop_loss       REAL,
    take_profit     REAL,
    as_of           TEXT NOT NULL,
    match_date      TEXT NOT NULL,
    state           TEXT NOT NULL DEFAULT 'pending',
    fill_price      REAL,
    fill_qty        REAL,
    cancelled_reason TEXT,
    filled_trade_id INTEGER,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pending_state ON pending_orders (state, match_date);
CREATE INDEX IF NOT EXISTS ix_pending_account ON pending_orders (account_id, match_date);
CREATE INDEX IF NOT EXISTS ix_pending_code ON pending_orders (code, match_date);
"""


class PendingOrderStore:
    """SQLite-backed 待执行订单仓库。

    线程安全策略：每次操作独立 :class:`sqlite3.Connection`（与
    :class:`data.watchlist_store.WatchlistStore` 一致），SQLite 自身的
    WAL/锁机制处理并发写入。
    """

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    # --------------------------- 内部工具 --------------------------- #
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)
            conn.commit()

    # --------------------------- 写入 --------------------------- #
    def enqueue(
        self,
        account_id: int,
        code: str,
        name: str,
        side: str,
        qty: float,
        target_price: float,
        match_date: str,
        signal_id: int | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        as_of: str | None = None,
    ) -> PendingOrder:
        """新增一条 PENDING 订单，返回完整 :class:`PendingOrder`。

        :param match_date: 计划撮合日，格式 ``YYYY-MM-DD``，调用方负责
            计算下一交易日。
        :param as_of: 信号生成时间（ISO8601），缺省取 :func:`utils.clock.now_iso`。
        :raises ValueError: 任意参数不合法时抛出，错误消息为中文。
        """
        side_u = (side or "").upper()
        if side_u not in _VALID_SIDES:
            raise ValueError(f"side 必须为 BUY 或 SELL，收到: {side!r}")
        if not isinstance(qty, (int, float)) or qty <= 0:
            raise ValueError(f"qty 必须 > 0，收到: {qty!r}")
        if not isinstance(target_price, (int, float)) or target_price <= 0:
            raise ValueError(
                f"target_price 必须 > 0，收到: {target_price!r}"
            )
        if not isinstance(match_date, str) or not _MATCH_DATE_RE.match(
            match_date
        ):
            raise ValueError(
                f"match_date 必须为 YYYY-MM-DD 格式，收到: {match_date!r}"
            )
        if not code:
            raise ValueError("code 必填")

        ts = now_iso()
        as_of_str = as_of or ts
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                INSERT INTO pending_orders
                    (account_id, signal_id, code, name, side, qty,
                     target_price, stop_loss, take_profit, as_of,
                     match_date, state, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(account_id),
                    int(signal_id) if signal_id is not None else None,
                    str(code),
                    str(name or ""),
                    side_u,
                    float(qty),
                    float(target_price),
                    float(stop_loss) if stop_loss is not None else None,
                    float(take_profit) if take_profit is not None else None,
                    as_of_str,
                    match_date,
                    OrderState.PENDING.value,
                    ts,
                    ts,
                ),
            )
            conn.commit()
            order_id = int(cur.lastrowid or 0)
        order = self.get(order_id)
        assert order is not None  # noqa: S101 — 刚 INSERT 应一定存在
        logger.info(
            "pending_orders.enqueue id=%d account=%d %s %s qty=%s match=%s",
            order.id,
            order.account_id,
            order.side,
            order.code,
            order.qty,
            order.match_date,
        )
        return order

    def mark_filled(
        self,
        order_id: int,
        fill_price: float,
        fill_qty: float,
        filled_trade_id: int,
        partial: bool = False,
    ) -> PendingOrder:
        """把 PENDING 订单标记为成交（FILLED）或部分成交（PARTIAL）。

        :raises ValueError: 订单不存在或当前不在 PENDING 状态。
        """
        existing = self.get(order_id)
        if existing is None:
            raise ValueError(f"订单 id={order_id} 不存在")
        if existing.state != OrderState.PENDING:
            raise ValueError(
                f"订单 id={order_id} 当前状态为 {existing.state.value}，"
                f"无法再次置为成交"
            )
        if not isinstance(fill_price, (int, float)) or fill_price <= 0:
            raise ValueError(f"fill_price 必须 > 0，收到: {fill_price!r}")
        if not isinstance(fill_qty, (int, float)) or fill_qty <= 0:
            raise ValueError(f"fill_qty 必须 > 0，收到: {fill_qty!r}")

        new_state = OrderState.PARTIAL if partial else OrderState.FILLED
        ts = now_iso()
        with closing(self._connect()) as conn:
            conn.execute(
                """
                UPDATE pending_orders
                   SET state = ?, fill_price = ?, fill_qty = ?,
                       filled_trade_id = ?, updated_at = ?
                 WHERE id = ?
                """,
                (
                    new_state.value,
                    float(fill_price),
                    float(fill_qty),
                    int(filled_trade_id),
                    ts,
                    int(order_id),
                ),
            )
            conn.commit()
        order = self.get(order_id)
        assert order is not None  # noqa: S101
        return order

    def mark_cancelled(
        self,
        order_id: int,
        state: OrderState,
        reason: str = "",
    ) -> PendingOrder:
        """把 PENDING 订单标记为取消（必须是 CANCELLED_* 中的某一态）。

        :raises ValueError: 订单不存在 / state 非 CANCELLED_* / 已是终态。
        """
        if not isinstance(state, OrderState) or state not in _CANCELLED_STATES:
            raise ValueError(
                f"state 必须为 CANCELLED_* 之一，收到: {state!r}"
            )
        existing = self.get(order_id)
        if existing is None:
            raise ValueError(f"订单 id={order_id} 不存在")
        if existing.state != OrderState.PENDING:
            raise ValueError(
                f"订单 id={order_id} 当前状态为 {existing.state.value}，"
                f"无法再次取消"
            )

        ts = now_iso()
        with closing(self._connect()) as conn:
            conn.execute(
                """
                UPDATE pending_orders
                   SET state = ?, cancelled_reason = ?, updated_at = ?
                 WHERE id = ?
                """,
                (state.value, str(reason or ""), ts, int(order_id)),
            )
            conn.commit()
        order = self.get(order_id)
        assert order is not None  # noqa: S101
        return order

    def expire_stale(self, before_date: str) -> int:
        """把 ``match_date < before_date`` 且仍在 PENDING 的订单批量置为
        EXPIRED，返回被影响的行数。

        通常由次日开盘撮合脚本在开始前调用，用于清理因周末 / 节假日跨过
        match_date 仍未撮合的孤儿订单。
        """
        if not isinstance(before_date, str) or not _MATCH_DATE_RE.match(
            before_date
        ):
            raise ValueError(
                f"before_date 必须为 YYYY-MM-DD 格式，收到: {before_date!r}"
            )
        ts = now_iso()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                UPDATE pending_orders
                   SET state = ?, updated_at = ?
                 WHERE state = ? AND match_date < ?
                """,
                (
                    OrderState.EXPIRED.value,
                    ts,
                    OrderState.PENDING.value,
                    before_date,
                ),
            )
            conn.commit()
            n = int(cur.rowcount or 0)
        if n:
            logger.info(
                "pending_orders.expire_stale: %d 条订单 match_date<%s 被置为 EXPIRED",
                n,
                before_date,
            )
        return n

    # --------------------------- 读取 --------------------------- #
    def get(self, order_id: int) -> PendingOrder | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM pending_orders WHERE id = ?",
                (int(order_id),),
            ).fetchone()
        return _row_to_order(row) if row else None

    def list(
        self,
        account_id: int | None = None,
        state: OrderState | list[OrderState] | None = None,
        match_date: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[PendingOrder]:
        """多条件查询。按 ``match_date`` 倒序、``id`` 倒序。"""
        sql, params = _build_where(
            account_id=account_id,
            state=state,
            match_date=match_date,
            since=since,
            until=until,
        )
        full = (
            "SELECT * FROM pending_orders"
            + sql
            + " ORDER BY match_date DESC, id DESC LIMIT ? OFFSET ?"
        )
        params.extend([int(limit), int(offset)])
        with closing(self._connect()) as conn:
            rows = conn.execute(full, params).fetchall()
        return [_row_to_order(r) for r in rows]

    def count(self, **kwargs: Any) -> int:
        """与 :meth:`list` 同筛选条件下的总数。"""
        sql, params = _build_where(
            account_id=kwargs.get("account_id"),
            state=kwargs.get("state"),
            match_date=kwargs.get("match_date"),
            since=kwargs.get("since"),
            until=kwargs.get("until"),
        )
        full = "SELECT COUNT(*) AS n FROM pending_orders" + sql
        with closing(self._connect()) as conn:
            row = conn.execute(full, params).fetchone()
        return int(row["n"]) if row else 0

    def list_due_today(
        self, today: str | None = None
    ) -> list[PendingOrder]:
        """次日开盘撮合脚本的入口：今日待撮合的全部 PENDING 订单。

        ``today`` 缺省取 :func:`utils.clock.today_str`。
        """
        target = today or today_str()
        if not _MATCH_DATE_RE.match(target):
            raise ValueError(
                f"today 必须为 YYYY-MM-DD 格式，收到: {target!r}"
            )
        sql = (
            "SELECT * FROM pending_orders "
            "WHERE state = ? AND match_date = ? "
            "ORDER BY id ASC"
        )
        with closing(self._connect()) as conn:
            rows = conn.execute(
                sql, (OrderState.PENDING.value, target)
            ).fetchall()
        return [_row_to_order(r) for r in rows]

    def stats_by_state(
        self, account_id: int | None = None
    ) -> dict[OrderState, int]:
        """按 state 计数，返回 ``{OrderState: count}``，未出现的 state 不在字典中。"""
        sql = "SELECT state, COUNT(*) AS n FROM pending_orders"
        params: list[Any] = []
        if account_id is not None:
            sql += " WHERE account_id = ?"
            params.append(int(account_id))
        sql += " GROUP BY state"
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        out: dict[OrderState, int] = {}
        for r in rows:
            try:
                out[OrderState(r["state"])] = int(r["n"])
            except ValueError:
                # 数据库里出现枚举外的值，记 warning 但不抛
                logger.warning(
                    "pending_orders 出现未知 state=%r，已忽略", r["state"]
                )
        return out

    def clear(self) -> int:
        """**测试 / 维护用** —— 清空整张表，返回删除行数。"""
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM pending_orders")
            conn.commit()
            n = int(cur.rowcount or 0)
        if n:
            logger.warning("PendingOrderStore.clear: 删除 %d 行订单", n)
        return n


# --------------------------- helpers --------------------------- #
def _row_to_order(row: sqlite3.Row) -> PendingOrder:
    return PendingOrder(
        id=int(row["id"]),
        account_id=int(row["account_id"]),
        signal_id=(
            int(row["signal_id"]) if row["signal_id"] is not None else None
        ),
        code=str(row["code"]),
        name=str(row["name"] or ""),
        side=str(row["side"]),
        qty=float(row["qty"]),
        target_price=float(row["target_price"]),
        stop_loss=(
            float(row["stop_loss"]) if row["stop_loss"] is not None else None
        ),
        take_profit=(
            float(row["take_profit"])
            if row["take_profit"] is not None
            else None
        ),
        as_of=str(row["as_of"]),
        match_date=str(row["match_date"]),
        state=OrderState(row["state"]),
        fill_price=(
            float(row["fill_price"])
            if row["fill_price"] is not None
            else None
        ),
        fill_qty=(
            float(row["fill_qty"]) if row["fill_qty"] is not None else None
        ),
        cancelled_reason=(
            str(row["cancelled_reason"])
            if row["cancelled_reason"] is not None
            else None
        ),
        filled_trade_id=(
            int(row["filled_trade_id"])
            if row["filled_trade_id"] is not None
            else None
        ),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _build_where(
    *,
    account_id: int | None,
    state: OrderState | Iterable[OrderState] | None,
    match_date: str | None,
    since: str | None,
    until: str | None,
) -> tuple[str, list[Any]]:
    conds: list[str] = []
    params: list[Any] = []
    if account_id is not None:
        conds.append("account_id = ?")
        params.append(int(account_id))
    if state is not None:
        if isinstance(state, OrderState):
            conds.append("state = ?")
            params.append(state.value)
        else:
            states = list(state)
            if not states:
                # 空列表 → 强制返回空
                conds.append("1 = 0")
            else:
                placeholders = ",".join("?" for _ in states)
                conds.append(f"state IN ({placeholders})")
                params.extend([s.value for s in states])
    if match_date is not None:
        conds.append("match_date = ?")
        params.append(match_date)
    if since is not None:
        conds.append("match_date >= ?")
        params.append(since)
    if until is not None:
        conds.append("match_date <= ?")
        params.append(until)
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    return where, params


# --------------------------- 进程级单例 --------------------------- #
_DEFAULT: PendingOrderStore | None = None


def get_default_store() -> PendingOrderStore:
    """获取默认 store（懒加载）。"""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = PendingOrderStore()
    return _DEFAULT


def reset_default_store() -> None:
    """测试 fixture 用 — 清掉单例，下次 :func:`get_default_store` 返回新实例。"""
    global _DEFAULT
    _DEFAULT = None


__all__ = [
    "OrderState",
    "PendingOrder",
    "PendingOrderStore",
    "DEFAULT_DB_PATH",
    "get_default_store",
    "reset_default_store",
]
