"""scripts.eod_match 单测.

策略：
- 全部外部依赖（halts / parquet 读取 / 飞书 / broker）通过 monkeypatch 替换为内存桩；
- :class:`AccountManager`、:class:`PendingOrderStore` 都用 ``tmp_path`` 隔离；
- 时钟 :mod:`utils.clock` 使用 :class:`VirtualClock` 锁定 ``2026-05-05``（周二）。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from broker import accounts as accounts_mod
from data import pending_orders as pending_mod
from data.pending_orders import OrderState
from scripts import eod_match
from utils.clock import VirtualClock, reset_clock, set_clock


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# Fixtures
# ---------------------------------------------------------------------- #
@pytest.fixture
def virtual_clock() -> Iterator[VirtualClock]:
    clock = VirtualClock(date(2026, 5, 5))
    set_clock(clock)
    yield clock
    reset_clock()


@pytest.fixture
def isolated_manager(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> accounts_mod.AccountManager:
    mgr = accounts_mod.AccountManager(
        registry_path=tmp_path / "accounts.db",
        accounts_dir=tmp_path / "accounts",
    )
    monkeypatch.setattr(accounts_mod, "_DEFAULT", mgr)
    return mgr


@pytest.fixture
def isolated_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> pending_mod.PendingOrderStore:
    store = pending_mod.PendingOrderStore(db_path=tmp_path / "pending.db")
    monkeypatch.setattr(pending_mod, "_DEFAULT", store)
    return store


@pytest.fixture
def stub_externals(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """打桩 _fetch_match_data + 飞书。"""
    state: dict[str, Any] = {
        "match_data": {},  # code -> MatchData
        "feishu_calls": [],
        "feishu_succeed": True,
    }

    def _fake_fetch(
        codes: set[str], target_date: date
    ) -> dict[str, eod_match.MatchData]:
        out: dict[str, eod_match.MatchData] = {}
        for code in codes:
            md = state["match_data"].get(code)
            if md is None:
                md = eod_match.MatchData(
                    code=code,
                    open_price=0.0,
                    prev_close=0.0,
                    avg_5d_amount=0.0,
                    is_halted=False,
                    is_missing=True,
                )
            out[code] = md
        return out

    monkeypatch.setattr(eod_match, "_fetch_match_data", _fake_fetch)

    def _fake_feishu(**kwargs: Any) -> bool:
        state["feishu_calls"].append(kwargs)
        return state["feishu_succeed"]

    monkeypatch.setattr(
        eod_match.feishu_mod, "send_daily_summary", _fake_feishu
    )

    return state


# ---------------------------------------------------------------------- #
# 工具
# ---------------------------------------------------------------------- #
def _make_account(
    mgr: accounts_mod.AccountManager,
    name: str = "保守",
    cash: float = 1_000_000.0,
) -> int:
    return mgr.create(name, cash, strategy_id="sma_cross").id


def _enqueue_buy(
    store: pending_mod.PendingOrderStore,
    account_id: int,
    code: str,
    name: str = "测试股",
    qty: float = 1000.0,
    target_price: float = 10.0,
    match_date: str = "2026-05-05",
) -> int:
    return store.enqueue(
        account_id=account_id,
        code=code,
        name=name,
        side="BUY",
        qty=qty,
        target_price=target_price,
        match_date=match_date,
    ).id


def _enqueue_sell(
    store: pending_mod.PendingOrderStore,
    account_id: int,
    code: str,
    name: str = "测试股",
    qty: float = 100.0,
    target_price: float = 10.0,
    match_date: str = "2026-05-05",
) -> int:
    return store.enqueue(
        account_id=account_id,
        code=code,
        name=name,
        side="SELL",
        qty=qty,
        target_price=target_price,
        match_date=match_date,
    ).id


def _md(
    code: str = "600519",
    open_price: float = 100.0,
    prev_close: float = 100.0,
    avg_5d_amount: float = 1_000_000_000.0,
    is_halted: bool = False,
    is_missing: bool = False,
) -> eod_match.MatchData:
    return eod_match.MatchData(
        code=code,
        open_price=open_price,
        prev_close=prev_close,
        avg_5d_amount=avg_5d_amount,
        is_halted=is_halted,
        is_missing=is_missing,
    )


# ---------------------------------------------------------------------- #
# 测试 1: 基础成交
# ---------------------------------------------------------------------- #
def test_basic_buy_filled(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager)
    order_id = _enqueue_buy(
        isolated_pending, aid, code="600519", qty=100.0, target_price=100.0
    )
    stub_externals["match_data"]["600519"] = _md(
        open_price=101.0,
        prev_close=100.0,
        avg_5d_amount=10_000_000_000.0,  # 大流动性，足以全部成交
    )

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert result.pending_processed == 1
    assert result.filled == 1
    assert result.partial == 0
    assert sum(result.cancelled_breakdown.values()) == 0

    # 订单状态变成 FILLED，且 fill_price = open
    order = isolated_pending.get(order_id)
    assert order is not None
    assert order.state == OrderState.FILLED
    assert order.fill_price == 101.0  # 关键：fill_price = open
    assert order.fill_qty == 100.0
    assert order.filled_trade_id is not None and order.filled_trade_id > 0


# ---------------------------------------------------------------------- #
# 测试 2: 涨停拒绝
# ---------------------------------------------------------------------- #
def test_buy_rejected_limit_up(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager)
    oid = _enqueue_buy(isolated_pending, aid, code="600519")
    # prev_close=100 → upper=110；open=110 ≥ 110*0.999=109.89 → 拒
    stub_externals["match_data"]["600519"] = _md(
        open_price=110.0, prev_close=100.0
    )

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert result.filled == 0
    assert result.cancelled_breakdown.get(
        OrderState.CANCELLED_LIMIT_UP.value
    ) == 1
    order = isolated_pending.get(oid)
    assert order is not None
    assert order.state == OrderState.CANCELLED_LIMIT_UP


# ---------------------------------------------------------------------- #
# 测试 3: 跌停拒绝（SELL）
# ---------------------------------------------------------------------- #
def test_sell_rejected_limit_down(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager)
    # 先建仓，让 SELL 不至于命中持仓不足
    broker = isolated_manager.get_broker(aid)
    broker.submit_order(
        code="600519",
        name="贵州茅台",
        side="BUY",
        price=100.0,
        qty=200.0,
        prev_close=100.0,
        is_halted=False,
        enforce_ashare_rules=True,
    )
    # 让 T+1 锁释放
    broker.release_t1_locks(today="2026-05-05")

    oid = _enqueue_sell(isolated_pending, aid, code="600519", qty=100.0)
    # prev_close=100 → lower=90；open=90 ≤ 90*1.001=90.09 → 拒
    stub_externals["match_data"]["600519"] = _md(
        open_price=90.0, prev_close=100.0
    )

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert result.filled == 0
    assert result.cancelled_breakdown.get(
        OrderState.CANCELLED_LIMIT_DOWN.value
    ) == 1
    order = isolated_pending.get(oid)
    assert order is not None
    assert order.state == OrderState.CANCELLED_LIMIT_DOWN


# ---------------------------------------------------------------------- #
# 测试 4: 停牌拒绝
# ---------------------------------------------------------------------- #
def test_halted_rejected(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager)
    oid = _enqueue_buy(isolated_pending, aid, code="600519")
    stub_externals["match_data"]["600519"] = _md(
        open_price=100.0, prev_close=100.0, is_halted=True
    )

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert result.filled == 0
    assert result.cancelled_breakdown.get(
        OrderState.CANCELLED_HALTED.value
    ) == 1
    order = isolated_pending.get(oid)
    assert order is not None
    assert order.state == OrderState.CANCELLED_HALTED


# ---------------------------------------------------------------------- #
# 测试 5: 流动性截断（partial）
# ---------------------------------------------------------------------- #
def test_liquidity_truncate_partial(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager)
    # 请求 1000 股；avg_5d_amount=300_000，liquidity_pct=0.01 → max_amount=3_000
    # max_qty = (3_000 / 10.0) // 100 * 100 = 300
    oid = _enqueue_buy(
        isolated_pending,
        aid,
        code="600519",
        qty=1000.0,
        target_price=10.0,
    )
    stub_externals["match_data"]["600519"] = _md(
        open_price=10.0,
        prev_close=10.0,
        avg_5d_amount=300_000.0,
    )

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert result.filled == 0
    assert result.partial == 1
    order = isolated_pending.get(oid)
    assert order is not None
    assert order.state == OrderState.PARTIAL
    assert order.fill_qty == 300.0
    assert order.fill_price == 10.0


# ---------------------------------------------------------------------- #
# 测试 6: 流动性过低（max_qty < 100）
# ---------------------------------------------------------------------- #
def test_liquidity_too_low(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager)
    oid = _enqueue_buy(
        isolated_pending,
        aid,
        code="600519",
        qty=1000.0,
        target_price=10.0,
    )
    # avg_5d_amount=50_000 → max_amount=500 → max_qty=floor(50/100)*100=0
    stub_externals["match_data"]["600519"] = _md(
        open_price=10.0,
        prev_close=10.0,
        avg_5d_amount=50_000.0,
    )

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert result.filled == 0
    assert result.cancelled_breakdown.get(
        OrderState.CANCELLED_LIQUIDITY.value
    ) == 1
    order = isolated_pending.get(oid)
    assert order is not None
    assert order.state == OrderState.CANCELLED_LIQUIDITY


# ---------------------------------------------------------------------- #
# 测试 7: 现金不足
# ---------------------------------------------------------------------- #
def test_insufficient_cash(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    # 仅 5_000 现金，买 100 股 @ 100 = 10_000 → 不够
    aid = _make_account(isolated_manager, cash=5_000.0)
    oid = _enqueue_buy(
        isolated_pending,
        aid,
        code="600519",
        qty=100.0,
        target_price=100.0,
    )
    stub_externals["match_data"]["600519"] = _md(
        open_price=100.0,
        prev_close=100.0,
        avg_5d_amount=10_000_000_000.0,
    )

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert result.filled == 0
    assert result.cancelled_breakdown.get(
        OrderState.CANCELLED_INSUFFICIENT_CASH.value
    ) == 1
    order = isolated_pending.get(oid)
    assert order is not None
    assert order.state == OrderState.CANCELLED_INSUFFICIENT_CASH


# ---------------------------------------------------------------------- #
# 测试 8: 持仓不足（SELL）
# ---------------------------------------------------------------------- #
def test_insufficient_position(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager)
    # 没建仓直接 SELL
    oid = _enqueue_sell(isolated_pending, aid, code="600519", qty=100.0)
    stub_externals["match_data"]["600519"] = _md(
        open_price=100.0,
        prev_close=100.0,
        avg_5d_amount=10_000_000_000.0,
    )

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert result.filled == 0
    assert result.cancelled_breakdown.get(
        OrderState.CANCELLED_INSUFFICIENT_POSITION.value
    ) == 1
    order = isolated_pending.get(oid)
    assert order is not None
    assert order.state == OrderState.CANCELLED_INSUFFICIENT_POSITION


# ---------------------------------------------------------------------- #
# 测试 9: expire_stale 调用
# ---------------------------------------------------------------------- #
def test_expire_stale_called(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager)
    # 一条昨日的 PENDING（match_date=2026-05-04），不会被 list_due_today 取到
    stale_id = isolated_pending.enqueue(
        account_id=aid,
        code="600519",
        name="测试",
        side="BUY",
        qty=100.0,
        target_price=10.0,
        match_date="2026-05-04",
    ).id

    eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    # 跑完后过期
    stale = isolated_pending.get(stale_id)
    assert stale is not None
    assert stale.state == OrderState.EXPIRED


# ---------------------------------------------------------------------- #
# 测试 10: release_t1_locks 调用（每账户）
# ---------------------------------------------------------------------- #
def test_release_t1_locks_called_per_account(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    aid_1 = _make_account(isolated_manager, name="A")
    aid_2 = _make_account(isolated_manager, name="B")

    called: list[tuple[int, str | None]] = []
    original = eod_match.PaperBroker.release_t1_locks

    def _spy(self: Any, today: str | None = None) -> int:
        # 不能用 manager.get_broker 反向定位，干脆把 broker 自身作为 key
        called.append((id(self), today))
        return original(self, today)

    monkeypatch.setattr(eod_match.PaperBroker, "release_t1_locks", _spy)

    eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    # 至少调了 2 次（两个账户都跑）
    today_calls = [
        c for c in called if c[1] == "2026-05-05"
    ]
    assert len(today_calls) >= 2
    # 跑完所有撮合后没有更多调用
    del aid_1, aid_2


# ---------------------------------------------------------------------- #
# 测试 11: take_snapshot 调用（每账户）
# ---------------------------------------------------------------------- #
def test_take_snapshot_called_per_account(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid_1 = _make_account(isolated_manager, name="A")
    aid_2 = _make_account(isolated_manager, name="B")

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert set(result.accounts_snapshotted) >= {aid_1, aid_2}
    # 每个账户都生成了快照
    for aid in (aid_1, aid_2):
        broker = isolated_manager.get_broker(aid)
        snaps = broker.list_snapshots(limit=10)
        assert any(s.date == "2026-05-05" for s in snaps), (
            f"account #{aid} 没有 2026-05-05 snapshot"
        )


# ---------------------------------------------------------------------- #
# 测试 12: 数据缺失 → CANCELLED_DATA_MISSING
# ---------------------------------------------------------------------- #
def test_data_missing_cancelled(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager)
    oid = _enqueue_buy(isolated_pending, aid, code="999999")
    # 不放任何 match_data → 桩返回 is_missing=True

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert result.filled == 0
    assert result.cancelled_breakdown.get(
        OrderState.CANCELLED_DATA_MISSING.value
    ) == 1
    order = isolated_pending.get(oid)
    assert order is not None
    assert order.state == OrderState.CANCELLED_DATA_MISSING


# ---------------------------------------------------------------------- #
# 测试 13: push=False 时飞书不调用
# ---------------------------------------------------------------------- #
def test_push_false_skips_feishu(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    _make_account(isolated_manager)

    eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert stub_externals["feishu_calls"] == []


def test_push_true_calls_feishu(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    _make_account(isolated_manager)

    eod_match.main(
        target_date=date(2026, 5, 5),
        push=True,
        logs_dir=tmp_path / "match_logs",
    )

    assert len(stub_externals["feishu_calls"]) == 1


# ---------------------------------------------------------------------- #
# 测试 14: MatchResult 字段计数（3 fills + 2 cancelled_halted + 1 partial）
# ---------------------------------------------------------------------- #
def test_match_result_field_counts(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager, cash=10_000_000.0)

    # 3 BUY 全部成交
    for code in ("600519", "600036", "600000"):
        _enqueue_buy(
            isolated_pending,
            aid,
            code=code,
            qty=100.0,
            target_price=10.0,
        )
        stub_externals["match_data"][code] = _md(
            code=code,
            open_price=10.0,
            prev_close=10.0,
            avg_5d_amount=10_000_000_000.0,
        )

    # 2 BUY 停牌
    for code in ("000001", "000002"):
        _enqueue_buy(
            isolated_pending,
            aid,
            code=code,
            qty=100.0,
            target_price=10.0,
        )
        stub_externals["match_data"][code] = _md(
            code=code,
            open_price=10.0,
            prev_close=10.0,
            is_halted=True,
        )

    # 1 BUY 部分成交（流动性截断）
    _enqueue_buy(
        isolated_pending,
        aid,
        code="600585",
        qty=1000.0,
        target_price=10.0,
    )
    stub_externals["match_data"]["600585"] = _md(
        code="600585",
        open_price=10.0,
        prev_close=10.0,
        avg_5d_amount=300_000.0,  # max_qty=300 < requested 1000
    )

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    assert result.pending_processed == 6
    assert result.filled == 3
    assert result.partial == 1
    assert result.cancelled_breakdown.get(
        OrderState.CANCELLED_HALTED.value
    ) == 2
    assert sum(result.cancelled_breakdown.values()) == 2
    # log path + 序列化
    assert result.log_path.exists()
    assert len(result.outcomes) == 6


# ---------------------------------------------------------------------- #
# 额外：to_serializable 健壮性
# ---------------------------------------------------------------------- #
def test_to_serializable_shape(
    virtual_clock: VirtualClock,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    aid = _make_account(isolated_manager)
    _enqueue_buy(isolated_pending, aid, code="600519")
    stub_externals["match_data"]["600519"] = _md(
        open_price=10.0,
        prev_close=10.0,
        avg_5d_amount=10_000_000_000.0,
    )

    result = eod_match.main(
        target_date=date(2026, 5, 5),
        push=False,
        logs_dir=tmp_path / "match_logs",
    )

    payload = result.to_serializable()
    assert payload["target_date"] == "2026-05-05"
    assert payload["pending_processed"] == 1
    assert payload["filled"] == 1
    assert isinstance(payload["cancelled_breakdown"], dict)
    assert isinstance(payload["outcomes"], list)
    assert payload["outcomes"][0]["state"] == OrderState.FILLED.value
