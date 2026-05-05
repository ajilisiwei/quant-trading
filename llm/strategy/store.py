"""nl_strategies / nl_strategy_replays 仓库 —— 表已在 SessionStore 建好.

借用同一个 ``data/llm.db`` 即可（事务 / 备份都在同一文件）.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from llm.session.store import get_session_store

logger = logging.getLogger(__name__)


@dataclass
class NLStrategy:
    id: int
    name: str
    description: str
    version: int
    parent_id: int | None
    dsl: dict[str, Any]
    explanation: str | None
    llm_session_id: int | None
    promoted: bool
    archived: bool
    created_at: str
    dry_run: dict[str, Any] | None = None  # Sprint 13: 落库的健康检查结果

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "parent_id": self.parent_id,
            "dsl": self.dsl,
            "explanation": self.explanation,
            "llm_session_id": self.llm_session_id,
            "promoted": self.promoted,
            "archived": self.archived,
            "created_at": self.created_at,
            "strategy_id": self.runtime_id(),
            "dry_run": self.dry_run,
        }

    def runtime_id(self) -> str:
        """注册到 _STRATEGY_REGISTRY 时使用的 id（``dsl_<id>``）."""

        return f"dsl_{self.id}"


@dataclass
class NLStrategyReplay:
    id: int
    strategy_id: int
    start_date: str
    end_date: str
    annual_return: float | None
    max_drawdown: float | None
    sharpe: float | None
    total_trades: int | None
    win_rate: float | None
    artifacts_path: str | None
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "strategy_id": self.strategy_id,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "annual_return": self.annual_return,
            "max_drawdown": self.max_drawdown,
            "sharpe": self.sharpe,
            "total_trades": self.total_trades,
            "win_rate": self.win_rate,
            "artifacts_path": self.artifacts_path,
            "created_at": self.created_at,
        }


class StrategyStore:
    def __init__(self, db_path: Path | str | None = None) -> None:
        # 复用 SessionStore 的 db（共表）
        sess = get_session_store(db_path)
        self.db_path = sess.db_path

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
    # 写
    # ------------------------------------------------------------------ #
    def save_new(
        self,
        *,
        name: str,
        description: str,
        dsl: dict[str, Any],
        explanation: str | None = None,
        llm_session_id: int | None = None,
        parent_id: int | None = None,
        version: int | None = None,
    ) -> NLStrategy:
        if version is None:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) AS v FROM nl_strategies WHERE name = ?",
                    (name,),
                ).fetchone()
                version = int(row["v"] or 0) + 1
        now = self._now()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO nl_strategies("
                "name, description, version, parent_id, dsl, explanation, "
                "llm_session_id, promoted, archived, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?)",
                (
                    name,
                    description,
                    version,
                    parent_id,
                    json.dumps(dsl, ensure_ascii=False),
                    explanation,
                    llm_session_id,
                    now,
                ),
            )
            sid = int(cur.lastrowid or 0)
        return NLStrategy(
            id=sid,
            name=name,
            description=description,
            version=version,
            parent_id=parent_id,
            dsl=dsl,
            explanation=explanation,
            llm_session_id=llm_session_id,
            promoted=False,
            archived=False,
            created_at=now,
        )

    def mark_promoted(self, strategy_id: int, promoted: bool = True) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE nl_strategies SET promoted = ? WHERE id = ?",
                (1 if promoted else 0, strategy_id),
            )

    def update_dsl(self, strategy_id: int, dsl: dict[str, Any]) -> None:
        """整体覆盖 DSL JSON. Sprint 17 用于编辑 applicable_codes 等元字段."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE nl_strategies SET dsl = ? WHERE id = ?",
                (json.dumps(dsl, ensure_ascii=False), strategy_id),
            )

    def save_dry_run(self, strategy_id: int, dry_run: dict[str, Any] | None) -> None:
        """落库 dry-run 结果（Sprint 13），让 GET /strategy/{id} 也能返回."""

        payload = json.dumps(dry_run, ensure_ascii=False) if dry_run else None
        with self._connect() as conn:
            conn.execute(
                "UPDATE nl_strategies SET dry_run = ? WHERE id = ?",
                (payload, strategy_id),
            )

    def archive(self, strategy_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE nl_strategies SET archived = 1 WHERE id = ?",
                (strategy_id,),
            )

    def save_replay(
        self,
        *,
        strategy_id: int,
        start_date: str,
        end_date: str,
        annual_return: float | None = None,
        max_drawdown: float | None = None,
        sharpe: float | None = None,
        total_trades: int | None = None,
        win_rate: float | None = None,
        artifacts_path: str | None = None,
    ) -> NLStrategyReplay:
        now = self._now()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO nl_strategy_replays("
                "strategy_id, start_date, end_date, annual_return, max_drawdown, "
                "sharpe, total_trades, win_rate, artifacts_path, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    strategy_id,
                    start_date,
                    end_date,
                    annual_return,
                    max_drawdown,
                    sharpe,
                    total_trades,
                    win_rate,
                    artifacts_path,
                    now,
                ),
            )
            rid = int(cur.lastrowid or 0)
        return NLStrategyReplay(
            id=rid,
            strategy_id=strategy_id,
            start_date=start_date,
            end_date=end_date,
            annual_return=annual_return,
            max_drawdown=max_drawdown,
            sharpe=sharpe,
            total_trades=total_trades,
            win_rate=win_rate,
            artifacts_path=artifacts_path,
            created_at=now,
        )

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #
    def get(self, strategy_id: int) -> NLStrategy | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM nl_strategies WHERE id = ?", (strategy_id,)
            ).fetchone()
        return _row_to_strategy(row) if row else None

    def list(
        self,
        *,
        archived: bool = False,
        latest_per_name: bool = True,
    ) -> list[NLStrategy]:
        sql = "SELECT * FROM nl_strategies WHERE archived = ? ORDER BY created_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, (1 if archived else 0,)).fetchall()
        items = [_row_to_strategy(r) for r in rows]
        if not latest_per_name:
            return items
        seen: set[str] = set()
        latest: list[NLStrategy] = []
        for s in items:
            if s.name in seen:
                continue
            seen.add(s.name)
            latest.append(s)
        return latest

    def list_versions(self, name: str) -> list[NLStrategy]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM nl_strategies WHERE name = ? ORDER BY version ASC",
                (name,),
            ).fetchall()
        return [_row_to_strategy(r) for r in rows]

    def list_replays(self, strategy_id: int, limit: int = 50) -> list[NLStrategyReplay]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM nl_strategy_replays WHERE strategy_id = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (strategy_id, limit),
            ).fetchall()
        return [_row_to_replay(r) for r in rows]


