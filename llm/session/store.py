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

-- 板块资金流快照（cron 每日 15:30 / 手动触发写入）
-- 同 (snapshot_date, kind, window, name) UNIQUE，重复入库覆盖最新一份
-- source 列：'east_money' | 'sina'；snapshot 脚本默认只入 east_money 数据，
-- 避免 Sina 的"成交额冒充净流入"污染历史折线
CREATE TABLE IF NOT EXISTS sector_flow_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_date   TEXT NOT NULL,
    kind            TEXT NOT NULL,
    window          TEXT NOT NULL,
    name            TEXT NOT NULL,
    rank            INTEGER NOT NULL,
    change_pct      REAL,
    net_inflow_yi   REAL,
    main_inflow_pct REAL,
    turnover_yi     REAL,
    leader_inflow_stock TEXT,
    source          TEXT NOT NULL DEFAULT 'east_money',
    as_of           TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (snapshot_date, kind, window, name)
);
CREATE INDEX IF NOT EXISTS ix_sector_snap_date_kind_window
    ON sector_flow_snapshots (snapshot_date DESC, kind, window);
CREATE INDEX IF NOT EXISTS ix_sector_snap_name
    ON sector_flow_snapshots (name, kind, window, snapshot_date DESC);

-- AI 板块主线分析历史（POST /api/llm/chat/analyze/sectors 一次落一条）
CREATE TABLE IF NOT EXISTS sector_analysis_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    as_of           TEXT NOT NULL,
    main_theme      TEXT,
    payload         TEXT NOT NULL,
    tokens_in       INTEGER,
    tokens_out      INTEGER,
    cost_yuan       REAL,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_sector_analysis_created
    ON sector_analysis_history (created_at DESC);

-- 板块每日简报（cron 每日 2 次：15:55 盘后 + 08:00 早盘前）
-- 与 sector_analysis_history 区分：
--   - landscape 是 ad-hoc 主题分析，用户主动点
--   - briefing 是日报形态，schedule-driven + 飞书推送 + 含趋势对比字段
CREATE TABLE IF NOT EXISTS sector_briefings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    as_of           TEXT NOT NULL,
    briefing_date   TEXT NOT NULL,            -- YYYY-MM-DD（去重用）
    slot            TEXT NOT NULL,            -- 'morning' | 'evening' | 'manual'
    main_theme      TEXT,
    confidence      INTEGER,
    payload         TEXT NOT NULL,            -- 完整 SectorBriefing JSON
    pushed_at       TEXT,                     -- 飞书推送时间戳；NULL = 未推
    tokens_in       INTEGER,
    tokens_out      INTEGER,
    cost_yuan       REAL,
    created_at      TEXT NOT NULL,
    UNIQUE (briefing_date, slot)              -- 同日同 slot 二次跑覆盖
);
CREATE INDEX IF NOT EXISTS ix_sector_briefings_date
    ON sector_briefings (briefing_date DESC, slot);
