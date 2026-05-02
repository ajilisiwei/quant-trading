"""broker.accounts 单元测试 — 多账户管理."""

from __future__ import annotations

from pathlib import Path

import pytest

from broker.accounts import (
    AccountError,
    AccountManager,
    AccountNotFound,
)


pytestmark = pytest.mark.unit


@pytest.fixture
def manager(tmp_path: Path) -> AccountManager:
    return AccountManager(
        registry_path=tmp_path / "accounts.db",
        accounts_dir=tmp_path / "accounts",
    )


class TestCreate:
    def test_creates_registry_row_and_broker_db(
        self, manager: AccountManager, tmp_path: Path
    ) -> None:
        spec = manager.create("保守组合", initial_cash=500_000)
        assert spec.id >= 1
        assert spec.name == "保守组合"
        assert spec.initial_cash == 500_000
        assert spec.archived is False
        # broker db 文件确实存在
        broker_path = tmp_path / "accounts" / f"account_{spec.id}.db"
        assert broker_path.exists()

    def test_broker_initialized_with_initial_cash(
        self, manager: AccountManager
    ) -> None:
        spec = manager.create("Test", initial_cash=300_000)
        broker = manager.get_broker(spec.id)
        assert broker.get_cash() == pytest.approx(300_000)
        assert broker.get_initial_cash() == pytest.approx(300_000)

    def test_create_empty_name_raises(self, manager: AccountManager) -> None:
        with pytest.raises(AccountError, match="name 必填"):
            manager.create("", initial_cash=100)
        with pytest.raises(AccountError, match="name 必填"):
            manager.create("   ", initial_cash=100)

    def test_create_negative_cash_raises(self, manager: AccountManager) -> None:
        with pytest.raises(AccountError, match="initial_cash"):
            manager.create("X", initial_cash=-1)

    def test_create_invalid_commission_raises(
        self, manager: AccountManager
    ) -> None:
        with pytest.raises(AccountError, match="commission"):
            manager.create("X", initial_cash=100, commission=2.0)
        with pytest.raises(AccountError, match="commission"):
            manager.create("X", initial_cash=100, commission=-0.1)

    def test_isolated_brokers(self, manager: AccountManager) -> None:
        a = manager.create("A", initial_cash=100_000)
        b = manager.create("B", initial_cash=200_000)
        broker_a = manager.get_broker(a.id)
        broker_b = manager.get_broker(b.id)

        broker_a.submit_order(
            "000001", "平安", "BUY", 10.0, 100,
            enforce_ashare_rules=False,
        )
        # B 不受影响
        assert broker_b.get_cash() == pytest.approx(200_000)
        # A 现金减少
        assert broker_a.get_cash() < 100_000


class TestList:
    def test_empty_initial(self, manager: AccountManager) -> None:
        assert manager.list() == []

    def test_lists_all_non_archived(self, manager: AccountManager) -> None:
        manager.create("A", 100_000)
        manager.create("B", 200_000)
        items = manager.list()
        assert len(items) == 2
        assert {a.name for a in items} == {"A", "B"}

    def test_archived_excluded_by_default(
        self, manager: AccountManager
    ) -> None:
        a = manager.create("A", 100_000)
        manager.archive(a.id)
        manager.create("B", 200_000)
        items = manager.list()
        assert {a.name for a in items} == {"B"}
        # include_archived=True 才能看到 A
        all_items = manager.list(include_archived=True)
        assert {a.name for a in all_items} == {"A", "B"}


class TestGet:
    def test_unknown_id_raises(self, manager: AccountManager) -> None:
        with pytest.raises(AccountNotFound):
            manager.get(9999)
        with pytest.raises(AccountNotFound):
            manager.get_broker(9999)

    def test_get_broker_caches(self, manager: AccountManager) -> None:
        a = manager.create("A", 100_000)
        b1 = manager.get_broker(a.id)
        b2 = manager.get_broker(a.id)
        assert b1 is b2  # 同一 instance


