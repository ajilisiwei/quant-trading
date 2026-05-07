"""信号历史 SQLite 持久化 — Sprint 2 升级.

设计原则：
- **可选启用**：进程缓存（``api.state.SCAN_CACHE``）依然作主路径，store 只追加历史。
- **无外键约束**：单表 ``signals`` 即可，run 元信息直接打平到每行（``run_at``）。
- **轻量**：单文件 SQLite，无依赖，外部读取直接 ``sqlite3 data/signals.db``。
- **路径与 PaperBroker 一致**：``data/`` 下，``.gitignore`` 已忽略 ``*.db``。

表结构::

    CREATE TABLE signals (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id          TEXT    NOT NULL,
        run_at          TEXT    NOT NULL,        -- ISO8601 (秒级)
        type            TEXT    NOT NULL,        -- BUY / SELL / HOLD
        code            TEXT    NOT NULL,
        name            TEXT,
        price           REAL,
        date            TEXT,                    -- 触发日期 (YYYY-MM-DD)
        strategy        TEXT,
        reason          TEXT,
        risk_rule       TEXT,                    -- NULL = 放行
        risk_reason     TEXT,
        blocked         INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX ix_signals_run_at ON signals (run_at DESC);
    CREATE INDEX ix_signals_code ON signals (code);
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from utils.clock import now_iso

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "signals.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT    NOT NULL,
    run_at          TEXT    NOT NULL,
    type            TEXT    NOT NULL,
    code            TEXT    NOT NULL,
    name            TEXT,
    price           REAL,
    date            TEXT,
    strategy        TEXT,
    reason          TEXT,
    risk_rule       TEXT,
    risk_reason     TEXT,
    blocked         INTEGER NOT NULL DEFAULT 0,
    -- Phase D · 决策辅助
    stop_loss       REAL,
    take_profit     REAL,
    suggested_qty   INTEGER,
    -- Phase D · 事后表现追踪（cron 回填）
    forward_return_5d  REAL,
    forward_return_10d REAL,
    forward_return_20d REAL,
    -- Sprint 3 · P1-12 半自动审核
    decision        TEXT,      -- 'approve' / 'reject' / NULL（待审核）
    decided_at      TEXT,
    decision_note   TEXT,
    -- Sprint 16 · 区分日线 EOD vs 盘中 intraday 信号
    kind            TEXT NOT NULL DEFAULT 'eod',
    granularity     TEXT,  -- 仅 intraday 写入，记录粒度（5min/15min/...）
    -- Sprint 18 · 已读管理（与 decision 正交：已读 != 已决策）
    read_at         TEXT   -- ISO8601；NULL = 未读；写 decision 时同步写
);
CREATE INDEX IF NOT EXISTS ix_signals_run_at ON signals (run_at DESC);
CREATE INDEX IF NOT EXISTS ix_signals_code   ON signals (code);
CREATE INDEX IF NOT EXISTS ix_signals_dedup
    ON signals (code, type, strategy, run_at);
"""

# 依赖 ALTER 之后才存在的列，必须 migrate 后再建。
_POST_MIGRATE_SCHEMA = """
CREATE INDEX IF NOT EXISTS ix_signals_decision ON signals (decision);
CREATE INDEX IF NOT EXISTS ix_signals_read_at  ON signals (read_at);
"""


