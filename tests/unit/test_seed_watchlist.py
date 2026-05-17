"""``scripts._seed_watchlist`` 单测：

- load_yaml：合法 / 缺字段 / 非法结构
- seed：新增 / 已存在则 update sector / 幂等重复调用
- dry_run：不修改 DB
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from data.watchlist_store import WatchlistStore
from scripts._seed_watchlist import load_yaml, seed


pytestmark = pytest.mark.unit


def _write_yaml(path: Path, stocks: list[dict]) -> Path:
    path.write_text(
        yaml.dump({"version": 1, "stocks": stocks}, allow_unicode=True),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def empty_store(tmp_path: Path) -> WatchlistStore:
    return WatchlistStore(db_path=tmp_path / "wl.db", seed_config=None)


class TestLoadYaml:
    def test_loads_well_formed(self, tmp_path: Path) -> None:
        p = _write_yaml(
            tmp_path / "wl.yaml",
            [
                {"code": "600519", "name": "贵州茅台", "sector": "白酒"},
                {"code": "000001", "name": "平安银行", "sector": "银行"},
            ],
        )
        items = load_yaml(p)
        assert len(items) == 2
        assert items[0] == {"code": "600519", "name": "贵州茅台", "sector": "白酒"}

    def test_strips_whitespace(self, tmp_path: Path) -> None:
        p = _write_yaml(
            tmp_path / "wl.yaml",
            [{"code": "  600519 ", "name": " 茅台 ", "sector": " 白酒 "}],
        )
        items = load_yaml(p)
        assert items[0]["code"] == "600519"
        assert items[0]["name"] == "茅台"
        assert items[0]["sector"] == "白酒"

    def test_skips_missing_code(self, tmp_path: Path) -> None:
        p = _write_yaml(
            tmp_path / "wl.yaml",
            [
                {"code": "600519", "name": "茅台"},
                {"name": "no code"},  # skipped
            ],
        )
        items = load_yaml(p)
        assert [it["code"] for it in items] == ["600519"]

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_yaml(tmp_path / "does_not_exist.yaml")

    def test_root_must_be_mapping(self, tmp_path: Path) -> None:
        p = tmp_path / "bad.yaml"
        p.write_text("- 1\n- 2\n", encoding="utf-8")
        with pytest.raises(ValueError):
            load_yaml(p)

    def test_stocks_must_be_list(self, tmp_path: Path) -> None:
        p = tmp_path / "bad.yaml"
        p.write_text("stocks: not_a_list\n", encoding="utf-8")
        with pytest.raises(ValueError):
            load_yaml(p)


class TestSeed:
    def test_adds_new_entries(self, empty_store: WatchlistStore) -> None:
        stocks = [
            {"code": "600519", "name": "贵州茅台", "sector": "白酒"},
            {"code": "000001", "name": "平安银行", "sector": "银行"},
        ]
        result = seed(empty_store, stocks)
        assert result == {"added": 2, "updated": 0, "skipped": 0}
        assert empty_store.count() == 2

    def test_updates_existing_sector(self, empty_store: WatchlistStore) -> None:
        # 预先入一条（无 sector）
        empty_store.add("600519", name="茅台旧名", sector="")
        stocks = [{"code": "600519", "name": "贵州茅台", "sector": "白酒"}]
        result = seed(empty_store, stocks)
        assert result == {"added": 0, "updated": 1, "skipped": 0}
        item = empty_store.get("600519")
        assert item is not None
        assert item["name"] == "贵州茅台"
        assert item["sector"] == "白酒"

    def test_skips_unchanged(self, empty_store: WatchlistStore) -> None:
        empty_store.add("600519", name="贵州茅台", sector="白酒")
        stocks = [{"code": "600519", "name": "贵州茅台", "sector": "白酒"}]
        result = seed(empty_store, stocks)
        assert result == {"added": 0, "updated": 0, "skipped": 1}

    def test_idempotent_repeat(self, empty_store: WatchlistStore) -> None:
        stocks = [
            {"code": "600519", "name": "贵州茅台", "sector": "白酒"},
            {"code": "000001", "name": "平安银行", "sector": "银行"},
        ]
        seed(empty_store, stocks)
        result = seed(empty_store, stocks)
        # 第二次 → 全 skip
        assert result == {"added": 0, "updated": 0, "skipped": 2}
        assert empty_store.count() == 2

    def test_dry_run_no_writes(self, empty_store: WatchlistStore) -> None:
        stocks = [{"code": "600519", "name": "茅台", "sector": "白酒"}]
        result = seed(empty_store, stocks, dry_run=True)
        # 计数仍反映会执行什么
        assert result["added"] == 1
        # 但 DB 没改
        assert empty_store.count() == 0
