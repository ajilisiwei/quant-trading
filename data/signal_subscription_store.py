"""Signal Subscription 持久化 — 标的 × 策略 订阅关系（Sprint 17）.

设计目的：替代 "自选列表 × 全部 promoted 策略" 笛卡尔积扫描，让用户精细
配置每只标的应用哪些策略才进入扫描范围。

存储：独立 SQLite ``data/signal_subscription.db``::

    CREATE TABLE signal_subscription (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        code            TEXT NOT NULL,
        strategy_id     TEXT NOT NULL,
        kind            TEXT NOT NULL DEFAULT 'both',  -- 'eod' | 'intraday' | 'both'
        enabled         INTEGER NOT NULL DEFAULT 1,
        note            TEXT,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        UNIQUE(code, strategy_id, kind)
    );

向后兼容：表为空时 :func:`resolve_active` 返回空列表，scanner 走 fallback 模式
（自选列表 × 全部默认策略）。
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "signal_subscription.db"

Kind = Literal["eod", "intraday", "both"]
ScanKind = Literal["eod", "intraday"]

VALID_KINDS: tuple[str, ...] = ("eod", "intraday", "both")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS signal_subscription (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    code            TEXT NOT NULL,
    strategy_id     TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'both',
    enabled         INTEGER NOT NULL DEFAULT 1,
    note            TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE(code, strategy_id, kind)
);
CREATE INDEX IF NOT EXISTS ix_subs_kind_enabled ON signal_subscription(kind, enabled);
CREATE INDEX IF NOT EXISTS ix_subs_code ON signal_subscription(code);
"""


class SubscriptionError(Exception):
    pass


class NotFoundError(SubscriptionError):
    pass


class ConflictError(SubscriptionError):
    pass


@dataclass(frozen=True)
class Subscription:
    id: int
    code: str
    strategy_id: str
    kind: Kind
    enabled: bool
    note: str
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "code": self.code,
            "strategy_id": self.strategy_id,
            "kind": self.kind,
            "enabled": self.enabled,
            "note": self.note,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def _now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


def _validate_kind(kind: str) -> str:
    if kind not in VALID_KINDS:
        raise SubscriptionError(
            f"kind 必须是 {VALID_KINDS} 之一，实际: {kind!r}"
        )
    return kind


