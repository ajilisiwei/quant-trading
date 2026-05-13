"""LLM 会话存储 —— SQLite 单库 ``data/llm.db``，含 4 张表.

为什么 SQLite：本地单机系统，并发量个位数；多租户改造时再换 PG。

表（首次启动自动建）：

- ``chat_sessions``      —— QA / 策略对话主表
- ``chat_messages``      —— 多轮消息（含 tool_calls / tool_results）
- ``nl_strategies``      —— 自然语言生成的策略（含版本树）
- ``nl_strategy_replays`` —— 每次回放结果记录
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from llm.provider.base import ToolCall

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 数据类
# ---------------------------------------------------------------------- #
SessionKind = str  # "qa" | "strategy_build"


@dataclass
class Session:
    id: int
    title: str
    kind: SessionKind
    related_id: int | None
    archived: bool
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "kind": self.kind,
            "related_id": self.related_id,
            "archived": self.archived,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class StoredMessage:
    id: int
    session_id: int
    role: str
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_yuan: float | None = None
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "role": self.role,
            "content": self.content,
            "tool_calls": [c.to_dict() for c in self.tool_calls],
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_yuan": self.cost_yuan,
            "created_at": self.created_at,
        }


# ---------------------------------------------------------------------- #
# Schema
# ---------------------------------------------------------------------- #
_SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    kind        TEXT NOT NULL,
    related_id  INTEGER,
    archived    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_sessions_kind_archived
    ON chat_sessions (kind, archived, updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    tool_calls      TEXT,
    tool_call_id    TEXT,
    tool_name       TEXT,
    tokens_in       INTEGER,
    tokens_out      INTEGER,
    cost_yuan       REAL,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES chat_sessions(id)
);
CREATE INDEX IF NOT EXISTS ix_messages_session
    ON chat_messages (session_id, id);

CREATE TABLE IF NOT EXISTS nl_strategies (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    description     TEXT NOT NULL,
    version         INTEGER NOT NULL,
    parent_id       INTEGER,
    dsl             TEXT NOT NULL,
    explanation     TEXT,
    llm_session_id  INTEGER,
    promoted        INTEGER NOT NULL DEFAULT 0,
    archived        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    dry_run         TEXT,                 -- Sprint 13: 上次 dry-run 结果 JSON
    UNIQUE (name, version)
);
CREATE INDEX IF NOT EXISTS ix_nl_strategies_parent ON nl_strategies (parent_id);
CREATE INDEX IF NOT EXISTS ix_nl_strategies_archived ON nl_strategies (archived, created_at DESC);

-- AI 个股分析历史（每次成功调 POST /api/llm/chat/analyze 落一条）
-- payload 存完整 StockAnalysis JSON，code/name/sentiment_score 等字段
-- 解构出来用于列表快速展示。
CREATE TABLE IF NOT EXISTS stock_analysis_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    code            TEXT NOT NULL,
    name            TEXT,
    as_of           TEXT NOT NULL,
    sentiment_score INTEGER,
    sentiment_label TEXT,
    operation       TEXT,
    trend           TEXT,
    payload         TEXT NOT NULL,
    tokens_in       INTEGER,
    tokens_out      INTEGER,
    cost_yuan       REAL,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_analysis_history_created
    ON stock_analysis_history (created_at DESC);
CREATE INDEX IF NOT EXISTS ix_analysis_history_code
    ON stock_analysis_history (code, created_at DESC);

CREATE TABLE IF NOT EXISTS nl_strategy_replays (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id     INTEGER NOT NULL,
    start_date      TEXT NOT NULL,
    end_date        TEXT NOT NULL,
    annual_return   REAL,
    max_drawdown    REAL,
    sharpe          REAL,
    total_trades    INTEGER,
    win_rate        REAL,
    artifacts_path  TEXT,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (strategy_id) REFERENCES nl_strategies(id)
);
CREATE INDEX IF NOT EXISTS ix_nl_replays_strategy ON nl_strategy_replays (strategy_id, created_at DESC);
"""