class TestUpdateMeta:
    def test_update_name(self, manager: AccountManager) -> None:
        a = manager.create("A", 100_000)
        updated = manager.update_meta(a.id, name="Renamed")
        assert updated.name == "Renamed"

    def test_update_strategy(self, manager: AccountManager) -> None:
        a = manager.create("A", 100_000)
        updated = manager.update_meta(
            a.id, strategy_id="sma_cross", description="守成策略"
        )
        assert updated.strategy_id == "sma_cross"
        assert updated.description == "守成策略"

    def test_empty_name_raises(self, manager: AccountManager) -> None:
        a = manager.create("A", 100_000)
        with pytest.raises(AccountError):
            manager.update_meta(a.id, name="  ")


class TestReset:
    def test_reset_restores_initial_cash(
        self, manager: AccountManager
    ) -> None:
        a = manager.create("A", initial_cash=100_000)
        broker = manager.get_broker(a.id)
        broker.submit_order(
            "000001", "平安", "BUY", 10.0, 100, enforce_ashare_rules=False
        )
        assert broker.get_cash() < 100_000

        manager.reset(a.id)
        broker_after = manager.get_broker(a.id)
        assert broker_after.get_cash() == pytest.approx(100_000)
        assert broker_after.get_positions({}) == {}
        assert broker_after.list_trades() == []

    def test_reset_keeps_other_accounts(
        self, manager: AccountManager
    ) -> None:
        a = manager.create("A", 100_000)
        b = manager.create("B", 200_000)
        broker_a = manager.get_broker(a.id)
        broker_b = manager.get_broker(b.id)
        broker_a.submit_order(
            "000001", "x", "BUY", 5.0, 100, enforce_ashare_rules=False
        )
        broker_b.submit_order(
            "600519", "茅台", "BUY", 100.0, 100, enforce_ashare_rules=False
        )

        manager.reset(a.id)
        # b 应不受影响
        broker_b_after = manager.get_broker(b.id)
        assert len(broker_b_after.list_trades()) == 1


class TestArchive:
    def test_archive_marks_flag(self, manager: AccountManager) -> None:
        a = manager.create("A", 100_000)
        archived = manager.archive(a.id)
        assert archived.archived is True

    def test_archive_idempotent(self, manager: AccountManager) -> None:
        a = manager.create("A", 100_000)
        manager.archive(a.id)
        manager.archive(a.id)  # 第二次不抛错
        assert manager.get(a.id).archived is True


class TestDelete:
    def test_delete_removes_registry_and_db(
        self, manager: AccountManager, tmp_path: Path
    ) -> None:
        a = manager.create("A", 100_000)
        path = tmp_path / "accounts" / f"account_{a.id}.db"
        assert path.exists()

        manager.delete(a.id)
        assert not path.exists()
        with pytest.raises(AccountNotFound):
            manager.get(a.id)

    def test_delete_unknown_raises(self, manager: AccountManager) -> None:
        with pytest.raises(AccountNotFound):
            manager.delete(9999)


class TestPersistence:
    def test_state_survives_reopen(self, tmp_path: Path) -> None:
        m1 = AccountManager(
            registry_path=tmp_path / "accounts.db",
            accounts_dir=tmp_path / "accounts",
        )
        a = m1.create("A", initial_cash=300_000)
        m1.get_broker(a.id).submit_order(
            "000001", "平安", "BUY", 10.0, 100, enforce_ashare_rules=False
        )

        # 新 manager（同 disk）
        m2 = AccountManager(
            registry_path=tmp_path / "accounts.db",
            accounts_dir=tmp_path / "accounts",
        )
        items = m2.list()
        assert len(items) == 1
        assert items[0].name == "A"
        # 持仓也应保留
        positions = m2.get_broker(items[0].id).get_positions({})
        assert "000001" in positions