# ---------------------------------------------------------------------- #
# 行 → 数据类
# ---------------------------------------------------------------------- #
def _row_to_strategy(row: sqlite3.Row) -> NLStrategy:
    try:
        dsl = json.loads(row["dsl"]) if row["dsl"] else {}
    except json.JSONDecodeError:
        dsl = {"_raw": row["dsl"]}
    dry_run: dict[str, Any] | None = None
    raw_dr = row["dry_run"] if "dry_run" in row.keys() else None
    if raw_dr:
        try:
            dry_run = json.loads(raw_dr)
        except json.JSONDecodeError:
            pass
    return NLStrategy(
        id=int(row["id"]),
        name=str(row["name"]),
        description=str(row["description"]),
        version=int(row["version"]),
        parent_id=int(row["parent_id"]) if row["parent_id"] is not None else None,
        dsl=dsl,
        explanation=row["explanation"],
        llm_session_id=int(row["llm_session_id"]) if row["llm_session_id"] is not None else None,
        promoted=bool(row["promoted"]),
        archived=bool(row["archived"]),
        created_at=str(row["created_at"]),
        dry_run=dry_run,
    )


def _row_to_replay(row: sqlite3.Row) -> NLStrategyReplay:
    return NLStrategyReplay(
        id=int(row["id"]),
        strategy_id=int(row["strategy_id"]),
        start_date=str(row["start_date"]),
        end_date=str(row["end_date"]),
        annual_return=row["annual_return"],
        max_drawdown=row["max_drawdown"],
        sharpe=row["sharpe"],
        total_trades=row["total_trades"],
        win_rate=row["win_rate"],
        artifacts_path=row["artifacts_path"],
        created_at=str(row["created_at"]),
    )


# ---------------------------------------------------------------------- #
# 进程级单例
# ---------------------------------------------------------------------- #
_default_store: StrategyStore | None = None


def get_strategy_store() -> StrategyStore:
    global _default_store
    if _default_store is None:
        _default_store = StrategyStore()
    return _default_store