class SubscriptionStore:
    """SQLite-backed 订阅仓库. 线程安全（每次操作独立 connection）."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)
            conn.commit()

    # ------------------------- 查询 ---------------------------- #
    def count(self) -> int:
        with closing(self._connect()) as conn:
            r = conn.execute(
                "SELECT COUNT(*) AS n FROM signal_subscription"
            ).fetchone()
        return int(r["n"]) if r else 0

    def list_all(
        self,
        *,
        kind: str | None = None,
        code: str | None = None,
        strategy_id: str | None = None,
        enabled: bool | None = None,
    ) -> list[Subscription]:
        sql = "SELECT * FROM signal_subscription WHERE 1=1"
        args: list[Any] = []
        if kind is not None:
            _validate_kind(kind)
            sql += " AND kind = ?"
            args.append(kind)
        if code is not None:
            sql += " AND code = ?"
            args.append(code)
        if strategy_id is not None:
            sql += " AND strategy_id = ?"
            args.append(strategy_id)
        if enabled is not None:
            sql += " AND enabled = ?"
            args.append(1 if enabled else 0)
        sql += " ORDER BY code ASC, strategy_id ASC, kind ASC"
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, args).fetchall()
        return [_row_to_sub(r) for r in rows]

    def get(self, sub_id: int) -> Subscription | None:
        with closing(self._connect()) as conn:
            r = conn.execute(
                "SELECT * FROM signal_subscription WHERE id = ?", (sub_id,)
            ).fetchone()
        return _row_to_sub(r) if r is not None else None

    def resolve_active(self, scan_kind: ScanKind) -> list[Subscription]:
        """返回针对某次扫描（``eod``/``intraday``）启用的所有订阅.

        匹配规则: 当条目 ``kind=both`` 或与 ``scan_kind`` 完全相等时命中.
        ``enabled=0`` 的不返回。
        """
        if scan_kind not in ("eod", "intraday"):
            raise SubscriptionError(
                f"scan_kind 必须 'eod' 或 'intraday'，实际: {scan_kind!r}"
            )
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM signal_subscription "
                "WHERE enabled = 1 AND kind IN ('both', ?) "
                "ORDER BY code ASC, strategy_id ASC",
                (scan_kind,),
            ).fetchall()
        return [_row_to_sub(r) for r in rows]

    def matrix(self) -> dict[str, dict[str, dict[str, Any]]]:
        """矩阵视图: ``{code: {strategy_id: {id, kind, enabled}}}``.

        每个 (code, strategy_id) 可能存在多条 (不同 kind) — 这里把它们按
        kind 聚合到 cell 内: ``{kinds: {eod: True, intraday: False, both: ...}}``。
        前端用这个判断"勾不勾"。
        """
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, code, strategy_id, kind, enabled "
                "FROM signal_subscription"
            ).fetchall()
        out: dict[str, dict[str, dict[str, Any]]] = {}
        for r in rows:
            cell = out.setdefault(r["code"], {}).setdefault(
                r["strategy_id"], {"kinds": {}}
            )
            cell["kinds"][r["kind"]] = {
                "id": int(r["id"]),
                "enabled": bool(r["enabled"]),
            }
        return out

    # ------------------------- 写入 ---------------------------- #
    def upsert(
        self,
        *,
        code: str,
        strategy_id: str,
        kind: str = "both",
        enabled: bool = True,
        note: str = "",
    ) -> Subscription:
        """新增或更新；按 (code, strategy_id, kind) 唯一."""
        if not code:
            raise SubscriptionError("code 必填")
        if not strategy_id:
            raise SubscriptionError("strategy_id 必填")
        _validate_kind(kind)

        now = _now()
        with closing(self._connect()) as conn:
            existing = conn.execute(
                "SELECT id FROM signal_subscription "
                "WHERE code = ? AND strategy_id = ? AND kind = ?",
                (code, strategy_id, kind),
            ).fetchone()
            if existing is not None:
                conn.execute(
                    "UPDATE signal_subscription "
                    "SET enabled = ?, note = ?, updated_at = ? "
                    "WHERE id = ?",
                    (1 if enabled else 0, note, now, existing["id"]),
                )
                sub_id = int(existing["id"])
            else:
                cur = conn.execute(
                    "INSERT INTO signal_subscription "
                    "(code, strategy_id, kind, enabled, note, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        code,
                        strategy_id,
                        kind,
                        1 if enabled else 0,
                        note,
                        now,
                        now,
                    ),
                )
                sub_id = int(cur.lastrowid or 0)
            conn.commit()
        result = self.get(sub_id)
        assert result is not None
        return result

    def update(
        self,
        sub_id: int,
        *,
        enabled: bool | None = None,
        note: str | None = None,
    ) -> Subscription:
        cur = self.get(sub_id)
        if cur is None:
            raise NotFoundError(f"订阅 id={sub_id} 不存在")
        sets: list[str] = []
        vals: list[Any] = []
        if enabled is not None:
            sets.append("enabled = ?")
            vals.append(1 if enabled else 0)
        if note is not None:
            sets.append("note = ?")
            vals.append(note)
        if not sets:
            return cur
        sets.append("updated_at = ?")
        vals.append(_now())
        vals.append(sub_id)
        with closing(self._connect()) as conn:
            conn.execute(
                f"UPDATE signal_subscription SET {', '.join(sets)} WHERE id = ?",
                vals,
            )
            conn.commit()
        result = self.get(sub_id)
        assert result is not None
        return result

    def delete(self, sub_id: int) -> None:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "DELETE FROM signal_subscription WHERE id = ?", (sub_id,)
            )
            conn.commit()
        if cur.rowcount == 0:
            raise NotFoundError(f"订阅 id={sub_id} 不存在")

    def delete_by_key(
        self,
        *,
        code: str,
        strategy_id: str,
        kind: str,
    ) -> bool:
        """按 (code, strategy_id, kind) 删除. 不存在返回 False."""
        _validate_kind(kind)
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "DELETE FROM signal_subscription "
                "WHERE code = ? AND strategy_id = ? AND kind = ?",
                (code, strategy_id, kind),
            )
            conn.commit()
        return cur.rowcount > 0

    def bulk_apply(
        self,
        operations: list[dict[str, Any]],
    ) -> dict[str, int]:
        """批量应用. 每条 ``{op: 'upsert'|'delete', code, strategy_id, kind, ...}``.

        返回 ``{upserted, deleted, errors}`` 计数. 单条失败不阻塞其他操作.
        """
        upserted = deleted = errors = 0
        for op in operations:
            try:
                action = op.get("op")
                if action == "upsert":
                    self.upsert(
                        code=str(op["code"]),
                        strategy_id=str(op["strategy_id"]),
                        kind=str(op.get("kind", "both")),
                        enabled=bool(op.get("enabled", True)),
                        note=str(op.get("note", "")),
                    )
                    upserted += 1
                elif action == "delete":
                    if "id" in op:
                        self.delete(int(op["id"]))
                    else:
                        ok = self.delete_by_key(
                            code=str(op["code"]),
                            strategy_id=str(op["strategy_id"]),
                            kind=str(op.get("kind", "both")),
                        )
                        if not ok:
                            errors += 1
                            continue
                    deleted += 1
                else:
                    errors += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("bulk_apply 单条失败 op=%s: %s", op, exc)
                errors += 1
        return {"upserted": upserted, "deleted": deleted, "errors": errors}

    def import_defaults(
        self,
        *,
        codes: list[str],
        strategy_ids: list[str],
        kind: str = "both",
        skip_existing: bool = True,
    ) -> int:
        """一键将 ``codes × strategy_ids`` 写入订阅表 (全部 enabled=1).

        :param skip_existing: 已存在 (code, strategy_id, kind) 时跳过 (不覆盖
            原 enabled / note)；False 则强制 enabled=1 覆盖.
        :returns: 新增条数 (skip 不计入).
        """
        _validate_kind(kind)
        added = 0
        for c in codes:
            for sid in strategy_ids:
                if skip_existing:
                    existing = self.list_all(
                        code=c, strategy_id=sid, kind=kind
                    )
                    if existing:
                        continue
                self.upsert(
                    code=c, strategy_id=sid, kind=kind, enabled=True, note=""
                )
                added += 1
        return added

    def clear(self) -> int:
        """**测试用** — 清空整张表，返回删除行数."""
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM signal_subscription")
            conn.commit()
        return int(cur.rowcount or 0)


def _row_to_sub(row: sqlite3.Row) -> Subscription:
    return Subscription(
        id=int(row["id"]),
        code=str(row["code"]),
        strategy_id=str(row["strategy_id"]),
        kind=str(row["kind"]),  # type: ignore[arg-type]
        enabled=bool(row["enabled"]),
        note=str(row["note"] or ""),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


# 进程级单例（与其它 store 一致）
_DEFAULT: SubscriptionStore | None = None


def get_default_store() -> SubscriptionStore:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = SubscriptionStore()
    return _DEFAULT


def reset_default_store() -> None:
    """测试 fixture 用 — 清掉单例，下次 get 返回新实例."""
    global _DEFAULT
    _DEFAULT = None


__all__ = [
    "SubscriptionStore",
    "Subscription",
    "SubscriptionError",
    "NotFoundError",
    "ConflictError",
    "VALID_KINDS",
    "DEFAULT_DB_PATH",
    "get_default_store",
    "reset_default_store",
]
