"""因子历史快照存储 — Sprint 11 §4.8 IC 监控基础.

每日 EOD 阶段把每只标的的研究分（综合分 + 6 个子因子）落库，按
``(date, code, factor_name)`` 唯一约束，便于月底跑 IC 时回看任意区间内
的因子值与对应未来收益做 Spearman 相关。

设计原则：

- **叶子模块**：不引用 broker/research/signals 等业务层，避免循环依赖；
- **风格对齐 ``data/pending_orders.py``**：每次操作独立 connection，
  ``Path | str`` 入参，``frozen dataclass`` 行模型；
- **时间通过 utils.clock**：``created_at`` 走 :func:`utils.clock.now_iso`，
  保证回放/单测可控；
- **IC 计算无关存储细节**：``list_for_factor`` 提供 ``factor_value``
  与 ``date/code`` 的最小集，由 :mod:`research.ic_monitor` 关联日线
  自行算未来收益。

表结构::

    CREATE TABLE factor_history (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        date            TEXT NOT NULL,           -- YYYY-MM-DD
        code            TEXT NOT NULL,
        factor_name     TEXT NOT NULL,           -- trend/momentum/rsi/...
        factor_value    REAL NOT NULL,
        score_total     REAL,                    -- 综合分（snapshot）
        signal          TEXT,                    -- BUY/SELL/HOLD/...
        created_at      TEXT NOT NULL,
        UNIQUE (date, code, factor_name)
    );
"""

from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date as date_type
from pathlib import Path
from typing import Iterable

from utils.clock import now_iso

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "factor_history.db"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class FactorRow:
    """单条因子历史记录（不可变）。"""

    id: int
    date: str
    code: str
    factor_name: str
    factor_value: float
    score_total: float | None
    signal: str | None
    created_at: str


_SCHEMA = """
CREATE TABLE IF NOT EXISTS factor_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    date            TEXT NOT NULL,
    code            TEXT NOT NULL,
    factor_name     TEXT NOT NULL,
    factor_value    REAL NOT NULL,
    score_total     REAL,
    signal          TEXT,
    created_at      TEXT NOT NULL,
    UNIQUE (date, code, factor_name)
);
CREATE INDEX IF NOT EXISTS ix_factor_date ON factor_history (date);
CREATE INDEX IF NOT EXISTS ix_factor_code ON factor_history (code, date);
"""


def _to_date_str(value: date_type | str) -> str:
    """统一日期入参为 ``YYYY-MM-DD`` 字符串。"""
    if isinstance(value, date_type):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, str) and _DATE_RE.match(value):
        return value
    raise ValueError(f"date 必须是 datetime.date 或 YYYY-MM-DD 字符串，收到: {value!r}")


