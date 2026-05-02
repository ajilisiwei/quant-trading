"""多账户管理 — 在 :class:`PaperBroker` 之上做组合层.

设计选型：
- **不**改 PaperBroker 内部 schema（避免大量历史代码 / 测试改动）。
- 每个账户用**独立 SQLite 文件**（``data/accounts/{account_id}.db``）。
- 顶层有一个轻量 registry DB（``data/accounts.db``）记录账户元信息：
  id / name / initial_cash / strategy_id / description / created_at / archived。
- :class:`AccountManager` 负责：创建 / 列表 / 获取 / 重置 / 归档 / 删除。

为什么这样设计：
- 复用 PaperBroker 全部既有功能（持仓、流水、T+1、风控接入）。
- 不同账户彻底物理隔离，重置一个不影响其他。
- 支持「策略账户 + 基准账户 + 手动账户」并行验证 —— 对 Sprint 11 的"多账户严肃模拟"目标足够。
- replay 模式可以为每次回放用临时目录开一组账户，跑完即弃。
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from broker.paper import (
    DEFAULT_COMMISSION,
    DEFAULT_INITIAL_CASH,
    PaperBroker,
)
from utils.clock import now_iso

logger = logging.getLogger(__name__)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY_PATH = PROJECT_ROOT / "data" / "accounts.db"
DEFAULT_ACCOUNTS_DIR = PROJECT_ROOT / "data" / "accounts"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    initial_cash  REAL NOT NULL,
    commission    REAL NOT NULL DEFAULT 0.00025,
    strategy_id   TEXT NOT NULL DEFAULT '',
    description   TEXT NOT NULL DEFAULT '',
    archived      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_accounts_archived ON accounts (archived);
"""


@dataclass(frozen=True)
class AccountSpec:
    """账户元信息（不含余额 / 持仓 — 那些走 PaperBroker）."""

    id: int
    name: str
    initial_cash: float
    commission: float
    strategy_id: str
    description: str
    archived: bool
    created_at: str
    updated_at: str


class AccountError(Exception):
    pass


class AccountNotFound(AccountError):
    pass


class AccountConflict(AccountError):
    pass