class SignalStore:
    """信号历史 SQLite 仓库.

    用法::

        store = SignalStore()
        run_id = store.record_run(passed=[...], blocked=[...])
        rows = store.list_signals(limit=100)
    """

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    # --------------------------- 初始化 --------------------------- #
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            self._migrate(conn)
            # 部分索引依赖 migrate 之后才存在的列
            conn.executescript(_POST_MIGRATE_SCHEMA)

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """旧 DB 加 Phase D 列（幂等）。"""
        cols = {
            r["name"]
            for r in conn.execute("PRAGMA table_info(signals)").fetchall()
        }
        for col, ddl in (
            ("stop_loss", "REAL"),
            ("take_profit", "REAL"),
            ("suggested_qty", "INTEGER"),
            ("forward_return_5d", "REAL"),
            ("forward_return_10d", "REAL"),
            ("forward_return_20d", "REAL"),
            # Sprint 3 · P1-12
            ("decision", "TEXT"),
            ("decided_at", "TEXT"),
            ("decision_note", "TEXT"),
            # Sprint 16
            ("kind", "TEXT NOT NULL DEFAULT 'eod'"),
            ("granularity", "TEXT"),
            # Sprint 18 · 已读
            ("read_at", "TEXT"),
        ):
            if col not in cols:
                # NOT NULL DEFAULT 在 SQLite ALTER TABLE 里需要 default 字面量；
                # 这里 'eod' 字面量已带在 ddl 里，可直接执行
                conn.execute(f"ALTER TABLE signals ADD COLUMN {col} {ddl}")

    # --------------------------- 写入 --------------------------- #
    def record_run(
        self,
        passed: Iterable[dict[str, Any]],
        blocked: Iterable[dict[str, Any]],
        run_id: str | None = None,
        run_at: str | None = None,
        dedup_window_days: int = 0,
        kind: str = "eod",
        granularity: str | None = None,
    ) -> str:
        """落库一次扫描结果。返回 ``run_id``（UUID4）。

        :param dedup_window_days: > 0 时启用去重 — 若 ``window`` 天内同 code/type/strategy
            已落过，本次跳过该信号（防止连续 N 天金叉重复推送）。0 = 不去重。
        :param kind: ``"eod"`` 日线 EOD / ``"intraday"`` 盘中分钟级
        :param granularity: 仅 ``kind="intraday"`` 时填，``"5min"`` / ``"15min"`` 等

        失败时记 warning 但不抛 — store 是辅助路径，不阻断主流程。
        """
        rid = run_id or uuid.uuid4().hex[:12]
        ts = run_at or now_iso()
        rows = [
            (rid, ts, sig, False) for sig in passed
        ] + [
            (rid, ts, sig, True) for sig in blocked
        ]
        if dedup_window_days > 0:
            rows = self._dedup_rows(rows, dedup_window_days)
        if not rows:
            return rid
        try:
            with self._connect() as conn:
                conn.executemany(
                    """
                    INSERT INTO signals
                        (run_id, run_at, type, code, name, price, date,
                         strategy, reason, risk_rule, risk_reason, blocked,
                         stop_loss, take_profit, suggested_qty,
                         kind, granularity)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            rid,
                            ts,
                            str(sig.get("type") or "HOLD"),
                            str(sig.get("code") or ""),
                            sig.get("name"),
                            _to_float(sig.get("price")),
                            sig.get("date"),
                            sig.get("strategy"),
                            sig.get("reason"),
                            sig.get("risk_rule"),
                            sig.get("risk_reason"),
                            1 if blocked_flag else 0,
                            _to_float(sig.get("stop_loss")),
                            _to_float(sig.get("take_profit")),
                            _to_int(sig.get("suggested_qty")),
                            kind,
                            granularity,
                        )
                        for (rid, ts, sig, blocked_flag) in rows
                    ],
                )
        except sqlite3.Error as exc:  # noqa: BLE001
            logger.warning("写入 signals 历史失败: %s", exc)
        return rid

    def _dedup_rows(
        self,
        rows: list[tuple[str, str, dict[str, Any], bool]],
        window_days: int,
    ) -> list[tuple[str, str, dict[str, Any], bool]]:
        """从 rows 里剔除"近 N 日已存在 (code, type, strategy)"的项。"""
        if not rows:
            return rows
        from datetime import timedelta

        try:
            run_at_str = rows[0][1]
            run_at_dt = datetime.fromisoformat(run_at_str)
        except Exception:  # noqa: BLE001
            return rows
        cutoff = (run_at_dt - timedelta(days=window_days)).isoformat(
            timespec="seconds"
        )
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    "SELECT code, type, strategy FROM signals "
                    "WHERE run_at >= ? AND blocked = 0",
                    (cutoff,),
                )
                seen = {
                    (r["code"], r["type"], r["strategy"])
                    for r in cur.fetchall()
                }
        except sqlite3.Error:
            return rows
        out = []
        for rid, ts, sig, blocked_flag in rows:
            key = (
                str(sig.get("code") or ""),
                str(sig.get("type") or "HOLD"),
                sig.get("strategy"),
            )
            if not blocked_flag and key in seen:
                logger.info(
                    "去重跳过 [%s] %s %s（%d 日内已推送）",
                    key[2], key[1], key[0], window_days,
                )
                continue
            out.append((rid, ts, sig, blocked_flag))
            seen.add(key)
        return out

    # --------------------------- 读取 --------------------------- #
    def list_signals(
        self,
        limit: int = 200,
        offset: int = 0,
        type_filter: str | None = None,
        code: str | None = None,
        blocked: bool | None = None,
        since: str | None = None,
        kind: str | None = None,
        read_status: str | None = None,
    ) -> list[dict[str, Any]]:
        """查询历史信号，按 ``run_at`` 倒序.

        :param type_filter: BUY / SELL / HOLD（None=全部）
        :param code: 精确匹配
        :param blocked: True/False/None
        :param since: ``YYYY-MM-DD`` 起始日（含）
        :param kind: ``"eod"`` / ``"intraday"`` / ``None``（全部）
        :param read_status: ``"unread"`` / ``"read"`` / ``"decided"`` / ``None``
            - unread: read_at IS NULL
            - read:   read_at IS NOT NULL AND decision IS NULL（已读未决策）
            - decided: decision IS NOT NULL
        """
        conds: list[str] = []
        params: list[Any] = []
        if type_filter:
            conds.append("type = ?")
            params.append(type_filter)
        if code:
            conds.append("code = ?")
            params.append(code)
        if blocked is not None:
            conds.append("blocked = ?")
            params.append(1 if blocked else 0)
        if since:
            conds.append("run_at >= ?")
            params.append(since)
        if kind:
            conds.append("kind = ?")
            params.append(kind)
        if read_status == "unread":
            conds.append("read_at IS NULL")
        elif read_status == "read":
            conds.append("read_at IS NOT NULL AND decision IS NULL")
        elif read_status == "decided":
            conds.append("decision IS NOT NULL")
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        sql = f"""
            SELECT * FROM signals
            {where}
            ORDER BY run_at DESC, id DESC
            LIMIT ? OFFSET ?
        """
        params.extend([int(limit), int(offset)])
        with self._connect() as conn:
            cur = conn.execute(sql, params)
            return [_row_to_dict(r) for r in cur.fetchall()]

    def count(self, **kwargs: Any) -> int:
        """与 ``list_signals`` 同筛选条件的 total."""
        conds: list[str] = []
        params: list[Any] = []
        if kwargs.get("type_filter"):
            conds.append("type = ?")
            params.append(kwargs["type_filter"])
        if kwargs.get("code"):
            conds.append("code = ?")
            params.append(kwargs["code"])
        if kwargs.get("blocked") is not None:
            conds.append("blocked = ?")
            params.append(1 if kwargs["blocked"] else 0)
        if kwargs.get("since"):
            conds.append("run_at >= ?")
            params.append(kwargs["since"])
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        with self._connect() as conn:
            cur = conn.execute(
                f"SELECT COUNT(*) AS n FROM signals {where}", params
            )
            row = cur.fetchone()
            return int(row["n"]) if row else 0

    def clear(self) -> int:
        """**危险操作** —— 清空整个 signals 表，返回删除的行数."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM signals")
            n = cur.rowcount or 0
        logger.warning("SignalStore.clear: 删除 %d 行历史信号", n)
        return int(n)

    # --------------------------- 决策（P1-12 半自动审核） --------------------------- #
    def record_decision(
        self,
        signal_id: int,
        decision: str,
        note: str = "",
        decided_at: str | None = None,
    ) -> bool:
        """对单条信号写入审核结果（approve / reject）。

        写 decision 时同步写 ``read_at``（已决策必已读）。

        :returns: 是否更新成功（False = signal_id 不存在）。
        """
        if decision not in ("approve", "reject"):
            raise ValueError(f"非法 decision: {decision!r}")
        ts = decided_at or now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE signals SET decision=?, decided_at=?, "
                "decision_note=?, read_at=COALESCE(read_at, ?) "
                "WHERE id=?",
                (decision, ts, note, ts, int(signal_id)),
            )
            return cur.rowcount > 0

    # --------------------------- 已读管理（Sprint 18） --------------------------- #
    def mark_read(self, signal_ids: Iterable[int], read_at: str | None = None) -> int:
        """批量标已读；已经读过的不会被覆盖时间戳（保留首次已读时间）.

        :returns: 实际新标记的行数（已读过的不计）。
        """
        ids = [int(i) for i in signal_ids]
        if not ids:
            return 0
        ts = read_at or now_iso()
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE signals SET read_at = ? "
                f"WHERE id IN ({placeholders}) AND read_at IS NULL",
                (ts, *ids),
            )
            return int(cur.rowcount or 0)

    def mark_unread(self, signal_ids: Iterable[int]) -> int:
        """撤销已读（清空 read_at）。已决策的信号也允许撤销，便于人工复核."""
        ids = [int(i) for i in signal_ids]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE signals SET read_at = NULL "
                f"WHERE id IN ({placeholders})",
                ids,
            )
            return int(cur.rowcount or 0)

    def mark_all_read_today(
        self,
        target_date_iso: str | None = None,
        kind: str | None = None,
        read_at: str | None = None,
    ) -> int:
        """把"今天还未读"的信号一次性全标已读，用于 "全部已读" 按钮.

        :param target_date_iso: 默认今天（按 ``date`` 字段，不是 ``run_at``）。
        :param kind: 限定 ``"eod"`` / ``"intraday"`` / None=全部
        :returns: 实际更新的行数。
        """
        from utils.clock import today as clock_today

        target = target_date_iso or clock_today().isoformat()
        ts = read_at or now_iso()
        conds = ["read_at IS NULL", "date = ?"]
        params: list[Any] = [target]
        if kind:
            conds.append("kind = ?")
            params.append(kind)
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE signals SET read_at = ? "
                f"WHERE {' AND '.join(conds)}",
                (ts, *params),
            )
            return int(cur.rowcount or 0)

    def count_unread(
        self,
        target_date_iso: str | None = None,
        kind: str | None = None,
    ) -> int:
        """返回今天（或指定日）未读信号条数."""
        from utils.clock import today as clock_today

        target = target_date_iso or clock_today().isoformat()
        conds = ["read_at IS NULL", "date = ?"]
        params: list[Any] = [target]
        if kind:
            conds.append("kind = ?")
            params.append(kind)
        with self._connect() as conn:
            cur = conn.execute(
                f"SELECT COUNT(*) AS n FROM signals "
                f"WHERE {' AND '.join(conds)}",
                params,
            )
            row = cur.fetchone()
            return int(row["n"]) if row else 0

    def list_pending(
        self,
        limit: int = 50,
        type_filter: str | None = "BUY",
    ) -> list[dict[str, Any]]:
        """待审核信号 = 放行 + 未做决策；默认仅看 BUY（执行需要确认的方向）。"""
        conds = ["blocked = 0", "decision IS NULL"]
        params: list[Any] = []
        if type_filter:
            conds.append("type = ?")
            params.append(type_filter)
        sql = (
            "SELECT * FROM signals WHERE "
            + " AND ".join(conds)
            + " ORDER BY run_at DESC, id DESC LIMIT ?"
        )
        params.append(int(limit))
        with self._connect() as conn:
            cur = conn.execute(sql, params)
            return [_row_to_dict(r) for r in cur.fetchall()]

    def get_signal(self, signal_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            cur = conn.execute(
                "SELECT * FROM signals WHERE id = ?", (int(signal_id),)
            )
            row = cur.fetchone()
            return _row_to_dict(row) if row else None

    def list_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        """近 N 次扫描的元信息（按 run_id 聚合）."""
        with self._connect() as conn:
            cur = conn.execute(
                """
                SELECT
                    run_id,
                    MAX(run_at)  AS run_at,
                    COUNT(*)     AS total,
                    SUM(CASE WHEN blocked = 0 THEN 1 ELSE 0 END) AS passed,
                    SUM(CASE WHEN blocked = 1 THEN 1 ELSE 0 END) AS blocked
                FROM signals
                GROUP BY run_id
                ORDER BY run_at DESC
                LIMIT ?
                """,
                (int(limit),),
            )
            return [dict(r) for r in cur.fetchall()]


# --------------------------- helpers --------------------------- #
def _to_int(v: Any) -> int | None:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _to_float(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["blocked"] = bool(d.get("blocked"))
    return d


# 进程级单例（mirror SCAN_CACHE）
_DEFAULT: SignalStore | None = None


def get_default_store() -> SignalStore:
    """获取默认 store；首次调用时初始化（懒加载）。"""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = SignalStore()
    return _DEFAULT


# ---------------------------------------------------------------------- #
# 当日同组合去重（共享 helper, daily / intraday scanner 都用）
# ---------------------------------------------------------------------- #
def dedup_today_signals(
    sigs: Iterable[dict[str, Any]],
    target_date_iso: str,
    kind: str,
) -> list[dict[str, Any]]:
    """同一交易日内 ``(code, type, strategy)`` 只保留首发，后续重复触发剔除.

    匹配口径：用 ``signal.date`` 字段（业务日期）而非 ``run_at``（写入墙钟时间），
    因为回放/休市日联调时 record_run 写入的 run_at 来自 VirtualClock，
    可能与今天的墙钟不在同一日 → 用 sig.date 精确匹配业务日期.

    :param sigs: 待去重的信号 dict 列表
    :param target_date_iso: 当前业务日期 ``YYYY-MM-DD``
    :param kind: ``"eod"`` / ``"intraday"``，按此过滤已落库的对照集
    """
    sigs_list = list(sigs)
    if not sigs_list:
        return []
    seen: set[tuple[str, str, str]] = set()
    try:
        store = get_default_store()
        prior_rows = store.list_signals(kind=kind, since=target_date_iso)
        for r in prior_rows:
            sig_date = str(r.get("date") or "")
            if sig_date != target_date_iso:
                continue
            seen.add(
                (
                    str(r.get("code") or ""),
                    str(r.get("type") or "HOLD"),
                    str(r.get("strategy") or ""),
                )
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("当日去重查询失败（视为不去重）: %s", exc)
        return list(sigs_list)

    out: list[dict[str, Any]] = []
    for s in sigs_list:
        key = (
            str(s.get("code") or ""),
            str(s.get("type") or "HOLD"),
            str(s.get("strategy") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out