class FactorHistoryStore:
    """SQLite-backed 因子历史快照仓库.

    用法::

        store = FactorHistoryStore()
        store.record_score(today(), "600519", score)
        rows = store.list_for_factor("trend", since, until)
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
    def record_score(
        self,
        date: date_type | str,
        code: str,
        score: "_ScoreLike",
    ) -> int:
        """把一份 :class:`research.scorer.ResearchScore` 拆成多行写入（UPSERT）.

        会写入：

        - 6 行子因子行（``factor_name`` ∈ ``sub_scores`` 字典 keys，
          ``factor_value`` 为各因子归一化分）；
        - 不额外写综合分行，所有行的 ``score_total`` / ``signal`` 字段都填
          ResearchScore 的综合分与 signal，便于直接 ``WHERE factor_name='trend'``
          再串联到当时的整体观点。

        :returns: 实际写入的行数（重复键走 UPSERT，行数仍 = sub_scores 长度）。
        """
        if not code:
            raise ValueError("code 必填")
        date_str = _to_date_str(date)
        sub_scores = getattr(score, "sub_scores", None)
        if not isinstance(sub_scores, dict) or not sub_scores:
            raise ValueError(
                "score 缺少 sub_scores（应为 ResearchScore 实例）"
            )
        score_total = float(getattr(score, "score", 0.0))
        signal_value = getattr(score, "signal", None)
        signal_str = str(signal_value) if signal_value is not None else None

        ts = now_iso()
        rows = [
            (
                date_str,
                str(code),
                str(name),
                float(value),
                score_total,
                signal_str,
                ts,
            )
            for name, value in sub_scores.items()
        ]
        with closing(self._connect()) as conn:
            conn.executemany(
                """
                INSERT INTO factor_history
                    (date, code, factor_name, factor_value,
                     score_total, signal, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (date, code, factor_name) DO UPDATE SET
                    factor_value = excluded.factor_value,
                    score_total  = excluded.score_total,
                    signal       = excluded.signal,
                    created_at   = excluded.created_at
                """,
                rows,
            )
            conn.commit()
        logger.debug(
            "factor_history.record_score date=%s code=%s rows=%d",
            date_str,
            code,
            len(rows),
        )
        return len(rows)

    # --------------------------- 读取 --------------------------- #
    def list_for_factor(
        self,
        factor_name: str,
        since: date_type | str,
        until: date_type | str,
    ) -> list[FactorRow]:
        """按 ``factor_name`` + 日期区间 [since, until]（含两端）取出快照。

        按 ``date`` 升序、``code`` 升序返回。
        """
        if not factor_name:
            raise ValueError("factor_name 必填")
        since_s = _to_date_str(since)
        until_s = _to_date_str(until)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT * FROM factor_history
                 WHERE factor_name = ?
                   AND date >= ?
                   AND date <= ?
                 ORDER BY date ASC, code ASC
                """,
                (factor_name, since_s, until_s),
            ).fetchall()
        return [_row_to_obj(r) for r in rows]

    def list_for_date(self, target_date: date_type | str) -> list[FactorRow]:
        """取某一天的全部因子快照（所有 code × 所有 factor_name）。"""
        date_s = _to_date_str(target_date)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT * FROM factor_history
                 WHERE date = ?
                 ORDER BY code ASC, factor_name ASC
                """,
                (date_s,),
            ).fetchall()
        return [_row_to_obj(r) for r in rows]

    def factor_names(self) -> list[str]:
        """返回表内出现过的所有 ``factor_name``，按字典序。"""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT DISTINCT factor_name FROM factor_history "
                "ORDER BY factor_name ASC"
            ).fetchall()
        return [str(r["factor_name"]) for r in rows]

    def list_for_codes(
        self,
        codes: Iterable[str],
        factor_name: str,
        since: date_type | str,
        until: date_type | str,
    ) -> list[FactorRow]:
        """便捷接口：取 ``codes`` 集合内某因子的区间快照（按 date/code 升序）。"""
        codes_list = [str(c) for c in codes if c]
        if not codes_list:
            return []
        since_s = _to_date_str(since)
        until_s = _to_date_str(until)
        placeholders = ",".join("?" for _ in codes_list)
        sql = (
            f"SELECT * FROM factor_history "
            f"WHERE factor_name = ? AND date >= ? AND date <= ? "
            f"AND code IN ({placeholders}) "
            f"ORDER BY date ASC, code ASC"
        )
        params: list[object] = [factor_name, since_s, until_s, *codes_list]
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_row_to_obj(r) for r in rows]

    def clear(self) -> int:
        """**测试 / 维护用** —— 清空整张表，返回删除行数。"""
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM factor_history")
            conn.commit()
            n = int(cur.rowcount or 0)
        if n:
            logger.warning("FactorHistoryStore.clear: 删除 %d 行", n)
        return n


# --------------------------- 协议定义 --------------------------- #
class _ScoreLike:
    """ResearchScore 的最小协议，仅用于类型说明。

    实际不强制，只要带 ``score`` / ``sub_scores`` / ``signal`` 属性即可。
    """

    score: float
    sub_scores: dict[str, float]
    signal: str


# --------------------------- helpers --------------------------- #
def _row_to_obj(row: sqlite3.Row) -> FactorRow:
    return FactorRow(
        id=int(row["id"]),
        date=str(row["date"]),
        code=str(row["code"]),
        factor_name=str(row["factor_name"]),
        factor_value=float(row["factor_value"]),
        score_total=(
            float(row["score_total"])
            if row["score_total"] is not None
            else None
        ),
        signal=(
            str(row["signal"]) if row["signal"] is not None else None
        ),
        created_at=str(row["created_at"]),
    )


# --------------------------- 进程级单例 --------------------------- #
_DEFAULT: FactorHistoryStore | None = None


def get_default_store() -> FactorHistoryStore:
    """获取默认 store（懒加载）。"""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = FactorHistoryStore()
    return _DEFAULT


def reset_default_store() -> None:
    """测试 fixture 用 — 清掉单例，下次 :func:`get_default_store` 返回新实例。"""
    global _DEFAULT
    _DEFAULT = None


__all__ = [
    "FactorRow",
    "FactorHistoryStore",
    "DEFAULT_DB_PATH",
    "get_default_store",
    "reset_default_store",
]
