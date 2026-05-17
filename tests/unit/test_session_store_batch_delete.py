"""tests/unit/test_session_store_batch_delete.py · 批量删除分析历史."""

from __future__ import annotations

from pathlib import Path

import pytest

from llm.session.store import SessionStore


def _seed_stock(store: SessionStore, code: str, n: int) -> list[int]:
    ids: list[int] = []
    for i in range(n):
        rid = store.save_analysis({
            "code": code,
            "name": "test",
            "as_of": "2026-05-17",
            "sentiment_score": 50 + i,
            "sentiment_label": "中性",
            "operation": "观望",
            "trend": "震荡",
            "key_insight": f"insight-{i}",
        })
        ids.append(rid)
    return ids


def _seed_sector(store: SessionStore, n: int) -> list[int]:
    ids: list[int] = []
    for i in range(n):
        rid = store.save_sector_analysis({
            "as_of": f"2026-05-{i + 1:02d}",
            "main_theme": f"theme-{i}",
            "tokens_in": 10, "tokens_out": 20, "cost_yuan": 0.001,
        })
        ids.append(rid)
    return ids


@pytest.fixture
def store(tmp_path: Path) -> SessionStore:
    return SessionStore(tmp_path / "llm.db")


class TestBatchDeleteAnalysis:
    def test_deletes_all_requested(self, store: SessionStore):
        ids = _seed_stock(store, "600506", 5)
        deleted = store.batch_delete_analysis(ids[:3])
        assert deleted == 3
        remaining, total = store.list_analysis_history(limit=100, offset=0)
        assert total == 2
        assert {r["id"] for r in remaining} == set(ids[3:])

    def test_empty_ids_is_noop(self, store: SessionStore):
        _seed_stock(store, "600506", 2)
        assert store.batch_delete_analysis([]) == 0
        _, total = store.list_analysis_history(limit=10, offset=0)
        assert total == 2

    def test_missing_ids_skipped(self, store: SessionStore):
        ids = _seed_stock(store, "600506", 2)
        # 9999 不存在；仅 ids[0] 真删
        deleted = store.batch_delete_analysis([ids[0], 9999])
        assert deleted == 1


class TestBatchDeleteSectorAnalysis:
    def test_deletes_all_requested(self, store: SessionStore):
        ids = _seed_sector(store, 4)
        deleted = store.batch_delete_sector_analysis(ids[:2])
        assert deleted == 2
        remaining, total = store.list_sector_analysis(limit=100, offset=0)
        assert total == 2
        assert {r["id"] for r in remaining} == set(ids[2:])

    def test_empty_ids_is_noop(self, store: SessionStore):
        _seed_sector(store, 1)
        assert store.batch_delete_sector_analysis([]) == 0