CREATE INDEX IF NOT EXISTS ix_sector_briefings_created
    ON sector_briefings (created_at DESC);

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
        """轻量迁移：把老 DB 升级到当前 schema."""
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(nl_strategies)").fetchall()}
        if "dry_run" not in cols:
            conn.execute("ALTER TABLE nl_strategies ADD COLUMN dry_run TEXT")
            logger.info("迁移：nl_strategies 加 dry_run 列")

        # sector_flow_snapshots: 加 turnover_yi / source（双数据源）
        sf_cols = {
            r["name"] for r in conn.execute(
                "PRAGMA table_info(sector_flow_snapshots)"
            ).fetchall()
        }
        if sf_cols:  # 表存在才迁移
            if "turnover_yi" not in sf_cols:
                conn.execute(
                    "ALTER TABLE sector_flow_snapshots ADD COLUMN turnover_yi REAL"
                )
                logger.info("迁移：sector_flow_snapshots 加 turnover_yi 列")
            if "source" not in sf_cols:
                conn.execute(
                    "ALTER TABLE sector_flow_snapshots ADD COLUMN source TEXT "
                    "NOT NULL DEFAULT 'east_money'"
                )
                logger.info("迁移：sector_flow_snapshots 加 source 列")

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

    def batch_delete_analysis(self, analysis_ids: list[int]) -> int:
        """Delete multiple stock analysis records; return actual rowcount."""
        if not analysis_ids:
            return 0
        placeholders = ",".join("?" * len(analysis_ids))
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                f"DELETE FROM stock_analysis_history WHERE id IN ({placeholders})",
                analysis_ids,
            )
            return int(cur.rowcount or 0)

    # ------------------------------------------------------------------ #
    # 板块资金流快照
    # ------------------------------------------------------------------ #
    def save_sector_snapshots(
        self,
        *,
        snapshot_date: str,
        kind: str,
        window: str,
        as_of: str,
        items: list[dict[str, Any]],
        source: str = "east_money",
    ) -> int:
        """批量入库一日一窗口的全部板块；同 (date,kind,window,name) 覆盖.

        :param source: 数据源标签，``"east_money"`` 或 ``"sina"``。Sina
            数据 ``net_inflow_yi=None``、``turnover_yi`` 是成交额，调用方
            (snapshot 脚本) 通常应避免入库 Sina 数据，以保证历史折线纯净。
        :returns: 写入行数
        """
        now = self._now()
        rows: list[tuple[Any, ...]] = []
        for rank_0based, it in enumerate(items):
            rows.append((
                snapshot_date,
                kind,
                window,
                str(it.get("name", "")),
                rank_0based + 1,
                it.get("change_pct"),
                it.get("net_inflow_yi"),
                it.get("main_inflow_pct"),
                it.get("turnover_yi"),
                it.get("leader_inflow_stock"),
                source,
                as_of,
                now,
            ))
        if not rows:
            return 0
        with self._lock, self._connect() as conn:
            conn.executemany(
                "INSERT INTO sector_flow_snapshots("
                "snapshot_date, kind, window, name, rank, change_pct, "
                "net_inflow_yi, main_inflow_pct, turnover_yi, "
                "leader_inflow_stock, source, as_of, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(snapshot_date, kind, window, name) DO UPDATE SET "
                "rank=excluded.rank, change_pct=excluded.change_pct, "
                "net_inflow_yi=excluded.net_inflow_yi, "
                "main_inflow_pct=excluded.main_inflow_pct, "
                "turnover_yi=excluded.turnover_yi, "
                "leader_inflow_stock=excluded.leader_inflow_stock, "
                "source=excluded.source, "
                "as_of=excluded.as_of, created_at=excluded.created_at",
                rows,
            )
        return len(rows)

    def list_sector_history(
        self,
        *,
        name: str,
        kind: str,
        window: str = "today",
        days: int = 20,
    ) -> list[dict[str, Any]]:
        """单板块历史快照（按 snapshot_date 升序，适合画折线）."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT snapshot_date, rank, change_pct, net_inflow_yi, "
                "main_inflow_pct, turnover_yi, leader_inflow_stock, "
                "source, as_of "
                "FROM sector_flow_snapshots "
                "WHERE name = ? AND kind = ? AND window = ? "
                "ORDER BY snapshot_date DESC LIMIT ?",
                (name, kind, window, max(1, days)),
            ).fetchall()
        # 反转成升序方便画图
        return [
            {
                "snapshot_date": str(r["snapshot_date"]),
                "rank": int(r["rank"]) if r["rank"] is not None else None,
                "change_pct": r["change_pct"],
                "net_inflow_yi": r["net_inflow_yi"],
                "main_inflow_pct": r["main_inflow_pct"],
                "turnover_yi": r["turnover_yi"],
                "leader_inflow_stock": r["leader_inflow_stock"],
                "source": r["source"] if "source" in r.keys() else "east_money",
                "as_of": str(r["as_of"]),
            }
            for r in reversed(rows)
        ]

    def list_sector_rotation(
        self,
        *,
        kind: str = "industry",
        window: str = "today",
        baseline_days_ago: int = 5,
        top: int = 10,
    ) -> dict[str, Any]:
        """轮动雷达：今日 rank vs N 天前 rank，找排名变化最大的板块.

        - ``rising``: rank 下降最多（数字变小 = 排名变好）
        - ``falling``: rank 上升最多（数字变大 = 排名变差）
        """
        with self._connect() as conn:
            latest_date_row = conn.execute(
                "SELECT MAX(snapshot_date) AS d FROM sector_flow_snapshots "
                "WHERE kind = ? AND window = ?",
                (kind, window),
            ).fetchone()
            latest = latest_date_row["d"] if latest_date_row else None
            if not latest:
                return {
                    "kind": kind, "window": window,
                    "latest_date": None, "baseline_date": None,
                    "rising": [], "falling": [],
                }
            # 拿不到精确"5 个交易日前"，用 baseline = 当前日 - N 天 之前的
            # 最大 snapshot_date 作近似
            baseline_row = conn.execute(
                "SELECT MAX(snapshot_date) AS d FROM sector_flow_snapshots "
                "WHERE kind = ? AND window = ? "
                "AND snapshot_date <= date(?, ?)",
                (kind, window, latest, f"-{baseline_days_ago} days"),
            ).fetchone()
            baseline = baseline_row["d"] if baseline_row else None
            if not baseline or baseline == latest:
                return {
                    "kind": kind, "window": window,
                    "latest_date": str(latest), "baseline_date": None,
                    "rising": [], "falling": [],
                }
            # 同时拿两份快照，JOIN 计算 delta
            rows = conn.execute(
                "SELECT a.name AS name, a.rank AS rank_now, "
                "b.rank AS rank_prev, a.change_pct AS change_pct, "
                "a.net_inflow_yi AS net_inflow_yi "
                "FROM sector_flow_snapshots a "
                "JOIN sector_flow_snapshots b "
                "  ON a.name = b.name AND a.kind = b.kind AND a.window = b.window "
                "WHERE a.kind = ? AND a.window = ? "
                "AND a.snapshot_date = ? AND b.snapshot_date = ?",
                (kind, window, latest, baseline),
            ).fetchall()
        deltas = []
        for r in rows:
            rn = r["rank_now"]
            rp = r["rank_prev"]
            if rn is None or rp is None:
                continue
            deltas.append({
                "name": str(r["name"]),
                "rank_now": int(rn),
                "rank_prev": int(rp),
                "rank_delta": int(rn) - int(rp),  # 负值 = 上升
                "change_pct": r["change_pct"],
                "net_inflow_yi": r["net_inflow_yi"],
            })
        # 上升：rank_delta 最小（负且大）的 N 个
        rising = sorted(deltas, key=lambda x: x["rank_delta"])[:top]
        # 下降：rank_delta 最大（正且大）的 N 个
        falling = sorted(deltas, key=lambda x: -x["rank_delta"])[:top]
        return {
            "kind": kind,
            "window": window,
            "latest_date": str(latest),
            "baseline_date": str(baseline),
            "rising": rising,
            "falling": falling,
        }

    # ------------------------------------------------------------------ #
    # AI 板块主线分析历史
    # ------------------------------------------------------------------ #
    def save_sector_analysis(self, payload: dict[str, Any]) -> int:
        now = self._now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO sector_analysis_history("
                "as_of, main_theme, payload, tokens_in, tokens_out, "
                "cost_yuan, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    str(payload.get("as_of", "")),
                    payload.get("main_theme"),
                    json.dumps(payload, ensure_ascii=False),
                    payload.get("tokens_in"),
                    payload.get("tokens_out"),
                    payload.get("cost_yuan"),
                    now,
                ),
            )
            return int(cur.lastrowid or 0)

    def list_sector_analysis(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        with self._connect() as conn:
            total_row = conn.execute(
                "SELECT COUNT(*) AS n FROM sector_analysis_history"
            ).fetchone()
            rows = conn.execute(
                "SELECT id, as_of, main_theme, tokens_in, tokens_out, "
                "cost_yuan, created_at FROM sector_analysis_history "
                "ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        items = [
            {
                "id": int(r["id"]),
                "as_of": str(r["as_of"]),
                "main_theme": r["main_theme"],
                "tokens_in": r["tokens_in"],
                "tokens_out": r["tokens_out"],
                "cost_yuan": r["cost_yuan"],
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
        return items, int(total_row["n"])

    def get_sector_analysis(self, analysis_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, payload, created_at FROM sector_analysis_history "
                "WHERE id = ?",
                (analysis_id,),
            ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(str(row["payload"]))
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        data["id"] = int(row["id"])
        data["created_at"] = str(row["created_at"])
        return data

    def delete_sector_analysis(self, analysis_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM sector_analysis_history WHERE id = ?",
                (analysis_id,),
            )
            return (cur.rowcount or 0) > 0

    def batch_delete_sector_analysis(self, analysis_ids: list[int]) -> int:
        """Delete multiple sector analysis records; return actual rowcount."""
        if not analysis_ids:
            return 0
        placeholders = ",".join("?" * len(analysis_ids))
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                f"DELETE FROM sector_analysis_history WHERE id IN ({placeholders})",
                analysis_ids,
            )
            return int(cur.rowcount or 0)

    # ------------------------------------------------------------------ #
    # 板块每日简报 (sector_briefings)
    # ------------------------------------------------------------------ #
    def save_sector_briefing(
        self,
        payload: dict[str, Any],
        *,
        briefing_date: str,
        slot: str,
    ) -> int:
        """落一条简报；同 (briefing_date, slot) 已存在则覆盖（INSERT OR REPLACE）.

        :param payload: 完整 SectorBriefing JSON（含 main_theme/confidence/
            emerging_sectors/... 等字段）
        :param briefing_date: YYYY-MM-DD
        :param slot: 'morning' | 'evening' | 'manual'
        """
        now = self._now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO sector_briefings("
                "as_of, briefing_date, slot, main_theme, confidence, "
                "payload, pushed_at, tokens_in, tokens_out, cost_yuan, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(briefing_date, slot) DO UPDATE SET "
                "as_of=excluded.as_of, main_theme=excluded.main_theme, "
                "confidence=excluded.confidence, payload=excluded.payload, "
                "pushed_at=excluded.pushed_at, tokens_in=excluded.tokens_in, "
                "tokens_out=excluded.tokens_out, cost_yuan=excluded.cost_yuan, "
                "created_at=excluded.created_at",
                (
                    str(payload.get("as_of", "")),
                    briefing_date,
                    slot,
                    payload.get("main_theme"),
                    payload.get("confidence"),
                    json.dumps(payload, ensure_ascii=False),
                    None,  # pushed_at 由 push 流程单独 update
                    payload.get("tokens_in"),
                    payload.get("tokens_out"),
                    payload.get("cost_yuan"),
                    now,
                ),
            )
            rid = int(cur.lastrowid or 0)
        # ON CONFLICT 时 lastrowid 可能为 0 / 已存在行 id；重查一次拿稳定 id
        if rid == 0:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT id FROM sector_briefings WHERE briefing_date=? AND slot=?",
                    (briefing_date, slot),
                ).fetchone()
                if row:
                    rid = int(row["id"])
        return rid

    def list_sector_briefings(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        with self._connect() as conn:
            total_row = conn.execute(
                "SELECT COUNT(*) AS n FROM sector_briefings"
            ).fetchone()
            rows = conn.execute(
                "SELECT id, as_of, briefing_date, slot, main_theme, confidence, "
                "pushed_at, tokens_in, tokens_out, cost_yuan, created_at "
                "FROM sector_briefings ORDER BY briefing_date DESC, "
                "CASE slot WHEN 'evening' THEN 0 WHEN 'morning' THEN 1 ELSE 2 END "
                "LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        items = [
            {
                "id": int(r["id"]),
                "as_of": str(r["as_of"]),
                "briefing_date": str(r["briefing_date"]),
                "slot": str(r["slot"]),
                "main_theme": r["main_theme"],
                "confidence": r["confidence"],
                "pushed_at": r["pushed_at"],
                "tokens_in": r["tokens_in"],
                "tokens_out": r["tokens_out"],
                "cost_yuan": r["cost_yuan"],
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
        return items, int(total_row["n"])

    def get_sector_briefing(self, briefing_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, briefing_date, slot, payload, pushed_at, created_at "
                "FROM sector_briefings WHERE id = ?",
                (briefing_id,),
            ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(str(row["payload"]))
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        data["id"] = int(row["id"])
        data["briefing_date"] = str(row["briefing_date"])
        data["slot"] = str(row["slot"])
        data["pushed_at"] = row["pushed_at"]
        data["created_at"] = str(row["created_at"])
        return data

    def get_latest_sector_briefing(self) -> dict[str, Any] | None:
        """获取最近一条简报（按 briefing_date + slot 排序）."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM sector_briefings "
                "ORDER BY briefing_date DESC, "
                "CASE slot WHEN 'evening' THEN 0 WHEN 'morning' THEN 1 ELSE 2 END "
                "LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return self.get_sector_briefing(int(row["id"]))

    def mark_briefing_pushed(self, briefing_id: int) -> bool:
        """飞书推送成功后调用，写入 pushed_at 时间戳."""
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE sector_briefings SET pushed_at = ? WHERE id = ?",
                (self._now(), briefing_id),
            )
            return (cur.rowcount or 0) > 0

    def delete_sector_briefing(self, briefing_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM sector_briefings WHERE id = ?",
                (briefing_id,),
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
