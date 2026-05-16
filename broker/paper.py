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

from broker.fees import (
    FEE_MODEL_V1,
    FeeModel,
    SlippageModel,
    default_fee_model,
    default_slippage_model,
    v1_fee_model,
)
from broker.protocol import AccountSnapshot, Trade
from data.ashare_rules import ashare_limit_pct, is_st_stock
from risk.types import Position, RiskContext
from utils.clock import today_str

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
    -- T+1：当日买入的部分进 qty 但不进 available_qty；
    -- 第二个交易日开盘前调用 ``release_t1_locks`` 把 qty - available_qty 的差值释放到 available_qty。
    available_qty REAL NOT NULL DEFAULT 0,
    last_buy_date TEXT NOT NULL DEFAULT '',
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
    # v2 → v3：T+1 / 持仓锁定列
    if cols and "available_qty" not in cols:
        conn.execute(
            "ALTER TABLE positions ADD COLUMN available_qty REAL NOT NULL DEFAULT 0"
        )
        # 旧持仓全部视为可卖（不锁定）
        conn.execute("UPDATE positions SET available_qty = qty")
    if cols and "last_buy_date" not in cols:
        conn.execute(
            "ALTER TABLE positions ADD COLUMN last_buy_date TEXT NOT NULL DEFAULT ''"
        )

    # trades
    cols = _table_columns(conn, "trades")
    if cols and "market" not in cols:
        conn.execute("ALTER TABLE trades ADD COLUMN market TEXT NOT NULL DEFAULT 'ASHARE'")
    if cols and "currency" not in cols:
        conn.execute("ALTER TABLE trades ADD COLUMN currency TEXT NOT NULL DEFAULT 'RMB'")
    # Sprint 18 P0-4：印花税 / 过户费 / 滑点 / fee_model_version 4 列
    # 旧数据 fee_model_version=1（仅佣金、无印花税 / 无滑点），新数据写 2
    if cols and "stamp_tax" not in cols:
        conn.execute("ALTER TABLE trades ADD COLUMN stamp_tax REAL NOT NULL DEFAULT 0")
    if cols and "transfer_fee" not in cols:
        conn.execute("ALTER TABLE trades ADD COLUMN transfer_fee REAL NOT NULL DEFAULT 0")
    if cols and "slippage_pct" not in cols:
        conn.execute("ALTER TABLE trades ADD COLUMN slippage_pct REAL NOT NULL DEFAULT 0")
    if cols and "fee_model_version" not in cols:
        conn.execute(
            "ALTER TABLE trades ADD COLUMN fee_model_version INTEGER NOT NULL DEFAULT 1"
        )

    # daily_snapshots
    cols = _table_columns(conn, "daily_snapshots")
    if cols and "currency" not in cols:
        conn.execute("ALTER TABLE daily_snapshots ADD COLUMN currency TEXT NOT NULL DEFAULT 'RMB'")
    # Sprint 18 P0-4：snapshot 也记录使用的 fee_model_version，便于后续诊断
    if cols and "fee_model_version" not in cols:
        conn.execute(
            "ALTER TABLE daily_snapshots ADD COLUMN fee_model_version INTEGER NOT NULL DEFAULT 1"
        )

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
        *,
        fee_model: FeeModel | None = None,
        slippage_model: SlippageModel | None = None,
    ) -> None:
        """模拟券商.

        :param commission: 佣金率（仅 v1 兼容路径用；fee_model 传入后被忽略）。
        :param fee_model: A 股费率模型（默认 v2：佣金 + 印花税 + 过户费 + 5 元最低）。
            传 ``None`` + 默认 commission → 自动构造 v1 仅佣金模型，保证旧测试 / 老
            回测在不传该参数时表现不变（fee_model_version=1）。
        :param slippage_model: 滑点模型（默认 None = 无滑点，保持回测决定性）。
            注意：传 None 时 trades.slippage_pct=0，不影响任何老路径。

        Sprint 18 P0-4 升级：
        - 默认行为不变（不传 fee_model 仍是 v1 仅佣金，等价于历史 commission 参数）
        - 显式传入 ``fee_model=v2_fee_model()`` 后，新写入的 trades:
            commission ≥ 5 元、stamp_tax/transfer_fee 单独存、fee_model_version=2
        - 旧 trade 的 fee_model_version 保持 1（schema 默认值）
        """
        if initial_cash < 0:
            raise ValueError(f"initial_cash 不能为负: {initial_cash}")
        if commission < 0 or commission > 1:
            raise ValueError(f"commission 必须在 [0, 1] 之间: {commission}")

        self.db_path = Path(db_path)
        self.commission = commission  # 兼容字段，v1 路径用
        self.currency = currency
        # 费用 / 滑点模型：未指定时构造 v1 仅佣金（兼容老行为，fee_model_version=1）
        self.fee_model: FeeModel = fee_model or v1_fee_model(commission_rate=commission)
        self.slippage_model: SlippageModel | None = slippage_model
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
        # 走全局 Clock；回放模式下返回虚拟日期
        from utils.clock import now_iso

        return now_iso()

    @staticmethod
    def _today_str() -> str:
        from utils.clock import today_str

        return today_str()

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
                "SELECT code, name, qty, avg_cost, market, currency, available_qty "
                "FROM positions WHERE qty != 0"
            ):
                code = row["code"]
                market = (row["market"] if "market" in row.keys() else None) or "ASHARE"
                currency = (row["currency"] if "currency" in row.keys() else None) or "RMB"
                fq = f"{market}:{code}"
                last_price = prices.get(code, prices.get(fq, row["avg_cost"]))
                qty = float(row["qty"])
                avail = (
                    float(row["available_qty"])
                    if "available_qty" in row.keys() and row["available_qty"] is not None
                    else qty
                )
                out[code] = Position(
                    code=code,
                    name=row["name"],
                    qty=qty,
                    cost=float(row["avg_cost"]),
                    market_value=float(last_price) * qty,
                    market=market,
                    currency=currency,
                    available_qty=avail,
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
            todays_trade_count=self.count_trades_on(),
        )

    def list_trades(self, limit: int = 50, offset: int = 0) -> list[Trade]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, code, name, side, price, qty, commission, "
                "cash_delta, note, submitted_at, market, currency, "
                "stamp_tax, transfer_fee, slippage_pct, fee_model_version "
                "FROM trades "
                "ORDER BY id DESC LIMIT ? OFFSET ?",
                (max(0, limit), max(0, offset)),
            ).fetchall()

        def _opt(r: sqlite3.Row, key: str, default: Any = 0) -> Any:
            """老 schema row 缺列时返回 default."""
            return r[key] if key in r.keys() and r[key] is not None else default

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
                stamp_tax=float(_opt(r, "stamp_tax", 0.0)),
                transfer_fee=float(_opt(r, "transfer_fee", 0.0)),
                slippage_pct=float(_opt(r, "slippage_pct", 0.0)),
                fee_model_version=int(_opt(r, "fee_model_version", FEE_MODEL_V1)),
            )
            for r in rows
        ]

    def count_trades(self) -> int:
        """全表 trades 行数（用于分页 total）."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM trades").fetchone()
            return int(row["n"]) if row else 0

    def count_trades_on(self, date_str: str | None = None) -> int:
        """指定交易日（默认今天）的成交笔数。

        :param date_str: ``YYYY-MM-DD``。``None`` = 今天（按本地时区）。
        """
        if date_str is None:
            date_str = today_str()
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM trades WHERE substr(submitted_at, 1, 10) = ?",
                (date_str,),
            ).fetchone()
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
        prev_close: float | None = None,
        is_halted: bool = False,
        enforce_ashare_rules: bool = True,
    ) -> Trade:
        """模拟下单.

        :param prev_close: 上一交易日收盘价；提供时启用涨跌停拦截
        :param is_halted: 是否停牌；True 时直接拒单
        :param enforce_ashare_rules: True 时启用 A 股交易制度（T+1 / 涨跌停 / 100 股粒度）
        """
        side_norm = side.upper().strip()
        if side_norm not in VALID_SIDES:
            raise InvalidOrder(f"未知的 side: {side!r}")
        qty_f = float(qty)
        if qty_f <= 0:
            raise InvalidOrder(f"qty 必须为正: {qty}")
        if price <= 0:
            raise InvalidOrder(f"price 必须为正: {price}")

        # ── A 股交易制度检查（A 股市场默认开启）── #
        market_norm = market.upper()
        is_ashare = market_norm == "ASHARE"
        if enforce_ashare_rules and is_ashare:
            # 停牌
            if is_halted:
                raise InvalidOrder(f"{code} 当日停牌，订单拒绝")
            # 涨跌停：当 prev_close 提供时校验
            # P0-5: 用 data.ashare_rules.ashare_limit_pct 统一判定
            #   - ST/*ST → ±5%
            #   - 创业板（300/301）/ 科创板（688/689）→ ±20%
            #   - 其他主板 → ±10%
            if prev_close is not None and prev_close > 0:
                limit_pct = ashare_limit_pct(code, name)
                upper = round(prev_close * (1 + limit_pct), 2)
                lower = round(prev_close * (1 - limit_pct), 2)
                if price > upper + 1e-9:
                    raise InvalidOrder(
                        f"{code} {name or ''} 价格 {price:.2f} 超过涨停 "
                        f"{upper:.2f}（{limit_pct*100:.0f}%）"
                    )
                if price < lower - 1e-9:
                    raise InvalidOrder(
                        f"{code} {name or ''} 价格 {price:.2f} 低于跌停 "
                        f"{lower:.2f}（{limit_pct*100:.0f}%）"
                    )
            # 100 股粒度
            if abs(qty_f - round(qty_f / 100) * 100) > 1e-6 or qty_f < 100:
                raise InvalidOrder(
                    f"A 股下单数量必须是 100 的整数倍且 ≥ 100，收到 {qty_f}"
                )

        # ── 滑点：base price → fill price ── #
        slippage_pct: float = 0.0
        fill_price = price
        if self.slippage_model is not None:
            fill_price, slippage_pct = self.slippage_model.fill_price_with_pct(
                code, side_norm, price, name=name,
            )
        gross = fill_price * qty_f

        # ── 费用：佣金 + 印花税（SELL）+ 过户费 ── #
        breakdown = self.fee_model.compute(side_norm, gross)
        commission = breakdown.commission
        stamp_tax = breakdown.stamp_tax
        transfer_fee = breakdown.transfer_fee
        total_fee = breakdown.total

        cash_delta = -(gross + total_fee) if side_norm == "BUY" else (gross - total_fee)
        submitted_at = self._now_iso()
        today_str = self._today_str()

        with self._connect() as conn:
            cash_now = float(
                self._scalar(conn, "SELECT value FROM account WHERE key='cash'") or 0
            )

            if side_norm == "BUY":
                if cash_now + cash_delta < -1e-6:
                    raise InsufficientCash(
                        f"BUY 需要 {gross + total_fee:.2f} 现金，账户仅有 {cash_now:.2f}"
                    )
                # 持仓成本用 fill_price（实际成交价，含滑点）
                self._apply_buy(conn, code, name, qty_f, fill_price, market, currency)
                # T+1：当日买入的部分进 qty 但**不**进 available_qty
                if enforce_ashare_rules and is_ashare:
                    conn.execute(
                        "UPDATE positions SET last_buy_date = ? WHERE code = ?",
                        (today_str, code),
                    )
            else:  # SELL
                pos = conn.execute(
                    "SELECT qty, available_qty FROM positions WHERE code = ?",
                    (code,),
                ).fetchone()
                held = float(pos["qty"]) if pos else 0.0
                # T+1 检查
                if enforce_ashare_rules and is_ashare:
                    avail = float(pos["available_qty"]) if pos else 0.0
                    if avail < qty_f - 1e-9:
                        raise InsufficientPosition(
                            f"SELL 需要 {qty_f:.0f} {code}，可用 {avail:.0f}（持仓 {held:.0f}，"
                            f"差额受 T+1 限制）"
                        )
                else:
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
            # 写流水（含 P0-4 新列：stamp_tax / transfer_fee / slippage_pct /
            # fee_model_version；price 字段写 fill_price 而非 base_price，
            # 表达"实际成交价"，与 cash_delta / cost basis 一致）
            cur = conn.execute(
                "INSERT INTO trades (code, name, side, price, qty, commission, "
                "cash_delta, note, submitted_at, market, currency, "
                "stamp_tax, transfer_fee, slippage_pct, fee_model_version) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    name,
                    side_norm,
                    fill_price,
                    qty_f,
                    commission,
                    cash_delta,
                    note,
                    submitted_at,
                    market,
                    currency,
                    stamp_tax,
                    transfer_fee,
                    slippage_pct,
                    self.fee_model.version,
                ),
            )
            trade_id = int(cur.lastrowid or 0)

        logger.info(
            "成交 %s %s(%s) %s @ %.4f (slip=%+.3f%%) comm=%.4f stamp=%.4f "
            "fee_total=%.4f cash_delta=%+.2f v%d [%s/%s]",
            side_norm,
            name,
            code,
            qty_f,
            fill_price,
            slippage_pct * 100,
            commission,
            stamp_tax,
            total_fee,
            cash_delta,
            self.fee_model.version,
            market,
            currency,
        )
        return Trade(
            id=trade_id,
            code=code,
            name=name,
            side=side_norm,
            price=fill_price,
            qty=qty_f,
            commission=commission,
            cash_delta=cash_delta,
            note=note,
            submitted_at=datetime.fromisoformat(submitted_at),
            market=market,
            currency=currency,
            stamp_tax=stamp_tax,
            transfer_fee=transfer_fee,
            slippage_pct=slippage_pct,
            fee_model_version=self.fee_model.version,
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
        """新建 / 增持持仓.

        T+1：BUY 仅增加 ``qty``，不增加 ``available_qty``——后者由
        :meth:`release_t1_locks` 在次日开盘前调用一次释放。
        """
        existing = conn.execute(
            "SELECT qty, avg_cost FROM positions WHERE code = ?", (code,)
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO positions "
                "(code, name, qty, avg_cost, updated_at, market, currency, "
                "available_qty, last_buy_date) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code, name, qty, price, self._now_iso(),
                    market, currency, 0, "",  # 当日买入全锁定
                ),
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
            "SELECT qty, available_qty FROM positions WHERE code = ?", (code,)
        ).fetchone()
        # 已经在 submit_order 内做过持仓 / available 检查，这里只做更新
        new_qty = float(row["qty"]) - qty
        new_available = float(row["available_qty"]) - qty
        if new_available < 0:
            new_available = 0.0
        # 浮点容差：归零阈值
        if abs(new_qty) < 1e-9:
            conn.execute("DELETE FROM positions WHERE code = ?", (code,))
        else:
            conn.execute(
                "UPDATE positions SET qty = ?, available_qty = ?, updated_at = ? "
                "WHERE code = ?",
                (new_qty, new_available, self._now_iso(), code),
            )

    # ------------------------------------------------------------------ #
    # T+1 释放（次日开盘前调一次）
    # ------------------------------------------------------------------ #
    def release_t1_locks(self, today: str | None = None) -> int:
        """把 ``last_buy_date < today`` 的所有持仓的 ``available_qty`` 设为 ``qty``.

        在每个交易日**开盘前**调用一次（如 ``daily_signal_scan`` 入口、broker.reset
        之后等）。返回受影响的行数。
        """
        today_s = today or self._today_str()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE positions SET available_qty = qty "
                "WHERE last_buy_date = '' OR last_buy_date < ?",
                (today_s,),
            )
            n = cur.rowcount or 0
        if n:
            logger.info("T+1 释放 %d 只持仓的可用数量", n)
        return n

    def take_snapshot(
        self, prices: dict[str, float], date: str | None = None
    ) -> AccountSnapshot:
        """记录今日（或指定日期）的账户净值快照.

        :param prices: ``{code: last_close}``。**强烈建议**包含全部持仓代码 ——
            缺失的代码会用 ``avg_cost`` 兜底估值（与 :meth:`get_positions` 行为一致），
            这会导致连续多日 ``portfolio_value`` 冻结在成本价、市值无变化的假象。
            一旦出现兜底，会按 ``WARNING`` 级别记录缺失的 code 列表，便于排障。
        """
        snap_date = date or self._today_str()
        cash = self.get_cash()
        positions = self.get_positions(prices or {})
        # 价格兜底告警：识别用了 avg_cost 兜底的持仓，避免净值“看似冻结”问题被静默吞掉
        missing = sorted(
            code
            for code, pos in positions.items()
            if (prices or {}).get(code) is None
            and (prices or {}).get(f"{pos.market}:{code}") is None
        )
        if missing:
            logger.warning(
                "take_snapshot(%s) 缺失 %d 只持仓的实时价，按 avg_cost 兜底: %s",
                snap_date,
                len(missing),
                ",".join(missing),
            )
        positions_value = sum(p.market_value for p in positions.values())
        portfolio_value = cash + positions_value

        with self._connect() as conn:
            conn.execute(
                "INSERT INTO daily_snapshots (date, portfolio_value, cash, "
                "positions_value, created_at, currency, fee_model_version) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(date) DO UPDATE SET "
                "portfolio_value = excluded.portfolio_value, "
                "cash = excluded.cash, "
                "positions_value = excluded.positions_value, "
                "created_at = excluded.created_at, "
                "currency = excluded.currency, "
                "fee_model_version = excluded.fee_model_version",
                (
                    snap_date,
                    portfolio_value,
                    cash,
                    positions_value,
                    self._now_iso(),
                    self.currency,
                    self.fee_model.version,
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
