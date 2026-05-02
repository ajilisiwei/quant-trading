"""Watchlist 持久化 — SQLite 单表 (Sprint 4 后续).

历史背景：早期 watchlist 写在 ``config/config.yaml`` 的 ``portfolio.watchlist``
节点，依赖 round-trip YAML 读写。当条目数 > 30 时该方案变得难以维护。

本模块改为单表 SQLite ``data/watchlist.db``：

    CREATE TABLE watchlist (
        code        TEXT PRIMARY KEY,
        name        TEXT NOT NULL DEFAULT '',
        market      TEXT NOT NULL DEFAULT 'ASHARE',
        sector      TEXT NOT NULL DEFAULT '',
        sort_order  INTEGER NOT NULL DEFAULT 0,
        created_at  TEXT NOT NULL DEFAULT (datetime('now'))
    );

迁移策略 — **零配置首次启动**：
- ``WatchlistStore.__init__`` 自动建表；
- 若表为空且 ``config.yaml`` 里有 ``portfolio.watchlist``，自动 seed；
- 后续 DB 是 SOT，``config.yaml`` 不再被任何调用方读写。
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "watchlist.db"
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS watchlist (
    code        TEXT PRIMARY KEY,
    name        TEXT NOT NULL DEFAULT '',
    market      TEXT NOT NULL DEFAULT 'ASHARE',
    sector      TEXT NOT NULL DEFAULT '',
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_watchlist_order ON watchlist (sort_order, code);
"""


class WatchlistError(Exception):
    pass


class NotFoundError(WatchlistError):
    pass


class ConflictError(WatchlistError):
    pass


