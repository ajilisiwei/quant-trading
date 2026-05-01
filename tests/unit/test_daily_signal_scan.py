"""scripts.daily_signal_scan 单元测试."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import backtrader as bt
import numpy as np
import pandas as pd
import pytest

from backtest.feed import AStockData
from scripts import daily_signal_scan as dss
from strategies.sma_cross import SmaCross


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# 数据合成 helper
# ---------------------------------------------------------------------- #
def _df_from_closes(closes: list[float], start: str = "2026-04-01") -> pd.DataFrame:
    n = len(closes)
    dates = pd.date_range(start, periods=n, freq="B")
    arr = np.array(closes, dtype=float)
    df = pd.DataFrame(
        {
            "open": arr,
            "high": arr * 1.005,
            "low": arr * 0.995,
            "close": arr,
            "volume": np.full(n, 1_000_000.0),
        },
        index=dates,
    )
    df.index.name = "date"
    return df


def _last_bar_buy_closes() -> list[float]:
    """构造一个序列：最后一根 bar 才触发金叉买入信号.

    设计：
        前 50 根 bar 慢慢下跌让 fast 跑到 slow 下方；
        中间 19 根持平让 fast 渐近 slow；
        最后 1 根突涨让 fast 上穿 slow，触发 buy() 提交。
    """
    return (
        [12.0 - 0.05 * i for i in range(50)]
        + [9.55] * 19
        + [11.5]
    )


def _flat_closes(n: int = 60) -> list[float]:
    return [10.0] * n


# ---------------------------------------------------------------------- #
# _LastBarSignalCollector
# ---------------------------------------------------------------------- #
def _run_collector(closes: list[float]) -> dict:
    df = _df_from_closes(closes)
    cerebro = bt.Cerebro()
    cerebro.broker.setcash(100_000.0)
    cerebro.adddata(AStockData(dataname=df, name="X"))
    cerebro.addstrategy(SmaCross, fast=5, slow=20, log_enabled=False)
    cerebro.addanalyzer(dss._LastBarSignalCollector, _name="collector")
    results = cerebro.run()
    return results[0].analyzers.collector.get_analysis()


class TestSignalCollector:
    def test_no_signals_on_flat(self) -> None:
        result = _run_collector(_flat_closes(60))
        assert result["signals"] == []
        assert result["last_date"] is not None
        assert result["last_close"] == pytest.approx(10.0)

    def test_captures_buy_signal(self) -> None:
        result = _run_collector(_last_bar_buy_closes())
        sides = [s["side"] for s in result["signals"]]
        assert "BUY" in sides
        assert result["last_close"] is not None


# ---------------------------------------------------------------------- #
# _build_reason
# ---------------------------------------------------------------------- #
class TestBuildReason:
    def test_sma_buy(self) -> None:
        spec = dss.StrategySpec(cls=SmaCross, name="SmaCross")
        assert "金叉" in dss._build_reason(spec, "BUY")

    def test_sma_sell(self) -> None:
        spec = dss.StrategySpec(cls=SmaCross, name="SmaCross")
        assert "死叉" in dss._build_reason(spec, "SELL")

    def test_mean_reversion(self) -> None:
        from strategies.mean_reversion import MeanReversion

        spec = dss.StrategySpec(cls=MeanReversion, name="MR")
        assert "下轨" in dss._build_reason(spec, "BUY")
        assert "中" in dss._build_reason(spec, "SELL") or "上" in dss._build_reason(
            spec, "SELL"
        )

    def test_unknown_strategy(self) -> None:
        # 用一个未在 _build_reason 中处理的策略
        from strategies.mean_reversion import MeanReversion  # noqa: F401

        class CustomStrategy(bt.Strategy):
            pass

        spec = dss.StrategySpec(cls=CustomStrategy, name="Custom")
        assert "Custom" in dss._build_reason(spec, "BUY")


# ---------------------------------------------------------------------- #
# _load_watchlist
# ---------------------------------------------------------------------- #
class TestLoadWatchlist:
    def test_reads_codes(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text(
            'portfolio:\n  watchlist:\n    - {code: "600519", name: "贵州茅台"}\n',
            encoding="utf-8",
        )
        result = dss._load_watchlist(cfg)
        assert result == [{"code": "600519", "name": "贵州茅台"}]

    def test_missing_file(self, tmp_path: Path) -> None:
        assert dss._load_watchlist(tmp_path / "missing.yaml") == []


# ---------------------------------------------------------------------- #
# _scan_one
# ---------------------------------------------------------------------- #
class TestScanOne:
    def test_returns_signal_when_triggered(self) -> None:
        df = _df_from_closes(_last_bar_buy_closes())

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        with patch.object(dss, "load_backtrader_data", side_effect=fake_loader):
            spec = dss.StrategySpec(cls=SmaCross, name="SmaCross 双均线")
            sig = dss._scan_one("600519", "贵州茅台", spec, "20260101", "20260601")
        assert sig is not None
        assert sig["type"] == "BUY"
        assert sig["code"] == "600519"
        assert sig["name"] == "贵州茅台"
        assert sig["strategy"] == "SmaCross 双均线"
        assert "金叉" in sig["reason"]

    def test_returns_none_on_flat(self) -> None:
        df = _df_from_closes(_flat_closes(60))

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        with patch.object(dss, "load_backtrader_data", side_effect=fake_loader):
            spec = dss.StrategySpec(cls=SmaCross, name="SmaCross")
            sig = dss._scan_one("600519", "贵州茅台", spec, "20260101", "20260601")
        assert sig is None

    def test_returns_none_on_data_load_failure(self) -> None:
        with patch.object(
            dss, "load_backtrader_data", side_effect=RuntimeError("no data")
        ):
            spec = dss.StrategySpec(cls=SmaCross, name="SmaCross")
            sig = dss._scan_one("999999", "X", spec, "20260101", "20260601")
        assert sig is None

    def test_buy_signal_attaches_atr_stops(self) -> None:
        df = _df_from_closes(_last_bar_buy_closes())

        def fake_loader(stock_code, start_date, end_date, name=None, **_):
            return AStockData(dataname=df, name=stock_code)

        with patch.object(dss, "load_backtrader_data", side_effect=fake_loader):
            spec = dss.StrategySpec(cls=SmaCross, name="SmaCross 双均线")
            sig = dss._scan_one("600519", "贵州茅台", spec, "20260101", "20260601")
        assert sig is not None
        assert sig["type"] == "BUY"
        # BUY 信号应自动附带 ATR + 止损/止盈
        assert sig.get("atr") is not None
        assert sig.get("stop_loss") is not None
        assert sig.get("take_profit") is not None
        # 止损 < 入场价 < 止盈
        assert sig["stop_loss"] < sig["price"] < sig["take_profit"]


# ---------------------------------------------------------------------- #
# _scan_all
# ---------------------------------------------------------------------- #
class TestScanAll:
    def test_aggregates_hits_and_prices(self) -> None:
        watchlist = [
            {"code": "600519", "name": "贵州茅台"},
            {"code": "000001", "name": "平安银行"},
        ]

        def fake_scan_one(code, name, spec, start, end):
            if code == "600519":
                return {
                    "type": "BUY",
                    "code": code,
                    "name": name,
                    "price": 1700.0,
                    "date": "2026-04-30",
                    "strategy": spec.name,
                    "reason": "x",
                }
            return None

        with patch.object(dss, "_scan_one", side_effect=fake_scan_one):
            hits, prices = dss._scan_all(watchlist)

        # 2 只股票 × N 策略，仅 600519 在每个策略上各命中一次 → hits 数 = 策略数
        assert len(hits) == len(dss.REGISTERED_STRATEGIES)
        assert {h["code"] for h in hits} == {"600519"}
        # 命中的股票收盘价被收集到 prices
        assert prices == {"600519": 1700.0}


# ---------------------------------------------------------------------- #
# _push_signals
# ---------------------------------------------------------------------- #
class TestPushSignals:
    def test_no_signals_no_push(self) -> None:
        with (
            patch.object(dss, "send_feishu_signal") as mocked_signal,
            patch.object(dss, "send_daily_summary") as mocked_summary,
        ):
            dss._push_signals([])
        mocked_signal.assert_not_called()
        mocked_summary.assert_not_called()

    def test_no_signals_with_account_stats_pushes_summary(self) -> None:
        # 即使没有信号，传入账户摘要时也应该推送一份每日简报
        stats = {
            "net_value": 100_000.0,
            "daily_pnl": 100.0,
            "daily_pnl_pct": 0.1,
            "positions": 0,
            "positions_detail": [],
        }
        with (
            patch.object(dss, "send_feishu_signal") as mocked_signal,
            patch.object(dss, "send_daily_summary", return_value=True) as mocked_summary,
        ):
            dss._push_signals([], blocked=[], account_stats=stats)
        mocked_signal.assert_not_called()
        mocked_summary.assert_called_once()
        kwargs = mocked_summary.call_args.kwargs
        assert kwargs["stats"] == stats

    def test_pushes_each_signal_and_summary(self) -> None:
        signals = [
            {
                "type": "BUY",
                "code": "600519",
                "name": "贵州茅台",
                "price": 1700.0,
                "date": "2026-04-30",
                "strategy": "SmaCross",
                "reason": "金叉",
            },
            {
                "type": "SELL",
                "code": "000001",
                "name": "平安银行",
                "price": 11.5,
                "date": "2026-04-30",
                "strategy": "MeanReversion",
                "reason": "回到中轨",
            },
        ]
        with (
            patch.object(
                dss, "send_feishu_signal", return_value=True
            ) as mocked_signal,
            patch.object(
                dss, "send_daily_summary", return_value=True
            ) as mocked_summary,
        ):
            dss._push_signals(signals)

        assert mocked_signal.call_count == 2
        mocked_summary.assert_called_once()
        kwargs = mocked_summary.call_args.kwargs
        assert kwargs["date"] == "2026-04-30"
        assert kwargs["signals_today"] == signals


# ---------------------------------------------------------------------- #
# main
# ---------------------------------------------------------------------- #
class TestMain:
    def test_skips_when_no_webhook(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(dss, "get_webhook_url", lambda: "")
        monkeypatch.setattr(
            dss, "DEFAULT_CONFIG_PATH", tmp_path / "missing.yaml"
        )
        with (
            patch.object(dss, "_scan_all") as mocked_scan,
            patch.object(dss, "_push_signals") as mocked_push,
        ):
            dss.main()
        mocked_scan.assert_not_called()
        mocked_push.assert_not_called()

    def test_skips_when_watchlist_empty(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text("portfolio:\n  watchlist: []\n", encoding="utf-8")
        monkeypatch.setattr(dss, "DEFAULT_CONFIG_PATH", cfg)
        monkeypatch.setattr(dss, "get_webhook_url", lambda: "https://x")
        with (
            patch.object(dss, "_scan_all") as mocked_scan,
            patch.object(dss, "_push_signals") as mocked_push,
        ):
            dss.main()
        mocked_scan.assert_not_called()
        mocked_push.assert_not_called()

    def _setup_broker(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ):
        """创建一个隔离的临时 PaperBroker 并 monkeypatch open_paper_broker."""
        from broker import PaperBroker

        broker = PaperBroker(
            db_path=tmp_path / "broker.db", initial_cash=1_000_000.0
        )
        monkeypatch.setattr(dss, "open_paper_broker", lambda: broker)
        return broker

    def test_runs_full_pipeline(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            'portfolio:\n  watchlist:\n    - {code: "600519", name: "贵州茅台"}\n',
            encoding="utf-8",
        )
        monkeypatch.setattr(dss, "DEFAULT_CONFIG_PATH", cfg)
        monkeypatch.setattr(dss, "get_webhook_url", lambda: "https://x")
        broker = self._setup_broker(monkeypatch, tmp_path)

        fake_signals = [
            {
                "type": "BUY",
                "code": "600519",
                "name": "贵州茅台",
                "price": 1700.0,
                "strategy": "SmaCross",
                "reason": "金叉",
            }
        ]
        with (
            patch.object(
                dss, "_scan_all", return_value=(fake_signals, {"600519": 1700.0})
            ) as mocked_scan,
            patch.object(
                dss, "_collect_missing_prices", side_effect=lambda wl, p, **_: p
            ),
            patch.object(dss, "_push_signals") as mocked_push,
        ):
            dss.main()

        mocked_scan.assert_called_once()
        # 风控放行后写入了 broker
        positions = broker.get_positions({"600519": 1700.0})
        assert "600519" in positions
        assert positions["600519"].qty == dss.DEFAULT_ORDER_QTY
        # _push_signals 收到 executed + blocked 空 + account_stats
        mocked_push.assert_called_once()
        args, kwargs = mocked_push.call_args
        assert args[0] == fake_signals
        assert kwargs["blocked"] == []
        assert kwargs["account_stats"]["positions"] == 1

    def test_blocked_signals_are_passed_to_push(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            'portfolio:\n'
            '  watchlist:\n'
            '    - {code: "600519", name: "贵州茅台"}\n'
            'risk:\n'
            '  blacklist:\n'
            '    - {code: "600519", reason: "测试拦截"}\n',
            encoding="utf-8",
        )
        monkeypatch.setattr(dss, "DEFAULT_CONFIG_PATH", cfg)
        from risk import config_loader as risk_cfg
        monkeypatch.setattr(risk_cfg, "DEFAULT_CONFIG_PATH", cfg)
        monkeypatch.setattr(dss, "get_webhook_url", lambda: "https://x")
        broker = self._setup_broker(monkeypatch, tmp_path)

        fake_signals = [
            {
                "type": "BUY",
                "code": "600519",
                "name": "贵州茅台",
                "price": 1700.0,
                "strategy": "SmaCross",
                "reason": "金叉",
            }
        ]
        with (
            patch.object(
                dss, "_scan_all", return_value=(fake_signals, {"600519": 1700.0})
            ),
            patch.object(
                dss, "_collect_missing_prices", side_effect=lambda wl, p, **_: p
            ),
            patch.object(dss, "_push_signals") as mocked_push,
        ):
            dss.main()

        # 黑名单拦截，broker 不应有任何持仓
        assert broker.get_positions({}) == {}
        # _push_signals(executed=[], blocked=[1])
        args, kwargs = mocked_push.call_args
        assert args[0] == []
        assert len(kwargs["blocked"]) == 1
        assert kwargs["blocked"][0]["risk_rule"] == "blacklist"

    def test_insufficient_cash_signal_is_dropped(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # broker 现金少得连一笔 BUY 都买不起 → submit_order 抛错 → 被剔除
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            'portfolio:\n  watchlist:\n    - {code: "600519", name: "贵州茅台"}\n',
            encoding="utf-8",
        )
        monkeypatch.setattr(dss, "DEFAULT_CONFIG_PATH", cfg)
        monkeypatch.setattr(dss, "get_webhook_url", lambda: "https://x")
        from broker import PaperBroker
        broker = PaperBroker(
            db_path=tmp_path / "broker.db", initial_cash=100.0  # 极少
        )
        monkeypatch.setattr(dss, "open_paper_broker", lambda: broker)

        fake_signals = [
            {
                "type": "BUY",
                "code": "600519",
                "name": "贵州茅台",
                "price": 1700.0,
                "strategy": "SmaCross",
                "reason": "金叉",
            }
        ]
        with (
            patch.object(
                dss, "_scan_all", return_value=(fake_signals, {"600519": 1700.0})
            ),
            patch.object(
                dss, "_collect_missing_prices", side_effect=lambda wl, p, **_: p
            ),
            patch.object(dss, "_push_signals") as mocked_push,
        ):
            dss.main()

        assert broker.get_positions({}) == {}
        args, _ = mocked_push.call_args
        assert args[0] == []  # executed 列表为空
