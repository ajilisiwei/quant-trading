"""Sprint 17 — 信号订阅 store + scanner targets resolver 单元测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from data.signal_subscription_store import (
    NotFoundError,
    Subscription,
    SubscriptionError,
    SubscriptionStore,
)


# ---------------------------------------------------------------------- #
# SubscriptionStore — CRUD
# ---------------------------------------------------------------------- #
class TestSubscriptionStore:
    def _store(self, tmp_path: Path) -> SubscriptionStore:
        return SubscriptionStore(db_path=tmp_path / "subs.db")

    def test_initial_count_zero(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        assert store.count() == 0
        assert store.list_all() == []

    def test_upsert_creates_then_updates(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        sub = store.upsert(code="600506", strategy_id="sma_cross", kind="eod")
        assert isinstance(sub, Subscription)
        assert sub.code == "600506"
        assert sub.strategy_id == "sma_cross"
        assert sub.kind == "eod"
        assert sub.enabled is True

        # 同一 (code, strategy_id, kind) 重复 upsert → 改 enabled
        sub2 = store.upsert(
            code="600506", strategy_id="sma_cross", kind="eod", enabled=False
        )
        assert sub2.id == sub.id
        assert sub2.enabled is False
        assert store.count() == 1

    def test_upsert_validates_kind(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        with pytest.raises(SubscriptionError):
            store.upsert(code="600506", strategy_id="x", kind="weekly")

    def test_upsert_requires_code_and_strategy(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        with pytest.raises(SubscriptionError):
            store.upsert(code="", strategy_id="sma_cross")
        with pytest.raises(SubscriptionError):
            store.upsert(code="600506", strategy_id="")

    def test_list_all_filters(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(code="600506", strategy_id="sma_cross", kind="eod")
        store.upsert(code="600506", strategy_id="dsl_42", kind="intraday")
        store.upsert(
            code="002245", strategy_id="sma_cross", kind="eod", enabled=False
        )
        assert len(store.list_all()) == 3
        assert len(store.list_all(kind="eod")) == 2
        assert len(store.list_all(code="600506")) == 2
        assert len(store.list_all(strategy_id="sma_cross")) == 2
        assert len(store.list_all(enabled=True)) == 2
        assert len(store.list_all(enabled=False)) == 1

    def test_update(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        sub = store.upsert(code="600506", strategy_id="sma_cross", kind="eod")
        store.update(sub.id, enabled=False, note="临时停掉")
        again = store.get(sub.id)
        assert again is not None
        assert again.enabled is False
        assert again.note == "临时停掉"

    def test_update_not_found(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        with pytest.raises(NotFoundError):
            store.update(999, enabled=False)

    def test_delete_by_id(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        sub = store.upsert(code="600506", strategy_id="sma_cross", kind="eod")
        store.delete(sub.id)
        assert store.count() == 0

    def test_delete_by_id_not_found(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        with pytest.raises(NotFoundError):
            store.delete(123)

    def test_delete_by_key(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(code="600506", strategy_id="sma_cross", kind="eod")
        ok = store.delete_by_key(
            code="600506", strategy_id="sma_cross", kind="eod"
        )
        assert ok is True
        assert store.count() == 0

        ok2 = store.delete_by_key(
            code="600506", strategy_id="sma_cross", kind="eod"
        )
        assert ok2 is False

    def test_resolve_active_filters_kind(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(code="600506", strategy_id="sma_cross", kind="eod")
        store.upsert(code="600506", strategy_id="dsl_42", kind="intraday")
        store.upsert(code="002245", strategy_id="sma_cross", kind="both")
        store.upsert(
            code="000001",
            strategy_id="macd",
            kind="eod",
            enabled=False,  # 不在 active 范围内
        )

        eod_active = store.resolve_active(scan_kind="eod")
        intra_active = store.resolve_active(scan_kind="intraday")

        eod_codes = sorted((s.code, s.strategy_id) for s in eod_active)
        intra_codes = sorted((s.code, s.strategy_id) for s in intra_active)

        assert eod_codes == [("002245", "sma_cross"), ("600506", "sma_cross")]
        assert intra_codes == [
            ("002245", "sma_cross"),
            ("600506", "dsl_42"),
        ]

    def test_resolve_active_requires_eod_or_intraday(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        with pytest.raises(SubscriptionError):
            store.resolve_active(scan_kind="both")  # type: ignore[arg-type]

    def test_matrix_view(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(code="600506", strategy_id="sma_cross", kind="eod")
        store.upsert(code="600506", strategy_id="dsl_42", kind="intraday")

        m = store.matrix()
        assert "600506" in m
        assert "sma_cross" in m["600506"]
        assert m["600506"]["sma_cross"]["kinds"]["eod"]["enabled"] is True
        assert m["600506"]["dsl_42"]["kinds"]["intraday"]["enabled"] is True

    def test_bulk_apply_mixed_ops(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(code="600506", strategy_id="sma_cross", kind="eod")

        result = store.bulk_apply(
            [
                {
                    "op": "upsert",
                    "code": "002245",
                    "strategy_id": "macd",
                    "kind": "eod",
                },
                {
                    "op": "delete",
                    "code": "600506",
                    "strategy_id": "sma_cross",
                    "kind": "eod",
                },
                {
                    "op": "delete",
                    "code": "999999",  # 不存在
                    "strategy_id": "macd",
                    "kind": "eod",
                },
                {"op": "unknown", "code": "x"},  # 错误 op
            ]
        )
        assert result["upserted"] == 1
        assert result["deleted"] == 1
        assert result["errors"] == 2
        assert store.count() == 1

    def test_import_defaults_skip_existing(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(
            code="600506",
            strategy_id="sma_cross",
            kind="eod",
            enabled=False,  # 已禁用 → 不该被覆盖
        )
        added = store.import_defaults(
            codes=["600506", "002245"],
            strategy_ids=["sma_cross", "macd"],
            kind="eod",
            skip_existing=True,
        )
        # 600506-sma_cross 已存在跳过；其它 3 条新增
        assert added == 3
        # 已禁用条目保持禁用
        existing = store.list_all(
            code="600506", strategy_id="sma_cross", kind="eod"
        )
        assert existing[0].enabled is False


# ---------------------------------------------------------------------- #
# scripts._scan_targets — resolve_scan_targets
# ---------------------------------------------------------------------- #
class TestResolveScanTargets:
    def test_fallback_when_subscription_empty(self, tmp_path: Path) -> None:
        # 注入隔离的 watchlist
        from data import watchlist_store as wl_mod

        wl_mod._DEFAULT = wl_mod.WatchlistStore(
            db_path=tmp_path / "wl.db",
            seed_config=tmp_path / "_no_seed.yaml",
        )
        wl_mod._DEFAULT.add(code="600506", name="统一股份")
        wl_mod._DEFAULT.add(code="002245", name="蓝海华腾")

        # 订阅表已被 conftest 隔离为空表
        from scripts._scan_targets import resolve_scan_targets

        plan = resolve_scan_targets(
            kind="eod",
            fallback_strategy_ids=["sma_cross", "macd"],
        )
        assert plan.mode == "fallback"
        assert len(plan.targets) == 2
        assert plan.targets[0].strategy_ids == ("sma_cross", "macd")
        assert plan.total_pairs == 4

    def test_subscription_strict_mode(self, tmp_path: Path) -> None:
        from data import signal_subscription_store as sub_mod
        from data import watchlist_store as wl_mod

        wl_mod._DEFAULT = wl_mod.WatchlistStore(
            db_path=tmp_path / "wl.db",
            seed_config=tmp_path / "_no_seed.yaml",
        )
        wl_mod._DEFAULT.add(code="600506", name="统一股份")
        wl_mod._DEFAULT.add(code="002245", name="蓝海华腾")
        wl_mod._DEFAULT.add(code="000001", name="平安银行")

        # 只订阅 600506-sma_cross 和 002245-macd 用 EOD
        sub_mod._DEFAULT.upsert(
            code="600506", strategy_id="sma_cross", kind="eod"
        )
        sub_mod._DEFAULT.upsert(
            code="002245", strategy_id="macd", kind="eod"
        )
        # 一条 intraday 订阅 — 不应进入 EOD 计划
        sub_mod._DEFAULT.upsert(
            code="000001", strategy_id="dsl_42", kind="intraday"
        )

        from scripts._scan_targets import resolve_scan_targets

        plan = resolve_scan_targets(
            kind="eod",
            fallback_strategy_ids=["sma_cross", "macd", "dsl_42"],
        )
        assert plan.mode == "subscription"
        codes = sorted(t.code for t in plan.targets)
        assert codes == ["002245", "600506"]  # 000001 不在 EOD
        # 名称回填
        names = {t.code: t.name for t in plan.targets}
        assert names["600506"] == "统一股份"
        assert names["002245"] == "蓝海华腾"

    def test_subscription_kind_both_matches_both_scans(
        self, tmp_path: Path
    ) -> None:
        from data import signal_subscription_store as sub_mod
        from data import watchlist_store as wl_mod

        wl_mod._DEFAULT = wl_mod.WatchlistStore(
            db_path=tmp_path / "wl.db",
            seed_config=tmp_path / "_no_seed.yaml",
        )
        wl_mod._DEFAULT.add(code="600506", name="统一股份")

        sub_mod._DEFAULT.upsert(
            code="600506", strategy_id="dsl_42", kind="both"
        )

        from scripts._scan_targets import resolve_scan_targets

        eod_plan = resolve_scan_targets(
            kind="eod", fallback_strategy_ids=["sma_cross"]
        )
        intra_plan = resolve_scan_targets(
            kind="intraday", fallback_strategy_ids=["dsl_42"]
        )
        assert eod_plan.mode == intra_plan.mode == "subscription"
        assert len(eod_plan.targets) == 1
        assert len(intra_plan.targets) == 1
        assert eod_plan.targets[0].strategy_ids == ("dsl_42",)
        assert intra_plan.targets[0].strategy_ids == ("dsl_42",)

    def test_subscription_disabled_excluded(self, tmp_path: Path) -> None:
        from data import signal_subscription_store as sub_mod
        from data import watchlist_store as wl_mod

        wl_mod._DEFAULT = wl_mod.WatchlistStore(
            db_path=tmp_path / "wl.db",
            seed_config=tmp_path / "_no_seed.yaml",
        )
        wl_mod._DEFAULT.add(code="600506", name="X")

        sub_mod._DEFAULT.upsert(
            code="600506",
            strategy_id="sma_cross",
            kind="eod",
            enabled=False,
        )

        from scripts._scan_targets import resolve_scan_targets

        plan = resolve_scan_targets(
            kind="eod", fallback_strategy_ids=["sma_cross"]
        )
        # 订阅表非空 → 严格订阅模式；禁用条目排除后 plan 为空
        assert plan.mode == "subscription"
        assert plan.is_empty()