class WatchlistStore:
    """SQLite-backed watchlist 仓库。线程安全（每次操作独立 connection）。"""

    def __init__(
        self,
        db_path: Path | str = DEFAULT_DB_PATH,
        seed_config: Path | str | None = DEFAULT_CONFIG_PATH,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        # 首次启动 / 表空 → 从 config.yaml seed
        if seed_config is not None and self.count() == 0:
            self._seed_from_config(Path(seed_config))

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)
            conn.commit()

    # ------------------------- seed --------------------------- #
    def _seed_from_config(self, path: Path) -> None:
        if not path.exists():
            return
        try:
            import yaml  # 仅 seed 时需要

            with path.open("r", encoding="utf-8") as fh:
                raw = yaml.safe_load(fh) or {}
        except Exception as exc:  # noqa: BLE001
            logger.warning("seed watchlist 失败 (%s): %s", path, exc)
            return
        portfolio = raw.get("portfolio") if isinstance(raw, dict) else None
        if not isinstance(portfolio, dict):
            return
        wl = portfolio.get("watchlist") or []
        if not isinstance(wl, list):
            return
        seeded = 0
        for i, it in enumerate(wl):
            if not isinstance(it, dict):
                continue
            code = it.get("code")
            if not code:
                continue
            try:
                self.add(
                    code=str(code),
                    name=str(it.get("name", "")),
                    market=str(it.get("market", "ASHARE")).upper(),
                    sector=str(it.get("sector", "")),
                    sort_order=i,
                )
                seeded += 1
            except ConflictError:
                continue
        if seeded:
            logger.info(
                "watchlist DB 首次启动 — 已从 %s seed %d 条", path, seeded
            )

    # ------------------------- 查询 --------------------------- #
    def list_all(self) -> list[dict[str, Any]]:
        """按 sort_order 升序、code 升序返回."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT code, name, market, sector, sort_order "
                "FROM watchlist ORDER BY sort_order ASC, code ASC"
            ).fetchall()
        return [
            {
                "code": r["code"],
                "name": r["name"] or "",
                "market": r["market"] or "ASHARE",
                "sector": r["sector"] or "",
            }
            for r in rows
        ]

    def get(self, code: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT code, name, market, sector, sort_order "
                "FROM watchlist WHERE code = ?",
                (code,),
            ).fetchone()
        if row is None:
            return None
        return {
            "code": row["code"],
            "name": row["name"] or "",
            "market": row["market"] or "ASHARE",
            "sector": row["sector"] or "",
        }

    def count(self) -> int:
        with closing(self._connect()) as conn:
            r = conn.execute("SELECT COUNT(*) AS n FROM watchlist").fetchone()
            return int(r["n"]) if r else 0

    def sectors_map(self) -> dict[str, str]:
        """返回 ``{code: sector}`` 字典（仅 sector 非空的条目）."""
        return {
            it["code"]: it["sector"]
            for it in self.list_all()
            if it["sector"]
        }

    # ------------------------- 写入 --------------------------- #
    def add(
        self,
        code: str,
        name: str = "",
        market: str = "ASHARE",
        sector: str = "",
        sort_order: int | None = None,
    ) -> dict[str, Any]:
        """新增一条；code 重复抛 :class:`ConflictError`."""
        if not code:
            raise WatchlistError("code 必填")
        if sort_order is None:
            # 默认排在最末
            sort_order = self._next_sort_order()
        try:
            with closing(self._connect()) as conn:
                conn.execute(
                    "INSERT INTO watchlist (code, name, market, sector, sort_order) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (code, name, market.upper(), sector, sort_order),
                )
                conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"代码 {code} 已在 watchlist") from exc
        item = self.get(code)
        assert item is not None
        return item

    def remove(self, code: str) -> None:
        """删除单条；不存在抛 :class:`NotFoundError`."""
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM watchlist WHERE code = ?", (code,))
            conn.commit()
        if cur.rowcount == 0:
            raise NotFoundError(f"代码 {code} 不在 watchlist")

    def reorder(self, codes: list[str]) -> None:
        """重排顺序；``codes`` 必须严格包含且仅包含当前所有 code."""
        existing = {it["code"] for it in self.list_all()}
        target = set(codes)
        if existing != target:
            missing = sorted(existing - target)
            extra = sorted(target - existing)
            raise WatchlistError(
                f"重排数组与现有 watchlist 不一致 · missing={missing} extra={extra}"
            )
        with closing(self._connect()) as conn:
            for i, code in enumerate(codes):
                conn.execute(
                    "UPDATE watchlist SET sort_order = ? WHERE code = ?",
                    (i, code),
                )
            conn.commit()

    def update(
        self,
        code: str,
        *,
        name: str | None = None,
        market: str | None = None,
        sector: str | None = None,
    ) -> dict[str, Any]:
        """更新可变字段；code 不在表中抛 :class:`NotFoundError`."""
        if self.get(code) is None:
            raise NotFoundError(f"代码 {code} 不在 watchlist")
        sets: list[str] = []
        vals: list[Any] = []
        if name is not None:
            sets.append("name = ?")
            vals.append(name)
        if market is not None:
            sets.append("market = ?")
            vals.append(market.upper())
        if sector is not None:
            sets.append("sector = ?")
            vals.append(sector)
        if not sets:
            return self.get(code)  # type: ignore[return-value]
        vals.append(code)
        with closing(self._connect()) as conn:
            conn.execute(
                f"UPDATE watchlist SET {', '.join(sets)} WHERE code = ?",
                vals,
            )
            conn.commit()
        item = self.get(code)
        assert item is not None
        return item

    def clear(self) -> int:
        """**测试 / 维护用** —— 清空整张表，返回删除行数."""
        with closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM watchlist")
            conn.commit()
        return int(cur.rowcount or 0)

    # ------------------------- helpers --------------------------- #
    def _next_sort_order(self) -> int:
        with closing(self._connect()) as conn:
            r = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) AS m FROM watchlist"
            ).fetchone()
            return int(r["m"]) + 1


# 进程级单例（与 SignalStore 模式一致）
_DEFAULT: WatchlistStore | None = None


def get_default_store() -> WatchlistStore:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = WatchlistStore()
    return _DEFAULT


def reset_default_store() -> None:
    """测试 fixture 用 — 清掉单例，下次 get 返回新实例."""
    global _DEFAULT
    _DEFAULT = None


__all__ = [
    "WatchlistStore",
    "WatchlistError",
    "NotFoundError",
    "ConflictError",
    "DEFAULT_DB_PATH",
    "get_default_store",
    "reset_default_store",
]