# ---------------------------------------------------------------------- #
# Store
# ---------------------------------------------------------------------- #
class SessionStore:
    """SQLite 仓库 —— 线程安全 (RLock + connection-per-call)."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            self._migrate(conn)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """轻量迁移：把 Sprint 12 已建表的老 DB 升级到 Sprint 13."""
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(nl_strategies)").fetchall()}
        if "dry_run" not in cols:
            conn.execute("ALTER TABLE nl_strategies ADD COLUMN dry_run TEXT")
            logger.info("迁移：nl_strategies 加 dry_run 列")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    # ------------------------------------------------------------------ #
    # Sessions
    # ------------------------------------------------------------------ #
    def create_session(
        self,
        *,
        title: str,
        kind: SessionKind,
        related_id: int | None = None,
    ) -> Session:
        now = self._now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO chat_sessions(title, kind, related_id, archived, created_at, updated_at) "
                "VALUES (?, ?, ?, 0, ?, ?)",
                (title, kind, related_id, now, now),
            )
            sid = cur.lastrowid
        return Session(
            id=int(sid or 0),
            title=title,
            kind=kind,
            related_id=related_id,
            archived=False,
            created_at=now,
            updated_at=now,
        )

    def get_session(self, session_id: int) -> Session | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM chat_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            return _row_to_session(row) if row else None

    def list_sessions(
        self,
        *,
        kind: SessionKind | None = None,
        archived: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Session], int]:
        params: list[Any] = []
        where = ["archived = ?"]
        params.append(1 if archived else 0)
        if kind:
            where.append("kind = ?")
            params.append(kind)
        where_clause = " AND ".join(where)
        with self._connect() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS n FROM chat_sessions WHERE {where_clause}",
                params,
            ).fetchone()
            rows = conn.execute(
                f"SELECT * FROM chat_sessions WHERE {where_clause} "
                f"ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return [_row_to_session(r) for r in rows], int(total_row["n"])

    def archive(self, session_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE chat_sessions SET archived = 1, updated_at = ? WHERE id = ?",
                (self._now(), session_id),
            )

    def delete(self, session_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))

    def rename(self, session_id: int, title: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE chat_sessions SET title = ?, updated_at = ? WHERE id = ?",
                (title, self._now(), session_id),
            )

    def touch(self, session_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
                (self._now(), session_id),
            )

    # ------------------------------------------------------------------ #
    # Messages
    # ------------------------------------------------------------------ #
    def append_message(
        self,
        *,
        session_id: int,
        role: str,
        content: str,
        tool_calls: list[ToolCall] | None = None,
        tool_call_id: str | None = None,
        tool_name: str | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        cost_yuan: float | None = None,
    ) -> StoredMessage:
        now = self._now()
        tc_json = (
            json.dumps([c.to_dict() for c in tool_calls], ensure_ascii=False)
            if tool_calls
            else None
        )
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO chat_messages("
                "session_id, role, content, tool_calls, tool_call_id, tool_name, "
                "tokens_in, tokens_out, cost_yuan, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    role,
                    content,
                    tc_json,
                    tool_call_id,
                    tool_name,
                    tokens_in,
                    tokens_out,
                    cost_yuan,
                    now,
                ),
            )
            mid = cur.lastrowid
            conn.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
                (now, session_id),
            )
        return StoredMessage(
            id=int(mid or 0),
            session_id=session_id,
            role=role,
            content=content,
            tool_calls=list(tool_calls or []),
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_yuan=cost_yuan,
            created_at=now,
        )

    def list_messages(self, session_id: int) -> list[StoredMessage]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        return [_row_to_message(r) for r in rows]

    # ------------------------------------------------------------------ #
    # 成本
    # ------------------------------------------------------------------ #
    def daily_cost_yuan(self, the_date: date | None = None) -> float:
        d = (the_date or datetime.now(timezone.utc).date()).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(cost_yuan), 0) AS total FROM chat_messages "
                "WHERE substr(created_at, 1, 10) = ?",
                (d,),
            ).fetchone()
        return float(row["total"] or 0.0)

    def daily_token_stats(self, the_date: date | None = None) -> dict[str, int | float]:
        d = (the_date or datetime.now(timezone.utc).date()).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(tokens_in), 0) AS tin, "
                "COALESCE(SUM(tokens_out), 0) AS tout, "
                "COALESCE(SUM(cost_yuan), 0) AS cost, "
                "COUNT(*) AS calls FROM chat_messages "
                "WHERE role = 'assistant' AND substr(created_at, 1, 10) = ?",
                (d,),
            ).fetchone()
        return {
            "tokens_in": int(row["tin"] or 0),
            "tokens_out": int(row["tout"] or 0),
            "cost_yuan": float(row["cost"] or 0.0),
            "calls": int(row["calls"] or 0),
        }

    # ------------------------------------------------------------------ #
    # AI 个股分析历史
    # ------------------------------------------------------------------ #
    def save_analysis(self, payload: dict[str, Any]) -> int:
        """保存一条分析记录，``payload`` 是 ``StockAnalysis.model_dump()``."""
        now = self._now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO stock_analysis_history("
                "code, name, as_of, sentiment_score, sentiment_label, "
                "operation, trend, payload, tokens_in, tokens_out, "
                "cost_yuan, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(payload.get("code", "")),
                    payload.get("name"),
                    str(payload.get("as_of", "")),
                    payload.get("sentiment_score"),
                    payload.get("sentiment_label"),
                    payload.get("operation"),
                    payload.get("trend"),
                    json.dumps(payload, ensure_ascii=False),
                    payload.get("tokens_in"),
                    payload.get("tokens_out"),
                    payload.get("cost_yuan"),
                    now,
                ),
            )
            return int(cur.lastrowid or 0)

    def list_analysis_history(
        self,
        *,
        code: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """分页列表，按 ``created_at DESC``. 只取摘要字段，不含 payload.

        附自愈：若某行 ``name`` 为空 / 等于 ``code``（早期版本 _prefetch
        未兜底 stock_names 留下的脏数据），就用 ``data.stock_names.get_name``
        现场补齐并写回 DB（name 列 + payload JSON）。
        """
        where: list[str] = []
        params: list[Any] = []
        if code:
            where.append("code = ?")
            params.append(code)
        where_clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self._connect() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS n FROM stock_analysis_history{where_clause}",
                params,
            ).fetchone()
            rows = conn.execute(
                f"SELECT id, code, name, as_of, sentiment_score, sentiment_label, "
                f"operation, trend, tokens_in, tokens_out, cost_yuan, created_at "
                f"FROM stock_analysis_history{where_clause} "
                f"ORDER BY created_at DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        items = [
            {
                "id": int(r["id"]),
                "code": str(r["code"]),
                "name": r["name"],
                "as_of": str(r["as_of"]),
                "sentiment_score": r["sentiment_score"],
                "sentiment_label": r["sentiment_label"],
                "operation": r["operation"],
                "trend": r["trend"],
                "tokens_in": r["tokens_in"],
                "tokens_out": r["tokens_out"],
                "cost_yuan": r["cost_yuan"],
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
        self._backfill_names(items)
        return items, int(total_row["n"])

    def _backfill_names(self, items: list[dict[str, Any]]) -> None:
        """对 ``name`` 缺失/等于 code 的行做名称回填. 失败静默（仅日志）."""
        needs_fix = [
            it for it in items
            if not it.get("name") or it["name"] == it["code"]
        ]
        if not needs_fix:
            return
        try:
            from data.stock_names import get_name as _resolve_name
        except Exception as exc:  # noqa: BLE001
            logger.warning("backfill: 无法 import stock_names: %s", exc)
            return
        updates: list[tuple[str, int]] = []
        for it in needs_fix:
            try:
                resolved = _resolve_name(it["code"])
            except Exception as exc:  # noqa: BLE001
                logger.debug("backfill get_name(%s) 失败: %s", it["code"], exc)
                continue
            if not resolved or resolved == it["code"]:
                continue
            it["name"] = resolved  # 当次响应也带上修正
            updates.append((resolved, it["id"]))
        if not updates:
            return
        with self._lock, self._connect() as conn:
            for name, rid in updates:
                # 同时修正 payload JSON 里的 name，使详情视图也一致
                row = conn.execute(
                    "SELECT payload FROM stock_analysis_history WHERE id = ?",
                    (rid,),
                ).fetchone()
                new_payload: str | None = None
                if row and row["payload"]:
                    try:
                        data = json.loads(str(row["payload"]))
                        if isinstance(data, dict):
                            data["name"] = name
                            new_payload = json.dumps(data, ensure_ascii=False)
                    except json.JSONDecodeError:
                        new_payload = None
                if new_payload is not None:
                    conn.execute(
                        "UPDATE stock_analysis_history SET name = ?, payload = ? "
                        "WHERE id = ?",
                        (name, new_payload, rid),
                    )
                else:
                    conn.execute(
                        "UPDATE stock_analysis_history SET name = ? WHERE id = ?",
                        (name, rid),
                    )
        logger.info("backfill_names: 修正 %d 条历史名称", len(updates))

    def get_analysis(self, analysis_id: int) -> dict[str, Any] | None:
        """返回完整 ``StockAnalysis`` payload + ``id`` / ``created_at``."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, payload, created_at FROM stock_analysis_history WHERE id = ?",
                (analysis_id,),
            ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(str(row["payload"]))
        except json.JSONDecodeError:
            logger.warning("解析 analysis payload 失败 id=%s", analysis_id)
            return None
        if not isinstance(data, dict):
            return None
        data["id"] = int(row["id"])
        data["created_at"] = str(row["created_at"])
        return data

    def delete_analysis(self, analysis_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM stock_analysis_history WHERE id = ?",
                (analysis_id,),
            )
            return (cur.rowcount or 0) > 0


