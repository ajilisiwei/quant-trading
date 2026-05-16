"""broker.paper 单元测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from broker.paper import (
    DEFAULT_COMMISSION,
    DEFAULT_INITIAL_CASH,
    InsufficientCash,
    InsufficientPosition,
    InvalidOrder,
    PaperBroker,
)


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# Fixtures
# ---------------------------------------------------------------------- #
@pytest.fixture
def broker(tmp_path: Path) -> PaperBroker:
    return PaperBroker(
        db_path=tmp_path / "paper.db",
        initial_cash=100_000.0,
        commission=2.5e-4,
    )


# ---------------------------------------------------------------------- #
# 初始化
# ---------------------------------------------------------------------- #
class TestInit:
    def test_initial_cash_persisted(self, tmp_path: Path) -> None:
        b = PaperBroker(db_path=tmp_path / "p.db", initial_cash=50_000)
        assert b.get_cash() == pytest.approx(50_000)
        assert b.get_initial_cash() == pytest.approx(50_000)

    def test_reopen_keeps_state(self, tmp_path: Path) -> None:
        db = tmp_path / "p.db"
        b1 = PaperBroker(db_path=db, initial_cash=70_000)
        b1.submit_order("000001", "平安", "BUY", 11.0, 100)
        cash_after_buy = b1.get_cash()
        del b1
        # 重开同一个 db，状态应保留
        b2 = PaperBroker(db_path=db, initial_cash=999_999)  # initial_cash 被忽略
        assert b2.get_cash() == pytest.approx(cash_after_buy)
        assert b2.get_initial_cash() == pytest.approx(70_000)

    def test_negative_initial_cash_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="initial_cash"):
            PaperBroker(db_path=tmp_path / "p.db", initial_cash=-1)

    def test_invalid_commission_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="commission"):
            PaperBroker(db_path=tmp_path / "p.db", commission=1.5)
        with pytest.raises(ValueError, match="commission"):
            PaperBroker(db_path=tmp_path / "p.db", commission=-0.1)


# ---------------------------------------------------------------------- #
# BUY
# ---------------------------------------------------------------------- #
class TestBuy:
    def test_creates_new_position(self, broker: PaperBroker) -> None:
        trade = broker.submit_order("600506", "统一", "BUY", 22.64, 100)
        assert trade.side == "BUY"
        assert trade.id > 0
        assert trade.commission == pytest.approx(22.64 * 100 * 2.5e-4)
        assert trade.cash_delta < 0

        positions = broker.get_positions({"600506": 22.64})
        assert "600506" in positions
        pos = positions["600506"]
        assert pos.qty == 100
        assert pos.cost == pytest.approx(22.64)
        assert pos.market_value == pytest.approx(2264.0)

    def test_cash_decreases_by_gross_plus_commission(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        # 100,000 - 1,000 - 0.25 = 98,999.75
        assert broker.get_cash() == pytest.approx(98_999.75)

    def test_average_cost_on_second_buy(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        broker.submit_order("000001", "平安", "BUY", 12.0, 100)
        positions = broker.get_positions({})
        # avg_cost = (100*10 + 100*12) / 200 = 11.0
        assert positions["000001"].cost == pytest.approx(11.0)
        assert positions["000001"].qty == 200

    def test_insufficient_cash_raises(self, broker: PaperBroker) -> None:
        with pytest.raises(InsufficientCash):
            broker.submit_order("000001", "平安", "BUY", 10.0, 100_000)
        # 应该没写任何状态
        assert broker.get_cash() == pytest.approx(100_000)
        assert broker.get_positions({}) == {}
        assert broker.list_trades() == []


# ---------------------------------------------------------------------- #
# SELL
# ---------------------------------------------------------------------- #
class TestSell:
    def test_reduces_position_and_increases_cash(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 200)
        broker.release_t1_locks(today="9999-01-01")  # 模拟 T+1 释放
        cash_before_sell = broker.get_cash()
        trade = broker.submit_order("000001", "平安", "SELL", 12.0, 100)
        assert trade.side == "SELL"
        expected_delta = 12.0 * 100 - 12.0 * 100 * 2.5e-4
        assert trade.cash_delta == pytest.approx(expected_delta)
        assert broker.get_cash() == pytest.approx(cash_before_sell + expected_delta)
        positions = broker.get_positions({})
        assert positions["000001"].qty == 100

    def test_full_sell_removes_position(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        broker.release_t1_locks(today="9999-01-01")
        broker.submit_order("000001", "平安", "SELL", 11.0, 100)
        assert broker.get_positions({}) == {}

    def test_insufficient_position_raises(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        broker.release_t1_locks(today="9999-01-01")
        with pytest.raises(InsufficientPosition):
            broker.submit_order("000001", "平安", "SELL", 12.0, 200)

    def test_sell_without_position_raises(self, broker: PaperBroker) -> None:
        with pytest.raises(InsufficientPosition):
            broker.submit_order("999999", "X", "SELL", 10.0, 100)


# ---------------------------------------------------------------------- #
# 输入校验
# ---------------------------------------------------------------------- #
class TestInputValidation:
    def test_unknown_side(self, broker: PaperBroker) -> None:
        with pytest.raises(InvalidOrder, match="side"):
            broker.submit_order("000001", "x", "HOLD", 10.0, 100)

    def test_zero_qty(self, broker: PaperBroker) -> None:
        with pytest.raises(InvalidOrder, match="qty"):
            broker.submit_order("000001", "x", "BUY", 10.0, 0)

    def test_negative_price(self, broker: PaperBroker) -> None:
        with pytest.raises(InvalidOrder, match="price"):
            broker.submit_order("000001", "x", "BUY", -1.0, 100)


# ---------------------------------------------------------------------- #
# 净值与盈亏
# ---------------------------------------------------------------------- #
class TestPortfolioValue:
    def test_value_with_no_positions(self, broker: PaperBroker) -> None:
        assert broker.get_portfolio_value({}) == pytest.approx(100_000)

    def test_value_with_positions_uses_prices(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)  # cost 1000 + comm 0.25
        # 当前价上涨到 12
        value = broker.get_portfolio_value({"000001": 12.0})
        # cash = 100000 - 1000.25 = 98999.75
        # market_value = 100 * 12 = 1200
        # total = 100199.75
        assert value == pytest.approx(100_199.75)

    def test_value_falls_back_to_cost_when_price_missing(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        # 不传 prices，默认用 cost 估值
        value = broker.get_portfolio_value({})
        # cash 98999.75 + 100 * 10 = 99999.75
        assert value == pytest.approx(99_999.75)


class TestDailyPnl:
    def test_no_snapshot_uses_initial_cash(self, broker: PaperBroker) -> None:
        # 初始时净值 = 初始资金，盈亏 = 0
        assert broker.get_daily_pnl_pct({}) == pytest.approx(0.0)

    def test_pnl_after_snapshot(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        # 设置基线快照（按 12 元估值）
        broker.take_snapshot({"000001": 12.0}, date="2026-04-29")
        # 第二天，价格涨到 15
        pnl_pct = broker.get_daily_pnl_pct({"000001": 15.0})
        # baseline = 98999.75 + 1200 = 100199.75
        # current  = 98999.75 + 1500 = 100499.75
        # pct = 300 / 100199.75 ≈ 0.2994%
        assert pnl_pct == pytest.approx(0.2994, abs=0.01)


# ---------------------------------------------------------------------- #
# 快照
# ---------------------------------------------------------------------- #
class TestSnapshot:
    def test_take_snapshot_returns_correct_values(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        snap = broker.take_snapshot({"000001": 12.0}, date="2026-04-30")
        assert snap.date == "2026-04-30"
        assert snap.cash == pytest.approx(98_999.75)
        assert snap.positions_value == pytest.approx(1200.0)
        assert snap.portfolio_value == pytest.approx(100_199.75)

    def test_snapshot_upsert(self, broker: PaperBroker) -> None:
        broker.take_snapshot({}, date="2026-04-30")
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        # 同一天再次快照应覆盖
        snap = broker.take_snapshot({"000001": 12.0}, date="2026-04-30")
        all_snaps = broker.list_snapshots()
        assert len(all_snaps) == 1
        assert all_snaps[0].portfolio_value == pytest.approx(snap.portfolio_value)

    def test_list_snapshots_orders_by_date_desc(self, broker: PaperBroker) -> None:
        broker.take_snapshot({}, date="2026-04-29")
        broker.take_snapshot({}, date="2026-04-30")
        broker.take_snapshot({}, date="2026-04-28")
        dates = [s.date for s in broker.list_snapshots()]
        assert dates == ["2026-04-30", "2026-04-29", "2026-04-28"]

    def test_take_snapshot_warns_when_prices_missing_for_held_positions(
        self, broker: PaperBroker, caplog: pytest.LogCaptureFixture
    ) -> None:
        """C1 回归：缺价兜底必须发 WARNING，否则净值连续多日冻结被静默吞掉."""
        import logging
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        with caplog.at_level(logging.WARNING, logger="broker.paper"):
            broker.take_snapshot({}, date="2026-04-30")
        # 至少有一条 WARNING 提及 take_snapshot 与缺失代码
        assert any(
            "take_snapshot" in r.message and "000001" in r.message
            for r in caplog.records
            if r.levelno == logging.WARNING
        ), f"未发出价格缺失 WARNING，实际日志: {[r.message for r in caplog.records]}"


# ---------------------------------------------------------------------- #
# Trade 流水
# ---------------------------------------------------------------------- #
class TestTradesLog:
    def test_list_trades_in_reverse_order(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "A", "BUY", 10.0, 100)
        # qty=10 不是 100 倍数，关掉 A 股规则只测排序逻辑
        broker.submit_order("600519", "B", "BUY", 1700.0, 10, enforce_ashare_rules=False)
        trades = broker.list_trades(limit=10)
        assert len(trades) == 2
        assert trades[0].code == "600519"
        assert trades[1].code == "000001"

    def test_limit(self, broker: PaperBroker) -> None:
        for _ in range(5):
            broker.submit_order(
                "000001", "A", "BUY", 10.0, 1, enforce_ashare_rules=False
            )
        assert len(broker.list_trades(limit=3)) == 3
        assert len(broker.list_trades(limit=0)) == 0


# ---------------------------------------------------------------------- #
# Risk Context
# ---------------------------------------------------------------------- #
class TestRiskContext:
    def test_includes_positions_and_pnl(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        broker.take_snapshot({"000001": 10.0}, date="2026-04-29")
        ctx = broker.get_risk_context({"000001": 12.0})
        assert ctx.portfolio_value > 0
        assert "000001" in ctx.positions
        assert ctx.positions["000001"].qty == 100
        assert ctx.daily_pnl_pct > 0  # 价格上涨

    def test_includes_todays_trade_count(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        broker.submit_order("600519", "茅台", "BUY", 100.0, 100)
        ctx = broker.get_risk_context({"000001": 10.0, "600519": 100.0})
        # 当日两笔成交都应该被计入
        assert ctx.todays_trade_count == 2


class TestCountTradesOn:
    def test_counts_only_target_date(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        # 默认应该是今天
        assert broker.count_trades_on() >= 1
        # 未来某天应该是 0
        assert broker.count_trades_on("2099-01-01") == 0

    def test_returns_zero_for_empty_db(self, broker: PaperBroker) -> None:
        assert broker.count_trades_on("2026-01-01") == 0


# ---------------------------------------------------------------------- #
# 事务
# ---------------------------------------------------------------------- #
class TestAtomicity:
    def test_failed_buy_does_not_pollute_state(self, broker: PaperBroker) -> None:
        # 先买一笔成功的
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        cash_before = broker.get_cash()
        trades_before = len(broker.list_trades())
        # 再买一笔现金不够的
        with pytest.raises(InsufficientCash):
            broker.submit_order("000001", "平安", "BUY", 100_000.0, 100)
        # 状态应当完全不变
        assert broker.get_cash() == pytest.approx(cash_before)
        assert len(broker.list_trades()) == trades_before

    def test_failed_sell_does_not_pollute_state(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        cash_before = broker.get_cash()
        with pytest.raises(InsufficientPosition):
            broker.submit_order("000001", "平安", "SELL", 10.0, 200)
        assert broker.get_cash() == pytest.approx(cash_before)
        # 持仓也未变
        assert broker.get_positions({})["000001"].qty == 100


# ---------------------------------------------------------------------- #
# 默认值
# ---------------------------------------------------------------------- #
def test_default_constants() -> None:
    assert DEFAULT_INITIAL_CASH == 1_000_000.0
    assert DEFAULT_COMMISSION == 2.5e-4


# ---------------------------------------------------------------------- #
# 多市场 / 加密货币（浮点 qty）
# ---------------------------------------------------------------------- #
class TestMultiMarket:
    def test_default_market_currency(self, broker: PaperBroker) -> None:
        trade = broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        assert trade.market == "ASHARE"
        assert trade.currency == "RMB"

    def test_explicit_crypto_market(self, broker: PaperBroker) -> None:
        # 加密下单：浮点 qty + USDT 计价
        trade = broker.submit_order(
            "BTC/USDT", "Bitcoin", "BUY", 50000.0, 0.001,
            market="BINANCE", currency="USDT",
        )
        assert trade.market == "BINANCE"
        assert trade.currency == "USDT"
        assert trade.qty == pytest.approx(0.001)
        # 成本 = 50, 加 commission ≈ 0.0125
        assert trade.cash_delta == pytest.approx(-50.0125)

    def test_fractional_quantity_persists(self, broker: PaperBroker) -> None:
        broker.submit_order(
            "BTC/USDT", "Bitcoin", "BUY", 50000.0, 0.0005,
            market="BINANCE", currency="USDT",
        )
        broker.submit_order(
            "BTC/USDT", "Bitcoin", "BUY", 50000.0, 0.00025,
            market="BINANCE", currency="USDT",
        )
        positions = broker.get_positions({})
        assert positions["BTC/USDT"].qty == pytest.approx(0.00075)
        assert positions["BTC/USDT"].market == "BINANCE"
        assert positions["BTC/USDT"].currency == "USDT"

    def test_partial_sell_fractional(self, broker: PaperBroker) -> None:
        broker.submit_order(
            "ETH/USDT", "Ether", "BUY", 3000.0, 0.5,
            market="BINANCE", currency="USDT",
        )
        broker.submit_order(
            "ETH/USDT", "Ether", "SELL", 3100.0, 0.3,
            market="BINANCE", currency="USDT",
        )
        positions = broker.get_positions({})
        assert positions["ETH/USDT"].qty == pytest.approx(0.2)

    def test_full_sell_removes_fractional_position(self, broker: PaperBroker) -> None:
        broker.submit_order(
            "ETH/USDT", "Ether", "BUY", 3000.0, 0.5,
            market="BINANCE", currency="USDT",
        )
        broker.submit_order(
            "ETH/USDT", "Ether", "SELL", 3100.0, 0.5,
            market="BINANCE", currency="USDT",
        )
        positions = broker.get_positions({})
        assert "ETH/USDT" not in positions

    def test_insufficient_position_fractional(self, broker: PaperBroker) -> None:
        broker.submit_order(
            "ETH/USDT", "Ether", "BUY", 3000.0, 0.5,
            market="BINANCE", currency="USDT",
        )
        with pytest.raises(InsufficientPosition):
            broker.submit_order(
                "ETH/USDT", "Ether", "SELL", 3100.0, 1.0,
                market="BINANCE", currency="USDT",
            )

    def test_trade_log_preserves_market(self, broker: PaperBroker) -> None:
        broker.submit_order(
            "BTC/USDT", "Bitcoin", "BUY", 50000.0, 0.001,
            market="BINANCE", currency="USDT",
        )
        trades = broker.list_trades()
        assert trades[0].market == "BINANCE"
        assert trades[0].currency == "USDT"


# ---------------------------------------------------------------------- #
# Snapshot currency
# ---------------------------------------------------------------------- #
class TestSnapshotCurrency:
    def test_default_currency(self, broker: PaperBroker) -> None:
        snap = broker.take_snapshot({})
        assert snap.currency == "RMB"

    def test_custom_currency(self, tmp_path) -> None:
        from broker.paper import PaperBroker

        b = PaperBroker(
            db_path=tmp_path / "p.db", initial_cash=10_000.0, currency="USDT"
        )
        snap = b.take_snapshot({})
        assert snap.currency == "USDT"


# ---------------------------------------------------------------------- #
# reset() （C3）
# ---------------------------------------------------------------------- #
class TestReset:
    def test_reset_restores_cash_and_clears_tables(
        self, broker: PaperBroker
    ) -> None:
        # 制造非平凡状态（fixture initial_cash=100_000）
        broker.submit_order(
            code="600506", name="统一", side="BUY", price=22.64, qty=100
        )
        snap1 = broker.take_snapshot(prices={"600506": 22.64})
        assert snap1.portfolio_value > 0
        assert len(broker.list_trades(limit=10)) == 1
        assert len(broker.get_positions({"600506": 22.64})) == 1

        initial = broker.get_initial_cash()
        broker.reset()

        assert broker.get_cash() == initial
        assert broker.list_trades(limit=10) == []
        assert broker.list_snapshots(limit=10) == []
        assert broker.get_positions({}) == {}

    def test_reset_idempotent(self, broker: PaperBroker) -> None:
        broker.reset()
        broker.reset()  # 不抛
        assert broker.get_cash() == broker.get_initial_cash()


# ---------------------------------------------------------------------- #
# Phase B · A 股交易制度（T+1 / 涨跌停 / 停牌 / 100 股粒度）
# ---------------------------------------------------------------------- #
class TestAShareRules:
    def test_t1_blocks_same_day_sell(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 200)
        # 当日卖出应被 T+1 拦截（available_qty = 0）
        with pytest.raises(InsufficientPosition, match="T\\+1"):
            broker.submit_order("000001", "平安", "SELL", 12.0, 100)

    def test_t1_release_unlocks_next_day(self, broker: PaperBroker) -> None:
        broker.submit_order("000001", "平安", "BUY", 10.0, 200)
        # 模拟次日开盘前 release
        broker.release_t1_locks(today="9999-01-01")
        # 现在可以卖出
        trade = broker.submit_order("000001", "平安", "SELL", 12.0, 100)
        assert trade.side == "SELL"

    def test_price_limit_up_blocks_buy(self, broker: PaperBroker) -> None:
        # 主板 ±10%；prev_close=10.0 → 涨停 11.00
        with pytest.raises(InvalidOrder, match="涨停"):
            broker.submit_order(
                "000001", "平安", "BUY", 11.50, 100, prev_close=10.0
            )

    def test_price_limit_down_blocks_sell(self, broker: PaperBroker) -> None:
        # 先建仓 + 释放 T+1
        broker.submit_order("000001", "平安", "BUY", 10.0, 100)
        broker.release_t1_locks(today="9999-01-01")
        # 跌停 9.00；卖 8.50 → 拒
        with pytest.raises(InvalidOrder, match="跌停"):
            broker.submit_order(
                "000001", "平安", "SELL", 8.50, 100, prev_close=10.0
            )

    def test_chinext_uses_20pct_limit(self, broker: PaperBroker) -> None:
        # 创业板 (300xxx) ±20%
        # prev_close 10 → 涨停 12.00；11.50 在区间内 OK
        trade = broker.submit_order(
            "300750", "宁德时代", "BUY", 11.50, 100, prev_close=10.0
        )
        assert trade.side == "BUY"
        # 12.50 超过涨停
        with pytest.raises(InvalidOrder, match="涨停"):
            broker.submit_order(
                "300750", "宁德时代", "BUY", 12.50, 100, prev_close=10.0
            )

    def test_halt_blocks_order(self, broker: PaperBroker) -> None:
        with pytest.raises(InvalidOrder, match="停牌"):
            broker.submit_order(
                "000001", "平安", "BUY", 10.0, 100, is_halted=True
            )

    def test_lot_size_must_be_multiple_of_100(self, broker: PaperBroker) -> None:
        with pytest.raises(InvalidOrder, match="100"):
            broker.submit_order("000001", "平安", "BUY", 10.0, 50)
        with pytest.raises(InvalidOrder, match="100"):
            broker.submit_order("000001", "平安", "BUY", 10.0, 150)

    def test_disable_rules_for_test_paths(self, broker: PaperBroker) -> None:
        # enforce_ashare_rules=False 时所有规则关闭
        broker.submit_order(
            "000001", "平安", "BUY", 10.0, 50, enforce_ashare_rules=False
        )
        broker.submit_order(
            "000001", "平安", "SELL", 12.0, 30,
            enforce_ashare_rules=False,
        )
        # 持仓 = 50 - 30 = 20
        positions = broker.get_positions({})
        assert positions["000001"].qty == 20
