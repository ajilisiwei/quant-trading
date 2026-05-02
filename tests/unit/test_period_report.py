"""scripts.period_report 单元测试.

覆盖：
- ``_period_range`` 周/月/年区间正确
- ``_auto_label`` 推断当期 label
- ``_compute_account_summary`` 用快照计算收益 / 回撤 / 夏普
- ``_compute_realized_pnl_and_winrate`` FIFO 配对
- ``_top_trades`` 排序
- ``main`` 端到端：HS300 基准识别、md/json 写盘、push=False 不调飞书
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from broker.accounts import AccountManager, AccountSpec
from broker.protocol import AccountSnapshot, Trade
from scripts import period_report
from scripts.period_report import (
    AccountPeriodSummary,
    BENCHMARK_STRATEGY_ID,
    PeriodResult,
    _auto_label,
    _compute_account_summary,
    _compute_realized_pnl_and_winrate,
    _filter_snapshots_in_range,
    _filter_trades_in_range,
    _period_range,
    _top_trades,
    _trade_realized_rows,
    main,
    push_to_feishu,
    render_markdown,
)

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# 区间推算
# ---------------------------------------------------------------------- #
class TestPeriodRange:
    def test_week_2026_w18(self) -> None:
        # ISO week 18 of 2026 = 2026-04-27 (Mon) ~ 2026-05-03 (Sun)
        start, end = _period_range("week", "2026-W18")
        assert start == date(2026, 4, 27)
        assert end == date(2026, 5, 3)

    def test_week_w01_crosses_year(self) -> None:
        # ISO week 1 of 2025 may start in 2024 — check exact boundary
        start, end = _period_range("week", "2025-W01")
        assert (end - start).days == 6
        # ISO Mon-Sun
        assert start.weekday() == 0
        assert end.weekday() == 6

    def test_month_2026_04(self) -> None:
        start, end = _period_range("month", "2026-04")
        assert start == date(2026, 4, 1)
        assert end == date(2026, 4, 30)

    def test_month_february_leap(self) -> None:
        start, end = _period_range("month", "2024-02")
        assert start == date(2024, 2, 1)
        assert end == date(2024, 2, 29)

    def test_month_february_normal(self) -> None:
        start, end = _period_range("month", "2026-02")
        assert end == date(2026, 2, 28)

    def test_year_2026(self) -> None:
        start, end = _period_range("year", "2026")
        assert start == date(2026, 1, 1)
        assert end == date(2026, 12, 31)

    def test_invalid_period(self) -> None:
        with pytest.raises(ValueError):
            _period_range("decade", "2026")  # type: ignore[arg-type]

    def test_invalid_week_label(self) -> None:
        with pytest.raises(ValueError):
            _period_range("week", "2026/18")

    def test_invalid_month_value(self) -> None:
        with pytest.raises(ValueError):
            _period_range("month", "2026-13")


class TestAutoLabel:
    def test_week(self) -> None:
        assert _auto_label("week", date(2026, 5, 2)) == "2026-W18"

    def test_month(self) -> None:
        assert _auto_label("month", date(2026, 4, 15)) == "2026-04"

    def test_year(self) -> None:
        assert _auto_label("year", date(2026, 12, 1)) == "2026"


# ---------------------------------------------------------------------- #
# 过滤工具
# ---------------------------------------------------------------------- #
class TestFilters:
    def test_filter_snapshots_in_range_inclusive(self) -> None:
        snaps = [
            AccountSnapshot(date="2026-04-26", portfolio_value=1.0, cash=0, positions_value=0),
            AccountSnapshot(date="2026-04-27", portfolio_value=2.0, cash=0, positions_value=0),
            AccountSnapshot(date="2026-05-03", portfolio_value=3.0, cash=0, positions_value=0),
            AccountSnapshot(date="2026-05-04", portfolio_value=4.0, cash=0, positions_value=0),
        ]
        out = _filter_snapshots_in_range(snaps, date(2026, 4, 27), date(2026, 5, 3))
        assert [s.portfolio_value for s in out] == [2.0, 3.0]

    def test_filter_trades_in_range(self) -> None:
        trades = [
            _make_trade(1, "BUY", "600519", price=100, qty=100, when=datetime(2026, 4, 26, 10, 0)),
            _make_trade(2, "SELL", "600519", price=120, qty=100, when=datetime(2026, 4, 28, 10, 0)),
            _make_trade(3, "BUY", "000001", price=10, qty=100, when=datetime(2026, 5, 4, 10, 0)),
        ]
        out = _filter_trades_in_range(trades, date(2026, 4, 27), date(2026, 5, 3))
        assert [t.id for t in out] == [2]


def _make_trade(
    id_: int,
    side: str,
    code: str,
    price: float,
    qty: float,
    when: datetime,
    commission: float = 0.0,
    name: str = "",
) -> Trade:
    cash_delta = -(price * qty + commission) if side == "BUY" else (price * qty - commission)
    return Trade(
        id=id_,
        code=code,
        name=name or code,
        side=side,
        price=price,
        qty=qty,
        commission=commission,
        cash_delta=cash_delta,
        note="",
        submitted_at=when,
    )


# ---------------------------------------------------------------------- #
# Realized PnL FIFO
# ---------------------------------------------------------------------- #
class TestRealizedPnL:
    def test_no_trades(self) -> None:
        pnl, n, win = _compute_realized_pnl_and_winrate([])
        assert pnl == 0.0 and n == 0 and win == 0.0

    def test_single_buy_no_sell(self) -> None:
        trades = [
            _make_trade(1, "BUY", "600519", 100, 100, datetime(2026, 4, 27)),
        ]
        pnl, n, _ = _compute_realized_pnl_and_winrate(trades)
        assert n == 0  # 未平仓不计入

    def test_one_round_trip_profit(self) -> None:
        trades = [
            _make_trade(1, "BUY", "600519", 100, 100, datetime(2026, 4, 27)),
            _make_trade(2, "SELL", "600519", 120, 100, datetime(2026, 4, 28)),
        ]
        pnl, n, win = _compute_realized_pnl_and_winrate(trades)
        assert n == 1
        assert pnl == pytest.approx(2000.0, rel=1e-6)  # (120-100)*100
        assert win == 100.0

    def test_one_round_trip_loss(self) -> None:
        trades = [
            _make_trade(1, "BUY", "600519", 100, 100, datetime(2026, 4, 27)),
            _make_trade(2, "SELL", "600519", 80, 100, datetime(2026, 4, 28)),
        ]
        pnl, n, win = _compute_realized_pnl_and_winrate(trades)
        assert n == 1
        assert pnl == pytest.approx(-2000.0, rel=1e-6)
        assert win == 0.0

    def test_fifo_partial(self) -> None:
        # 两次买入：100@10, 100@20；一次卖出 150@30
        # FIFO 配对：100*(30-10)=2000 + 50*(30-20)=500 = 2500
        trades = [
            _make_trade(1, "BUY", "X", 10, 100, datetime(2026, 4, 27)),
            _make_trade(2, "BUY", "X", 20, 100, datetime(2026, 4, 27, 1)),
            _make_trade(3, "SELL", "X", 30, 150, datetime(2026, 4, 28)),
        ]
        pnl, n, _ = _compute_realized_pnl_and_winrate(trades)
        assert n == 1
        assert pnl == pytest.approx(2500.0, rel=1e-6)


# ---------------------------------------------------------------------- #
# Top trades 排序
# ---------------------------------------------------------------------- #
class TestTopTrades:
    def test_winners_losers_sorted(self) -> None:
        trades = [
            _make_trade(1, "BUY", "A", 10, 100, datetime(2026, 4, 27)),
            _make_trade(2, "SELL", "A", 20, 100, datetime(2026, 4, 28)),  # +1000
            _make_trade(3, "BUY", "B", 10, 100, datetime(2026, 4, 27)),
            _make_trade(4, "SELL", "B", 5, 100, datetime(2026, 4, 28)),   # -500
            _make_trade(5, "BUY", "C", 10, 100, datetime(2026, 4, 27)),
            _make_trade(6, "SELL", "C", 25, 100, datetime(2026, 4, 28)),  # +1500
        ]
        rows = _trade_realized_rows(1, "保守", trades)
        winners, losers = _top_trades(rows, n=5)
        assert [r["code"] for r in winners] == ["C", "A"]
        assert [r["code"] for r in losers] == ["B"]

    def test_top_trades_caps_at_n(self) -> None:
        rows = [
            {"realized_pnl": float(p), "code": f"X{p}"} for p in range(1, 21)
        ]
        winners, losers = _top_trades(rows, n=5)
        assert len(winners) == 5
        assert len(losers) == 0  # 全为正
        assert winners[0]["realized_pnl"] == 20.0


# ---------------------------------------------------------------------- #
# AccountSpec / Snapshot 注入构造
# ---------------------------------------------------------------------- #
def _spec(
    aid: int,
    name: str,
    strategy_id: str = "",
    initial_cash: float = 500_000.0,
) -> AccountSpec:
    return AccountSpec(
        id=aid,
        name=name,
        initial_cash=initial_cash,
        commission=0.00025,
        strategy_id=strategy_id,
        description="",
        archived=False,
        created_at="2026-01-01T00:00:00",
        updated_at="2026-01-01T00:00:00",
    )


class _StubBroker:
    """实现 PaperBroker 接口的最小子集，供 _compute_account_summary 测试用."""

    def __init__(
        self,
        snapshots: list[AccountSnapshot],
        trades: list[Trade],
    ) -> None:
        self._snapshots = snapshots
        self._trades = trades

    def list_snapshots(self, limit: int = 30) -> list[AccountSnapshot]:
        return list(self._snapshots[:limit])

    def list_trades(self, limit: int = 50, offset: int = 0) -> list[Trade]:
        return list(self._trades[:limit])


class TestComputeAccountSummary:
    def test_no_snapshots_uses_initial_cash(self) -> None:
        spec = _spec(1, "保守", initial_cash=500_000.0)
        broker = _StubBroker(snapshots=[], trades=[])
        summary = _compute_account_summary(
            spec, broker, date(2026, 4, 27), date(2026, 5, 3)
        )
        assert summary.start_value == 500_000.0
        assert summary.end_value == 500_000.0
        assert summary.total_return_pct == 0.0
        assert summary.total_trades == 0

    def test_uses_first_and_last_in_range(self) -> None:
        spec = _spec(1, "保守")
        snaps = [
            AccountSnapshot(date="2026-04-26", portfolio_value=900_000, cash=0, positions_value=0),
            AccountSnapshot(date="2026-04-27", portfolio_value=500_000, cash=0, positions_value=0),
            AccountSnapshot(date="2026-04-30", portfolio_value=505_000, cash=0, positions_value=0),
            AccountSnapshot(date="2026-05-03", portfolio_value=510_200, cash=0, positions_value=0),
            AccountSnapshot(date="2026-05-04", portfolio_value=999_999, cash=0, positions_value=0),
        ]
        broker = _StubBroker(snapshots=snaps, trades=[])
        s = _compute_account_summary(
            spec, broker, date(2026, 4, 27), date(2026, 5, 3)
        )
        assert s.start_value == 500_000.0
        assert s.end_value == 510_200.0
        assert s.total_return_pct == pytest.approx(2.04, abs=0.01)

    def test_includes_realized_pnl(self) -> None:
        spec = _spec(1, "保守")
        snaps = [
            AccountSnapshot(date="2026-04-27", portfolio_value=500_000, cash=0, positions_value=0),
            AccountSnapshot(date="2026-05-03", portfolio_value=502_000, cash=0, positions_value=0),
        ]
        trades = [
            _make_trade(1, "BUY", "X", 10, 100, datetime(2026, 4, 28)),
            _make_trade(2, "SELL", "X", 30, 100, datetime(2026, 4, 30)),
        ]
        broker = _StubBroker(snapshots=snaps, trades=trades)
        s = _compute_account_summary(
            spec, broker, date(2026, 4, 27), date(2026, 5, 3)
        )
        assert s.total_trades == 1
        assert s.realized_pnl == pytest.approx(2000.0, rel=1e-6)
        assert s.win_rate == 100.0


# ---------------------------------------------------------------------- #
# main 端到端
# ---------------------------------------------------------------------- #
def _make_summary(
    aid: int = 1, name: str = "保守", strategy: str = "sma_cross",
    total_return: float = 1.5,
) -> AccountPeriodSummary:
    return AccountPeriodSummary(
        account_id=aid,
        name=name,
        strategy_id=strategy,
        start_value=500_000.0,
        end_value=500_000.0 * (1 + total_return / 100),
        total_return_pct=total_return,
        max_drawdown_pct=1.0,
        sharpe_ratio=1.2,
        total_trades=3,
        win_rate=66.0,
        realized_pnl=1234.0,
    )


@pytest.fixture
def isolated_manager(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AccountManager:
    """临时 AccountManager + 把 REPORTS_DIR 重定向到 tmp_path."""
    monkeypatch.setattr(
        period_report, "REPORTS_DIR", tmp_path / "reports"
    )
    return AccountManager(
        registry_path=tmp_path / "accounts.db",
        accounts_dir=tmp_path / "accounts",
    )


class TestMainEndToEnd:
    def test_writes_md_and_json(
        self,
        isolated_manager: AccountManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # 创建两个账户：一个常规 + 一个 HS300 基准
        spec_a = isolated_manager.create(
            name="保守", initial_cash=500_000.0, strategy_id="sma_cross"
        )
        spec_b = isolated_manager.create(
            name="HS300 基准",
            initial_cash=500_000.0,
            strategy_id=BENCHMARK_STRATEGY_ID,
        )

        # 给 broker 注入快照（覆盖 ISO week 18 区间）
        ba = isolated_manager.get_broker(spec_a.id)
        bb = isolated_manager.get_broker(spec_b.id)
        for d, val in [("2026-04-27", 500_000.0), ("2026-05-03", 510_200.0)]:
            with ba._connect() as conn:
                conn.execute(
                    "INSERT INTO daily_snapshots (date, portfolio_value, cash, "
                    "positions_value, created_at, currency) VALUES (?, ?, ?, ?, ?, ?)",
                    (d, val, val, 0.0, "2026-05-04T00:00:00", "RMB"),
                )
        for d, val in [("2026-04-27", 500_000.0), ("2026-05-03", 503_500.0)]:
            with bb._connect() as conn:
                conn.execute(
                    "INSERT INTO daily_snapshots (date, portfolio_value, cash, "
                    "positions_value, created_at, currency) VALUES (?, ?, ?, ?, ?, ?)",
                    (d, val, val, 0.0, "2026-05-04T00:00:00", "RMB"),
                )

        # push=False，避免触碰真实飞书
        with patch.object(period_report, "push_to_feishu") as mocked:
            result = main(
                period="week",
                period_label="2026-W18",
                push=False,
                manager=isolated_manager,
            )

        mocked.assert_not_called()
        # 写盘
        assert result.md_path.exists()
        assert result.json_path.exists()
        # 基准被识别
        assert result.benchmark_summary is not None
        assert result.benchmark_summary.account_id == spec_b.id
        # 普通账户在 accounts_summary
        assert spec_a.id in result.accounts_summary
        # 收益正确
        s = result.accounts_summary[spec_a.id]
        assert s.total_return_pct == pytest.approx(2.04, abs=0.01)
        # md 内容包含基准对比
        md = result.md_path.read_text(encoding="utf-8")
        assert "HS300" in md
        assert "vs HS300" in md
        assert "周报" in md

    def test_push_false_skips_feishu(
        self,
        isolated_manager: AccountManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        isolated_manager.create(name="保守", initial_cash=500_000.0)
        with patch.object(period_report, "push_to_feishu") as mocked:
            result = main(
                period="month",
                period_label="2026-04",
                push=False,
                manager=isolated_manager,
            )
        mocked.assert_not_called()
        assert result.push_success is False

    def test_push_true_no_webhook_skips(
        self,
        isolated_manager: AccountManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        isolated_manager.create(name="保守", initial_cash=500_000.0)
        # 强制 webhook 为空
        monkeypatch.setattr(period_report, "get_webhook_url", lambda: "")
        with patch.object(period_report, "push_to_feishu") as mocked:
            result = main(
                period="year",
                period_label="2026",
                push=True,
                manager=isolated_manager,
            )
        mocked.assert_not_called()
        assert result.push_success is False

    def test_push_true_calls_feishu(
        self,
        isolated_manager: AccountManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        isolated_manager.create(name="保守", initial_cash=500_000.0)
        monkeypatch.setattr(
            period_report, "get_webhook_url", lambda: "https://x"
        )
        with patch.object(
            period_report, "push_to_feishu", return_value=True
        ) as mocked:
            result = main(
                period="week",
                period_label="2026-W18",
                push=True,
                manager=isolated_manager,
            )
        mocked.assert_called_once()
        assert result.push_success is True

    def test_invalid_period_raises(
        self, isolated_manager: AccountManager
    ) -> None:
        with pytest.raises(ValueError):
            main(period="decade", manager=isolated_manager)  # type: ignore[arg-type]

    def test_auto_label_used_when_none(
        self,
        isolated_manager: AccountManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        isolated_manager.create(name="保守", initial_cash=500_000.0)
        # 固定 today() 到 2026-05-02 (W18)
        monkeypatch.setattr(period_report, "today", lambda: date(2026, 5, 2))
        result = main(
            period="week",
            period_label=None,
            push=False,
            manager=isolated_manager,
        )
        assert result.period_label == "2026-W18"


# ---------------------------------------------------------------------- #
# Markdown 渲染
# ---------------------------------------------------------------------- #
class TestRenderMarkdown:
    def test_includes_required_sections(self, tmp_path: Path) -> None:
        result = PeriodResult(
            period="week",
            period_label="2026-W18",
            start_date=date(2026, 4, 27),
            end_date=date(2026, 5, 3),
            accounts_summary={1: _make_summary(1, "保守", total_return=2.04)},
            benchmark_summary=_make_summary(
                99, "HS300 基准", strategy=BENCHMARK_STRATEGY_ID, total_return=0.7
            ),
            risk_events={"blacklist": 3},
            top_winning_trades=[
                {
                    "date": "2026-04-30",
                    "account_id": 1,
                    "account_name": "保守",
                    "code": "600519",
                    "name": "贵州茅台",
                    "side": "SELL",
                    "qty": 100,
                    "sell_price": 120.0,
                    "realized_pnl": 2000.0,
                }
            ],
            top_losing_trades=[],
            md_path=tmp_path / "x.md",
            json_path=tmp_path / "x.json",
            push_success=False,
        )
        md = render_markdown(result)
        assert "周报" in md
        assert "2026-W18" in md
        assert "净值表现" in md
        assert "风险事件" in md
        assert "blacklist" in md
        assert "贵州茅台" in md
        assert "vs HS300" in md
        # 最赚 / 最亏标题
        assert "最赚" in md
        assert "最亏" in md


# ---------------------------------------------------------------------- #
# push_to_feishu
# ---------------------------------------------------------------------- #
class TestPushToFeishu:
    def test_calls_post_card(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        result = PeriodResult(
            period="week",
            period_label="2026-W18",
            start_date=date(2026, 4, 27),
            end_date=date(2026, 5, 3),
            accounts_summary={1: _make_summary(1, "保守", total_return=2.0)},
            benchmark_summary=None,
            risk_events={},
            top_winning_trades=[],
            top_losing_trades=[],
            md_path=tmp_path / "x.md",
            json_path=tmp_path / "x.json",
            push_success=False,
        )
        called: dict = {}

        def _fake_post(payload: dict) -> bool:
            called["payload"] = payload
            return True

        monkeypatch.setattr(period_report, "_post_card", _fake_post)
        ok = push_to_feishu(result, "# Hello")
        assert ok is True
        # 卡片含 title
        title = called["payload"]["card"]["header"]["title"]["content"]
        assert "周报" in title and "2026-W18" in title
