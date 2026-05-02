"""data.watchlist_store 单元测试 — SQLite 持久化 + seed."""

from __future__ import annotations

from pathlib import Path

import pytest

from data.watchlist_store import (
    ConflictError,
    NotFoundError,
    WatchlistError,
    WatchlistStore,
)


pytestmark = pytest.mark.unit


@pytest.fixture
def store(tmp_path: Path) -> WatchlistStore:
    """全新空表，跳过 seed (seed_config=None)."""
    return WatchlistStore(db_path=tmp_path / "wl.db", seed_config=None)


class TestBasicCrud:
    def test_empty_initial(self, store: WatchlistStore) -> None:
        assert store.list_all() == []
        assert store.count() == 0

    def test_add_and_list(self, store: WatchlistStore) -> None:
        store.add("600519", "贵州茅台", sector="食品饮料")
        store.add("000001", "平安银行", sector="银行")
        items = store.list_all()
        assert [it["code"] for it in items] == ["600519", "000001"]
        first = items[0]
        assert first["name"] == "贵州茅台"
        assert first["sector"] == "食品饮料"
        assert first["market"] == "ASHARE"

    def test_add_conflict_raises(self, store: WatchlistStore) -> None:
        store.add("600519", "茅台")
        with pytest.raises(ConflictError):
            store.add("600519", "茅台")

    def test_remove(self, store: WatchlistStore) -> None:
        store.add("600519", "茅台")
        store.add("000001", "平安")
        store.remove("600519")
        assert {it["code"] for it in store.list_all()} == {"000001"}

    def test_remove_missing_raises(self, store: WatchlistStore) -> None:
        with pytest.raises(NotFoundError):
            store.remove("999999")

    def test_get_missing_returns_none(self, store: WatchlistStore) -> None:
        assert store.get("999999") is None

    def test_update(self, store: WatchlistStore) -> None:
        store.add("600519", "old", sector="x")
        store.update("600519", name="贵州茅台", sector="食品饮料")
        item = store.get("600519")
        assert item is not None
        assert item["name"] == "贵州茅台"
        assert item["sector"] == "食品饮料"

    def test_update_missing_raises(self, store: WatchlistStore) -> None:
        with pytest.raises(NotFoundError):
            store.update("999999", name="x")


class TestReorder:
    def test_reorder_changes_list_order(self, store: WatchlistStore) -> None:
        store.add("A", "a", sort_order=0)
        store.add("B", "b", sort_order=1)
        store.add("C", "c", sort_order=2)
        store.reorder(["C", "A", "B"])
        assert [it["code"] for it in store.list_all()] == ["C", "A", "B"]

    def test_reorder_mismatch_raises(self, store: WatchlistStore) -> None:
        store.add("A", "a")
        store.add("B", "b")
        with pytest.raises(WatchlistError, match="不一致"):
            store.reorder(["A", "C"])

    def test_reorder_empty_when_table_empty(self, store: WatchlistStore) -> None:
        store.reorder([])  # 不抛错（两边都是空集）
        assert store.list_all() == []


class TestSectorsMap:
    def test_only_non_empty_sectors(self, store: WatchlistStore) -> None:
        store.add("A", "a", sector="银行")
        store.add("B", "b", sector="")
        store.add("C", "c", sector="医药")
        m = store.sectors_map()
        assert m == {"A": "银行", "C": "医药"}


class TestSeed:
    def test_seeds_from_yaml_when_empty(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            "portfolio:\n"
            "  watchlist:\n"
            "    - { code: '600519', name: '贵州茅台', sector: '食品饮料' }\n"
            "    - { code: '000001', name: '平安银行', sector: '银行' }\n",
            encoding="utf-8",
        )
        store = WatchlistStore(db_path=tmp_path / "wl.db", seed_config=cfg)
        items = store.list_all()
        assert len(items) == 2
        assert items[0]["code"] == "600519"
        assert items[0]["sector"] == "食品饮料"
        # 顺序保留 yaml 顺序
        assert items[1]["code"] == "000001"

    def test_does_not_seed_when_table_non_empty(
        self, tmp_path: Path
    ) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            "portfolio:\n  watchlist:\n    - { code: '999', name: 'should-not-seed' }\n",
            encoding="utf-8",
        )
        # 第一次（不传 seed）建表 + 写入一条
        store = WatchlistStore(db_path=tmp_path / "wl.db", seed_config=None)
        store.add("000001", "平安")
        # 第二次启动，传入 yaml 但 DB 非空 → 不再 seed
        store2 = WatchlistStore(db_path=tmp_path / "wl.db", seed_config=cfg)
        codes = {it["code"] for it in store2.list_all()}
        assert codes == {"000001"}
        assert "999" not in codes

    def test_seed_config_missing_safe(self, tmp_path: Path) -> None:
        # seed 文件不存在不应抛错
        store = WatchlistStore(
            db_path=tmp_path / "wl.db",
            seed_config=tmp_path / "missing.yaml",
        )
        assert store.list_all() == []


class TestPersistence:
    def test_data_survives_reopen(self, tmp_path: Path) -> None:
        path = tmp_path / "wl.db"
        s1 = WatchlistStore(db_path=path, seed_config=None)
        s1.add("600519", "茅台", sector="食品饮料")
        s1.add("000001", "平安", sector="银行")
        # 新实例（同 db）应看到相同数据
        s2 = WatchlistStore(db_path=path, seed_config=None)
        assert {it["code"] for it in s2.list_all()} == {"600519", "000001"}


class TestClear:
    def test_clear_returns_count(self, store: WatchlistStore) -> None:
        store.add("A", "a")
        store.add("B", "b")
        n = store.clear()
        assert n == 2
        assert store.list_all() == []