class AccountManager:
    """多账户注册表 + Broker 工厂."""

    def __init__(
        self,
        registry_path: Path | str = DEFAULT_REGISTRY_PATH,
        accounts_dir: Path | str = DEFAULT_ACCOUNTS_DIR,
    ) -> None:
        self.registry_path = Path(registry_path)
        self.accounts_dir = Path(accounts_dir)
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        self.accounts_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._broker_cache: dict[int, PaperBroker] = {}

    # --------------------------- 内部 --------------------------- #
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.registry_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)
            conn.commit()

    def _broker_db_path(self, account_id: int) -> Path:
        return self.accounts_dir / f"account_{account_id}.db"

    def _row_to_spec(self, row: sqlite3.Row) -> AccountSpec:
        return AccountSpec(
            id=int(row["id"]),
            name=str(row["name"]),
            initial_cash=float(row["initial_cash"]),
            commission=float(row["commission"]),
            strategy_id=str(row["strategy_id"] or ""),
            description=str(row["description"] or ""),
            archived=bool(row["archived"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    # --------------------------- 增删改查 --------------------------- #
    def create(
        self,
        name: str,
        initial_cash: float = DEFAULT_INITIAL_CASH,
        commission: float = DEFAULT_COMMISSION,
        strategy_id: str = "",
        description: str = "",
    ) -> AccountSpec:
        """创建一个新账户，返回 AccountSpec。"""
        if not name or not name.strip():
            raise AccountError("account name 必填")
        if initial_cash < 0:
            raise AccountError(f"initial_cash 不能为负: {initial_cash}")
        if commission < 0 or commission > 1:
            raise AccountError(f"commission 必须 ∈ [0,1]: {commission}")

        ts = now_iso()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO accounts "
                "(name, initial_cash, commission, strategy_id, description, "
                " archived, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
                (
                    name.strip(),
                    float(initial_cash),
                    float(commission),
                    strategy_id,
                    description,
                    ts,
                    ts,
                ),
            )
            conn.commit()
            account_id = int(cur.lastrowid)

        # 初始化对应 broker db（首次写入会持久化 initial_cash）
        broker = PaperBroker(
            db_path=self._broker_db_path(account_id),
            initial_cash=initial_cash,
            commission=commission,
        )
        self._broker_cache[account_id] = broker
        logger.info(
            "新建账户 #%d %r 初始资金=%.2f 策略=%s",
            account_id, name, initial_cash, strategy_id or "(none)"
        )
        return self.get(account_id)

    def list(self, include_archived: bool = False) -> list[AccountSpec]:
        sql = "SELECT * FROM accounts"
        params: tuple = ()
        if not include_archived:
            sql += " WHERE archived = 0"
        sql += " ORDER BY id ASC"
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_spec(r) for r in rows]

    def get(self, account_id: int) -> AccountSpec:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ?", (int(account_id),)
            ).fetchone()
        if row is None:
            raise AccountNotFound(f"账户 #{account_id} 不存在")
        return self._row_to_spec(row)

    def get_broker(self, account_id: int) -> PaperBroker:
        """返回该账户对应的 PaperBroker（缓存复用）."""
        spec = self.get(account_id)  # 验证存在
        if account_id in self._broker_cache:
            return self._broker_cache[account_id]
        broker = PaperBroker(
            db_path=self._broker_db_path(account_id),
            initial_cash=spec.initial_cash,
            commission=spec.commission,
        )
        self._broker_cache[account_id] = broker
        return broker

    def update_meta(
        self,
        account_id: int,
        *,
        name: str | None = None,
        strategy_id: str | None = None,
        description: str | None = None,
    ) -> AccountSpec:
        """更新元信息（不动余额 / 持仓）."""
        spec = self.get(account_id)  # 校验存在
        sets: list[str] = []
        vals: list = []
        if name is not None:
            if not name.strip():
                raise AccountError("name 不能为空")
            sets.append("name = ?")
            vals.append(name.strip())
        if strategy_id is not None:
            sets.append("strategy_id = ?")
            vals.append(strategy_id)
        if description is not None:
            sets.append("description = ?")
            vals.append(description)
        if not sets:
            return spec
        sets.append("updated_at = ?")
        vals.append(now_iso())
        vals.append(account_id)
        with closing(self._connect()) as conn:
            conn.execute(
                f"UPDATE accounts SET {', '.join(sets)} WHERE id = ?", vals
            )
            conn.commit()
        return self.get(account_id)

    def reset(self, account_id: int) -> AccountSpec:
        """**破坏性** —— 删除该账户的 broker db 文件并重建到 initial_cash 状态。

        registry 元信息保留。
        """
        spec = self.get(account_id)
        # 关闭并清掉缓存的 broker
        self._broker_cache.pop(account_id, None)
        path = self._broker_db_path(account_id)
        if path.exists():
            path.unlink()
        # 重建（首次会写入 initial_cash）
        new = PaperBroker(
            db_path=path,
            initial_cash=spec.initial_cash,
            commission=spec.commission,
        )
        self._broker_cache[account_id] = new
        # 更新 updated_at
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE accounts SET updated_at = ? WHERE id = ?",
                (now_iso(), account_id),
            )
            conn.commit()
        logger.warning("账户 #%d %r 已重置到初始资金 %.2f", account_id, spec.name, spec.initial_cash)
        return self.get(account_id)

    def archive(self, account_id: int) -> AccountSpec:
        """把账户标记为归档（不删除数据，列表默认不再显示）."""
        spec = self.get(account_id)
        if spec.archived:
            return spec
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE accounts SET archived = 1, updated_at = ? WHERE id = ?",
                (now_iso(), account_id),
            )
            conn.commit()
        return self.get(account_id)

    def delete(self, account_id: int) -> None:
        """**完全删除** —— registry 删行 + broker db 文件移除。不可恢复。"""
        self.get(account_id)  # 校验存在
        self._broker_cache.pop(account_id, None)
        path = self._broker_db_path(account_id)
        if path.exists():
            path.unlink()
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
            conn.commit()
        logger.warning("账户 #%d 已彻底删除", account_id)

    def cleanup_caches(self) -> None:
        """测试 / 测试夹具用 —— 清空 broker 缓存，下次 get_broker 会重新打开."""
        self._broker_cache.clear()


# ---------------------------------------------------------------------- #
# 进程级单例
# ---------------------------------------------------------------------- #
_DEFAULT: AccountManager | None = None


def get_default_manager() -> AccountManager:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = AccountManager()
    return _DEFAULT


def reset_default_manager() -> None:
    global _DEFAULT
    if _DEFAULT is not None:
        _DEFAULT.cleanup_caches()
    _DEFAULT = None


# ---------------------------------------------------------------------- #
# 测试 / replay 辅助：从一个临时目录新建一个 manager
# ---------------------------------------------------------------------- #
def temporary_manager(base_dir: Path) -> AccountManager:
    """在指定目录下建一个独立 manager，便于 replay / 单测隔离。"""
    return AccountManager(
        registry_path=base_dir / "accounts.db",
        accounts_dir=base_dir / "accounts",
    )


def wipe_directory(base_dir: Path) -> None:
    """**测试 / replay 用** —— 删整个目录。"""
    if base_dir.exists():
        shutil.rmtree(base_dir)


__all__ = [
    "AccountSpec",
    "AccountError",
    "AccountNotFound",
    "AccountConflict",
    "AccountManager",
    "get_default_manager",
    "reset_default_manager",
    "temporary_manager",
    "wipe_directory",
    "DEFAULT_REGISTRY_PATH",
    "DEFAULT_ACCOUNTS_DIR",
]