# ---------------------------------------------------------------------- #
# 行 → 数据类
# ---------------------------------------------------------------------- #
def _row_to_session(row: sqlite3.Row) -> Session:
    return Session(
        id=int(row["id"]),
        title=str(row["title"]),
        kind=str(row["kind"]),
        related_id=int(row["related_id"]) if row["related_id"] is not None else None,
        archived=bool(row["archived"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_message(row: sqlite3.Row) -> StoredMessage:
    raw = row["tool_calls"]
    tcs: list[ToolCall] = []
    if raw:
        try:
            tcs = [ToolCall.from_dict(d) for d in json.loads(raw)]
        except json.JSONDecodeError:
            logger.warning("解析 tool_calls 失败: %s", raw[:200])
    return StoredMessage(
        id=int(row["id"]),
        session_id=int(row["session_id"]),
        role=str(row["role"]),
        content=str(row["content"]),
        tool_calls=tcs,
        tool_call_id=row["tool_call_id"],
        tool_name=row["tool_name"],
        tokens_in=row["tokens_in"],
        tokens_out=row["tokens_out"],
        cost_yuan=row["cost_yuan"],
        created_at=str(row["created_at"]),
    )


# ---------------------------------------------------------------------- #
# 进程级单例
# ---------------------------------------------------------------------- #
_default_store: SessionStore | None = None
_default_store_lock = threading.Lock()


def get_session_store(db_path: Path | str | None = None) -> SessionStore:
    """返回默认 store；首次调用建表."""

    global _default_store
    if _default_store is not None and db_path is None:
        return _default_store
    with _default_store_lock:
        if _default_store is None or db_path is not None:
            from pathlib import Path as _P

            target = _P(db_path) if db_path else _P("data/llm.db")
            _default_store = SessionStore(target)
        return _default_store
