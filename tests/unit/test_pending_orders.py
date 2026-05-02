"""data.pending_orders 单元测试.

覆盖：
- enqueue / mark_filled / mark_cancelled / expire_stale 行为
- list 全部过滤组合 / list_due_today / stats_by_state / clear / get
- 状态机：终态不可再变更
- 时间注入：VirtualClock 控制 as_of / created_at / updated_at
- 索引：1000 行场景下 list_due_today 走索引（PRAGMA QUERY_PLAN 验证）
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from data.pending_orders import (
    DEFAULT_DB_PATH,
    OrderState,
    PendingOrder,
    PendingOrderStore,
    get_default_store,
    reset_default_store,
)
from utils.clock import VirtualClock, reset_clock, set_clock


pytestmark = pytest.mark.unit


# --------------------------- fixtures --------------------------- #
@pytest.fixture
def store(tmp_path: Path) -> PendingOrderStore:
    return PendingOrderStore(db_path=tmp_path / "pending.db")


@pytest.fixture
def virtual_clock() -> VirtualClock:
    """注入虚拟时钟到 2024-01-02 15:00:00，并在 teardown 还原。"""
    clock = VirtualClock(date(2024, 1, 2))
    set_clock(clock)
    try:
        yield clock
    finally:
        reset_clock()


def _enqueue_buy(
    store: PendingOrderStore,
    *,
    account_id: int = 1,
    code: str = "600519",
    name: str = "贵州茅台",
    qty: float = 100,
    target_price: float = 1700.0,
    match_date: str = "2024-01-03",
    signal_id: int | None = 42,
    stop_loss: float | None = 1600.0,
    take_profit: float | None = 1900.0,
) -> PendingOrder:
    return store.enqueue(
        account_id=account_id,
        code=code,
        name=name,
        side="BUY",
        qty=qty,
        target_price=target_price,
        match_date=match_date,
        signal_id=signal_id,
        stop_loss=stop_loss,
        take_profit=take_profit,
    )


# --------------------------- enqueue --------------------------- #
class TestEnqueue:
    def test_enqueue_returns_pending_order(
        self, store: PendingOrderStore
    ) -> None:
        order = _enqueue_buy(store)
        assert isinstance(order, PendingOrder)
        assert order.id > 0
        assert order.account_id == 1
        assert order.code == "600519"
        assert order.name == "贵州茅台"
        assert order.side == "BUY"
        assert order.qty == 100
        assert order.target_price == 1700.0
        assert order.stop_loss == 1600.0
        assert order.take_profit == 1900.0
        assert order.signal_id == 42
        assert order.match_date == "2024-01-03"
        assert order.state == OrderState.PENDING
        assert order.fill_price is None
        assert order.fill_qty is None
        assert order.cancelled_reason is None
        assert order.filled_trade_id is None
        assert order.as_of  # 默认 = now_iso()
        assert order.created_at == order.updated_at

    def test_enqueue_sell_uppercase_normalization(
        self, store: PendingOrderStore
    ) -> None:
        order = store.enqueue(
            account_id=1,
            code="600519",
            name="茅台",
            side="sell",  # 小写应被规范为 SELL
            qty=100,
            target_price=1700,
            match_date="2024-01-03",
        )
        assert order.side == "SELL"

    def test_enqueue_minimal_optional_fields(
        self, store: PendingOrderStore
    ) -> None:
        order = store.enqueue(
            account_id=2,
            code="000001",
            name="平安银行",
            side="BUY",
            qty=500,
            target_price=12.5,
            match_date="2024-01-03",
        )
        assert order.signal_id is None
        assert order.stop_loss is None
        assert order.take_profit is None

    def test_enqueue_explicit_as_of_preserved(
        self, store: PendingOrderStore
    ) -> None:
        as_of = "2024-01-02T15:00:00"
        order = store.enqueue(
            account_id=1,
            code="600519",
            name="茅台",
            side="BUY",
            qty=100,
            target_price=1700,
            match_date="2024-01-03",
            as_of=as_of,
        )
        assert order.as_of == as_of

    @pytest.mark.parametrize(
        "kwargs,err_match",
        [
            ({"side": "HOLD"}, "BUY 或 SELL"),
            ({"side": ""}, "BUY 或 SELL"),
            ({"qty": 0}, "qty"),
            ({"qty": -1}, "qty"),
            ({"target_price": 0}, "target_price"),
            ({"target_price": -1}, "target_price"),
            ({"match_date": "2024/01/03"}, "match_date"),
            ({"match_date": "20240103"}, "match_date"),
            ({"match_date": "2024-1-3"}, "match_date"),
            ({"code": ""}, "code"),
        ],
    )
    def test_enqueue_validation(
        self,
        store: PendingOrderStore,
        kwargs: dict,
        err_match: str,
    ) -> None:
        base = dict(
            account_id=1,
            code="600519",
            name="茅台",
            side="BUY",
            qty=100,
            target_price=1700,
            match_date="2024-01-03",
        )
        base.update(kwargs)
        with pytest.raises(ValueError, match=err_match):
            store.enqueue(**base)


# --------------------------- mark_filled --------------------------- #
class TestMarkFilled:
    def test_full_fill(self, store: PendingOrderStore) -> None:
        order = _enqueue_buy(store)
        filled = store.mark_filled(
            order.id, fill_price=1705.0, fill_qty=100, filled_trade_id=999
        )
        assert filled.state == OrderState.FILLED
        assert filled.fill_price == 1705.0
        assert filled.fill_qty == 100
        assert filled.filled_trade_id == 999
        # updated_at 应被刷新
        assert filled.updated_at >= filled.created_at

    def test_partial_fill(self, store: PendingOrderStore) -> None:
        order = _enqueue_buy(store)
        filled = store.mark_filled(
            order.id,
            fill_price=1705.0,
            fill_qty=60,
            filled_trade_id=999,
            partial=True,
        )
        assert filled.state == OrderState.PARTIAL
        assert filled.fill_qty == 60

    def test_fill_missing_order(self, store: PendingOrderStore) -> None:
        with pytest.raises(ValueError, match="不存在"):
            store.mark_filled(99999, 1, 1, 1)

    def test_fill_already_filled_raises(
        self, store: PendingOrderStore
    ) -> None:
        order = _enqueue_buy(store)
        store.mark_filled(order.id, 1705.0, 100, 999)
        with pytest.raises(ValueError, match="无法再次置为成交"):
            store.mark_filled(order.id, 1710.0, 100, 1000)

    def test_fill_after_cancel_raises(
        self, store: PendingOrderStore
    ) -> None:
        order = _enqueue_buy(store)
        store.mark_cancelled(order.id, OrderState.CANCELLED_HALTED, "停牌")
        with pytest.raises(ValueError, match="无法再次置为成交"):
            store.mark_filled(order.id, 1705.0, 100, 999)

    @pytest.mark.parametrize(
        "fill_price,fill_qty",
        [(0, 100), (-1, 100), (1, 0), (1, -10)],
    )
    def test_fill_validation(
        self,
        store: PendingOrderStore,
        fill_price: float,
        fill_qty: float,
    ) -> None:
        order = _enqueue_buy(store)
        with pytest.raises(ValueError):
            store.mark_filled(order.id, fill_price, fill_qty, 1)


# --------------------------- mark_cancelled --------------------------- #
class TestMarkCancelled:
    def test_cancel_with_reason(self, store: PendingOrderStore) -> None:
        order = _enqueue_buy(store)
        cancelled = store.mark_cancelled(
            order.id, OrderState.CANCELLED_LIMIT_UP, "开盘涨停"
        )
        assert cancelled.state == OrderState.CANCELLED_LIMIT_UP
        assert cancelled.cancelled_reason == "开盘涨停"

    def test_cancel_without_reason_defaults_to_empty(
        self, store: PendingOrderStore
    ) -> None:
        order = _enqueue_buy(store)
        cancelled = store.mark_cancelled(
            order.id, OrderState.CANCELLED_MANUAL
        )
        assert cancelled.cancelled_reason == ""

    def test_cancel_with_pending_state_rejected(
        self, store: PendingOrderStore
    ) -> None:
        order = _enqueue_buy(store)
        with pytest.raises(ValueError, match="CANCELLED_"):
            store.mark_cancelled(order.id, OrderState.PENDING)

    def test_cancel_with_filled_state_rejected(
        self, store: PendingOrderStore
    ) -> None:
        order = _enqueue_buy(store)
        with pytest.raises(ValueError, match="CANCELLED_"):
            store.mark_cancelled(order.id, OrderState.FILLED)

    def test_cancel_with_expired_state_rejected(
        self, store: PendingOrderStore
    ) -> None:
        order = _enqueue_buy(store)
        with pytest.raises(ValueError, match="CANCELLED_"):
            store.mark_cancelled(order.id, OrderState.EXPIRED)

    def test_cancel_after_fill_raises(
        self, store: PendingOrderStore
    ) -> None:
        order = _enqueue_buy(store)
        store.mark_filled(order.id, 1705.0, 100, 999)
        with pytest.raises(ValueError, match="无法再次取消"):
            store.mark_cancelled(
                order.id, OrderState.CANCELLED_MANUAL, "试图撤单"
            )

    def test_cancel_double_cancel_raises(
        self, store: PendingOrderStore
    ) -> None:
        order = _enqueue_buy(store)
        store.mark_cancelled(order.id, OrderState.CANCELLED_HALTED, "停牌")
        with pytest.raises(ValueError, match="无法再次取消"):
            store.mark_cancelled(
                order.id, OrderState.CANCELLED_MANUAL, "再撤"
            )

    def test_cancel_missing_order(self, store: PendingOrderStore) -> None:
        with pytest.raises(ValueError, match="不存在"):
            store.mark_cancelled(
                99999, OrderState.CANCELLED_MANUAL, "x"
            )

    def test_cancel_non_enum_state_rejected(
        self, store: PendingOrderStore
    ) -> None:
        order = _enqueue_buy(store)
        with pytest.raises(ValueError, match="CANCELLED_"):
            store.mark_cancelled(order.id, "cancelled_halted")  # type: ignore[arg-type]


# --------------------------- expire_stale --------------------------- #
class TestExpireStale:
    def test_expire_stale_basic(self, store: PendingOrderStore) -> None:
        # 三条：两条过期，一条今日
        _enqueue_buy(store, code="A", match_date="2024-01-02")
        _enqueue_buy(store, code="B", match_date="2024-01-03")
        _enqueue_buy(store, code="C", match_date="2024-01-04")
        n = store.expire_stale(before_date="2024-01-04")
        assert n == 2
        states = {o.code: o.state for o in store.list()}
        assert states["A"] == OrderState.EXPIRED
        assert states["B"] == OrderState.EXPIRED
        assert states["C"] == OrderState.PENDING

    def test_expire_stale_skips_filled_and_cancelled(
        self, store: PendingOrderStore
    ) -> None:
        a = _enqueue_buy(store, code="A", match_date="2024-01-02")
        b = _enqueue_buy(store, code="B", match_date="2024-01-02")
        c = _enqueue_buy(store, code="C", match_date="2024-01-02")
        store.mark_filled(a.id, 1700, 100, 1)
        store.mark_cancelled(b.id, OrderState.CANCELLED_HALTED, "停牌")
        n = store.expire_stale(before_date="2024-01-04")
        assert n == 1  # 仅 C
        assert store.get(a.id).state == OrderState.FILLED  # type: ignore[union-attr]
        assert store.get(b.id).state == OrderState.CANCELLED_HALTED  # type: ignore[union-attr]
        assert store.get(c.id).state == OrderState.EXPIRED  # type: ignore[union-attr]

    def test_expire_stale_returns_zero_when_none(
        self, store: PendingOrderStore
    ) -> None:
        _enqueue_buy(store, code="A", match_date="2024-01-04")
        assert store.expire_stale(before_date="2024-01-03") == 0

    def test_expire_stale_validates_date_format(
        self, store: PendingOrderStore
    ) -> None:
        with pytest.raises(ValueError, match="before_date"):
            store.expire_stale(before_date="2024/01/04")


# --------------------------- get --------------------------- #
class TestGet:
    def test_get_returns_none_when_missing(
        self, store: PendingOrderStore
    ) -> None:
        assert store.get(99999) is None

    def test_get_roundtrip(self, store: PendingOrderStore) -> None:
        order = _enqueue_buy(store)
        fetched = store.get(order.id)
        assert fetched == order


# --------------------------- list / count --------------------------- #
class TestListAndCount:
    def _seed(self, store: PendingOrderStore) -> dict[str, PendingOrder]:
        a = _enqueue_buy(
            store, code="A", account_id=1, match_date="2024-01-03"
        )
        b = _enqueue_buy(
            store, code="B", account_id=1, match_date="2024-01-04"
        )
        c = _enqueue_buy(
            store, code="C", account_id=2, match_date="2024-01-04"
        )
        store.mark_filled(a.id, 1700, 100, 1)
        return {"A": a, "B": b, "C": c}

    def test_list_no_filter(self, store: PendingOrderStore) -> None:
        self._seed(store)
        rows = store.list()
        assert len(rows) == 3

    def test_list_filter_by_account(
        self, store: PendingOrderStore
    ) -> None:
        self._seed(store)
        rows = store.list(account_id=1)
        assert {r.code for r in rows} == {"A", "B"}
        assert store.count(account_id=1) == 2
        assert store.count(account_id=2) == 1

    def test_list_filter_by_single_state(
        self, store: PendingOrderStore
    ) -> None:
        self._seed(store)
        pending = store.list(state=OrderState.PENDING)
        assert {r.code for r in pending} == {"B", "C"}
        filled = store.list(state=OrderState.FILLED)
        assert {r.code for r in filled} == {"A"}

    def test_list_filter_by_state_list(
        self, store: PendingOrderStore
    ) -> None:
        self._seed(store)
        rows = store.list(state=[OrderState.PENDING, OrderState.FILLED])
        assert len(rows) == 3

    def test_list_state_empty_list_returns_empty(
        self, store: PendingOrderStore
    ) -> None:
        self._seed(store)
        assert store.list(state=[]) == []
        assert store.count(state=[]) == 0

    def test_list_filter_by_match_date(
        self, store: PendingOrderStore
    ) -> None:
        self._seed(store)
        rows = store.list(match_date="2024-01-04")
        assert {r.code for r in rows} == {"B", "C"}

    def test_list_filter_by_since_until(
        self, store: PendingOrderStore
    ) -> None:
        self._seed(store)
        rows = store.list(since="2024-01-04")
        assert {r.code for r in rows} == {"B", "C"}
        rows = store.list(until="2024-01-03")
        assert {r.code for r in rows} == {"A"}
        rows = store.list(since="2024-01-03", until="2024-01-03")
        assert {r.code for r in rows} == {"A"}

    def test_list_pagination(self, store: PendingOrderStore) -> None:
        for i in range(5):
            _enqueue_buy(
                store, code=f"S{i:02d}", match_date="2024-01-04"
            )
        page1 = store.list(limit=2, offset=0)
        page2 = store.list(limit=2, offset=2)
        page3 = store.list(limit=2, offset=4)
        assert len(page1) == 2
        assert len(page2) == 2
        assert len(page3) == 1
        # 三页拼起来应等于全部、且无重复
        ids = [o.id for o in page1 + page2 + page3]
        assert len(set(ids)) == 5

    def test_list_combined_filters(
        self, store: PendingOrderStore
    ) -> None:
        self._seed(store)
        rows = store.list(
            account_id=1,
            state=OrderState.PENDING,
            match_date="2024-01-04",
        )
        assert [r.code for r in rows] == ["B"]


# --------------------------- list_due_today --------------------------- #
class TestListDueToday:
    def test_list_due_today_explicit(
        self, store: PendingOrderStore
    ) -> None:
        a = _enqueue_buy(store, code="A", match_date="2024-01-03")
        _enqueue_buy(store, code="B", match_date="2024-01-04")
        store.mark_filled(a.id, 1700, 100, 1)  # A 已成交，不应出现
        _enqueue_buy(store, code="C", match_date="2024-01-03")
        rows = store.list_due_today(today="2024-01-03")
        assert {r.code for r in rows} == {"C"}

    def test_list_due_today_uses_clock_default(
        self,
        store: PendingOrderStore,
        virtual_clock: VirtualClock,
    ) -> None:
        # virtual_clock 在 2024-01-02
        _enqueue_buy(store, code="A", match_date="2024-01-02")
        _enqueue_buy(store, code="B", match_date="2024-01-03")
        rows = store.list_due_today()
        assert {r.code for r in rows} == {"A"}

    def test_list_due_today_validates(
        self, store: PendingOrderStore
    ) -> None:
        with pytest.raises(ValueError, match="today"):
            store.list_due_today(today="2024/01/03")


# --------------------------- stats_by_state --------------------------- #
class TestStatsByState:
    def test_stats_basic(self, store: PendingOrderStore) -> None:
        a = _enqueue_buy(store, code="A")
        b = _enqueue_buy(store, code="B")
        _enqueue_buy(store, code="C")
        store.mark_filled(a.id, 1700, 100, 1)
        store.mark_cancelled(b.id, OrderState.CANCELLED_LIMIT_UP, "涨停")
        stats = store.stats_by_state()
        assert stats == {
            OrderState.PENDING: 1,
            OrderState.FILLED: 1,
            OrderState.CANCELLED_LIMIT_UP: 1,
        }

    def test_stats_by_account(self, store: PendingOrderStore) -> None:
        _enqueue_buy(store, account_id=1, code="A")
        _enqueue_buy(store, account_id=2, code="B")
        stats = store.stats_by_state(account_id=1)
        assert stats == {OrderState.PENDING: 1}

    def test_stats_empty(self, store: PendingOrderStore) -> None:
        assert store.stats_by_state() == {}


# --------------------------- clear --------------------------- #
class TestClear:
    def test_clear_returns_count(self, store: PendingOrderStore) -> None:
        _enqueue_buy(store, code="A")
        _enqueue_buy(store, code="B")
        n = store.clear()
        assert n == 2
        assert store.list() == []

    def test_clear_empty_returns_zero(
        self, store: PendingOrderStore
    ) -> None:
        assert store.clear() == 0


# --------------------------- 时间注入 --------------------------- #
class TestClockInjection:
    def test_enqueue_uses_virtual_clock(
        self,
        store: PendingOrderStore,
        virtual_clock: VirtualClock,
    ) -> None:
        order = _enqueue_buy(store)
        # VirtualClock 默认 15:00:00
        assert order.as_of == "2024-01-02T15:00:00"
        assert order.created_at == "2024-01-02T15:00:00"
        assert order.updated_at == "2024-01-02T15:00:00"

    def test_mark_filled_advances_updated_at(
        self,
        store: PendingOrderStore,
        virtual_clock: VirtualClock,
    ) -> None:
        order = _enqueue_buy(store)
        # 推进到次日 09:35
        virtual_clock.advance(days=1)
        virtual_clock.set_intra_day(9, 35, 0)
        filled = store.mark_filled(order.id, 1705, 100, 999)
        assert filled.created_at == "2024-01-02T15:00:00"
        assert filled.updated_at == "2024-01-03T09:35:00"

    def test_mark_cancelled_advances_updated_at(
        self,
        store: PendingOrderStore,
        virtual_clock: VirtualClock,
    ) -> None:
        order = _enqueue_buy(store)
        virtual_clock.advance(days=1)
        cancelled = store.mark_cancelled(
            order.id, OrderState.CANCELLED_HALTED, "停牌"
        )
        assert cancelled.updated_at.startswith("2024-01-03")
        assert cancelled.created_at.startswith("2024-01-02")


# --------------------------- 持久化 --------------------------- #
class TestPersistence:
    def test_data_survives_reopen(self, tmp_path: Path) -> None:
        path = tmp_path / "pending.db"
        s1 = PendingOrderStore(db_path=path)
        order = _enqueue_buy(s1)
        s2 = PendingOrderStore(db_path=path)
        fetched = s2.get(order.id)
        assert fetched is not None
        assert fetched.code == order.code


# --------------------------- 索引 --------------------------- #
class TestIndexes:
    def test_list_due_today_uses_index(
        self, store: PendingOrderStore
    ) -> None:
        """1000 行中只 10 条 match=今日，确保查询走 ix_pending_state，不全表扫。"""
        for i in range(995):
            _enqueue_buy(
                store,
                code=f"P{i:04d}",
                match_date=f"2024-02-{(i % 27) + 1:02d}",
            )
        for i in range(10):
            _enqueue_buy(
                store, code=f"D{i:02d}", match_date="2024-01-03"
            )
        # 验证执行计划走索引
        with store._connect() as conn:
            plan = conn.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM pending_orders "
                "WHERE state = ? AND match_date = ?",
                (OrderState.PENDING.value, "2024-01-03"),
            ).fetchall()
        plan_text = " ".join(str(r["detail"]) for r in plan).lower()
        assert "ix_pending_state" in plan_text or "using index" in plan_text
        # 业务正确性
        rows = store.list_due_today(today="2024-01-03")
        assert len(rows) == 10

    def test_list_by_account_uses_index(
        self, store: PendingOrderStore
    ) -> None:
        for i in range(50):
            _enqueue_buy(
                store, account_id=i % 5, code=f"X{i:03d}"
            )
        with store._connect() as conn:
            plan = conn.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM pending_orders "
                "WHERE account_id = ? AND match_date = ?",
                (1, "2024-01-03"),
            ).fetchall()
        plan_text = " ".join(str(r["detail"]) for r in plan).lower()
        assert (
            "ix_pending_account" in plan_text
            or "using index" in plan_text
        )


# --------------------------- 单例 --------------------------- #
class TestDefaultStore:
    def test_singleton_returns_same_instance(self) -> None:
        reset_default_store()
        try:
            s1 = get_default_store()
            s2 = get_default_store()
            assert s1 is s2
            assert s1.db_path == DEFAULT_DB_PATH
        finally:
            reset_default_store()

    def test_reset_creates_new_instance(self) -> None:
        reset_default_store()
        try:
            s1 = get_default_store()
            reset_default_store()
            s2 = get_default_store()
            assert s1 is not s2
        finally:
            reset_default_store()
