"""scripts.eod_pipeline 单测.

策略：
- 全部外部依赖（akshare / load_backtrader_data / score_dataframe / 飞书 / 停牌）
  通过 monkeypatch 替换为内存桩；
- :class:`AccountManager`、:class:`PendingOrderStore` 都用 ``tmp_path`` 隔离；
- 时钟 ``utils.clock`` 使用 :class:`VirtualClock` 锁定 ``2026-05-04``（周一）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from broker import accounts as accounts_mod
from data import pending_orders as pending_mod
from research.factors import (
    BiasState,
    IndicatorBundle,
    MaAlignment,
    MacdState,
    RsiState,
    SupportResistance,
    VolumeState,
)
from research.scorer import ResearchScore
from scripts import eod_pipeline
from utils.clock import VirtualClock, reset_clock, set_clock


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# 工具：构造 ResearchScore 桩
# ---------------------------------------------------------------------- #
def _bundle(bias_pct: float = 0.0, golden: bool = False, death: bool = False, above_zero: bool = True) -> IndicatorBundle:
    cross = "GOLDEN_CROSS" if golden else ("DEATH_CROSS" if death else "NONE")
    return IndicatorBundle(
        last_date="2026-05-04",
        last_close=10.0,
        ma=MaAlignment(
            ma5=10.0, ma10=9.9, ma20=9.8, ma60=9.5,
            label="BULL", strength=80.0,
        ),
        bias=BiasState(
            bias_ma5_pct=bias_pct,
            bias_ma10_pct=0.0,
            bias_ma20_pct=0.0,
            label="NEUTRAL",
            chasing=False,
        ),
        volume=VolumeState(
            last_volume=1_000_000.0,
            avg_5d=1_000_000.0,
            ratio=1.0,
            label="NORMAL",
        ),
        macd=MacdState(
            dif=0.1, dea=0.05, bar=0.05,
            cross=cross, above_zero=above_zero,
        ),
        rsi=RsiState(rsi6=55.0, rsi14=55.0, label="NEUTRAL"),
        sr=SupportResistance(
            support=9.5, resistance=11.0,
            distance_to_support_pct=5.0,
            distance_to_resistance_pct=10.0,
        ),
    )


def _score(code: str, name: str, score_val: float, **bundle_kwargs: Any) -> ResearchScore:
    bundle = _bundle(**bundle_kwargs)
    return ResearchScore(
        code=code, name=name,
        last_date="2026-05-04",
        last_close=10.0,
        score=score_val,
        signal="BUY" if score_val >= 65 else "HOLD",
        sub_scores={"trend": 80.0, "momentum": 60.0, "rsi": 70.0, "volume": 60.0, "bias": 80.0, "structure": 70.0},
        reasons=("test-reason",),
        risks=(),
        indicators=bundle,
    )


# ---------------------------------------------------------------------- #
# Fixtures
# ---------------------------------------------------------------------- #
@dataclass
class _FakeFeed:
    df: pd.DataFrame

    @property
    def params(self) -> Any:
        outer_df = self.df

        class P:
            dataname = outer_df

        return P()


@pytest.fixture
def virtual_clock() -> Any:
    """锁定 2026-05-04（周一）—— 下一交易日是 2026-05-05。"""
    clock = VirtualClock(date(2026, 5, 4))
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
    """打桩所有外部 IO：feed/score/halts/feishu/index/signal_store."""
    state: dict[str, Any] = {
        "scores": {},      # code -> ResearchScore | None
        "halted": set(),   # 停牌 codes
        "feishu_calls": [],
        "feishu_succeed": True,
        "feishu_raise": False,
    }

    # load_backtrader_data：返回一个简单 DataFrame 包装
    def _fake_feed(stock_code: str, **_kwargs: Any) -> _FakeFeed:
        df = pd.DataFrame(
            {
                "date": pd.date_range("2026-01-01", periods=30),
                "open": [10.0] * 30,
                "high": [10.5] * 30,
                "low": [9.5] * 30,
                "close": [10.0] * 30,
                "volume": [1_000_000] * 30,
            }
        )
        return _FakeFeed(df=df)

    monkeypatch.setattr(eod_pipeline, "load_backtrader_data", _fake_feed)

    # score_dataframe → 查表
    def _fake_score(df: pd.DataFrame, code: str, name: str = "") -> Any:
        return state["scores"].get(code)

    monkeypatch.setattr(eod_pipeline, "score_dataframe", _fake_score)

    # ATR：返回固定数字，避免触发计算
    monkeypatch.setattr(eod_pipeline, "compute_atr", lambda df: 0.5)

    class _Stops:
        atr = 0.5
        stop_loss = 9.0
        take_profit = 12.0

    monkeypatch.setattr(
        eod_pipeline, "compute_atr_stops", lambda price, atr: _Stops()
    )

    # halts.is_halted / load_halts
    def _fake_is_halted(code: str, target: date) -> bool:
        return code in state["halted"]

    monkeypatch.setattr(eod_pipeline.halts_mod, "is_halted", _fake_is_halted)
    monkeypatch.setattr(
        eod_pipeline.halts_mod, "load_halts", lambda target: pd.DataFrame()
    )

    # 飞书
    def _fake_send_summary(**kwargs: Any) -> bool:
        state["feishu_calls"].append(kwargs)
        if state["feishu_raise"]:
            raise RuntimeError("飞书故意失败")
        return state["feishu_succeed"]

    monkeypatch.setattr(
        eod_pipeline.feishu_mod, "send_daily_summary", _fake_send_summary
    )

    # 指数 fetcher
    monkeypatch.setattr(
        eod_pipeline.index_fetcher,
        "fetch_index_daily",
        lambda **kwargs: pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-05-04"]),
                "open": [4500.0],
                "high": [4520.0],
                "low": [4480.0],
                "close": [4510.0],
            }
        ),
    )

    # signal store record_run：占位，避免真实落库
    monkeypatch.setattr(
        eod_pipeline.signal_store_mod.SignalStore,
        "record_run",
        lambda self, passed, blocked, **kw: "stub-run-id",
    )

    # watchlist：用一个内存版替代默认 store
    class _WL:
        def list_all(self) -> list[dict[str, str]]:
            return [
                {"code": "600519", "name": "贵州茅台"},
                {"code": "000858", "name": "五粮液"},
                {"code": "300750", "name": "宁德时代"},
            ]

    monkeypatch.setattr(
        eod_pipeline.wl_store_mod, "get_default_store", lambda: _WL()
    )

    # 风控规则：不限制
    from risk import RiskRules

    monkeypatch.setattr(
        eod_pipeline, "load_risk_rules", lambda config_path=None: RiskRules()
    )

    return state


# ---------------------------------------------------------------------- #
# 测试
# ---------------------------------------------------------------------- #
def _seed_accounts(mgr: accounts_mod.AccountManager) -> dict[str, int]:
    out: dict[str, int] = {}
    out["sma"] = mgr.create("保守", 500_000.0, strategy_id="sma_cross").id
    out["macd"] = mgr.create("进攻", 500_000.0, strategy_id="macd").id
    out["mr"] = mgr.create("均值", 500_000.0, strategy_id="mean_reversion").id
    out["bench"] = mgr.create(
        "基准", 500_000.0, strategy_id="benchmark_hs300"
    ).id
    out["manual"] = mgr.create("人工", 500_000.0, strategy_id="manual").id
    out["unknown"] = mgr.create("未知", 500_000.0, strategy_id="weird_xyz").id
    return out


def test_full_flow(
    virtual_clock: Any,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    """全流程：sma_cross / macd / mean_reversion 各产 1 BUY；benchmark/manual 跳过。"""
    ids = _seed_accounts(isolated_manager)

    # 给 3 个 code 分配不同条件的 score
    stub_externals["scores"] = {
        # sma_cross: score>=70 + BUY → BUY
        "600519": _score("600519", "贵州茅台", score_val=75.0),
        # macd: score>=65 + golden + above_zero → BUY
        "000858": _score(
            "000858", "五粮液", score_val=68.0, golden=True, above_zero=True
        ),
        # mean_reversion: score>=60 + bias < -5% → BUY
        "300750": _score(
            "300750", "宁德时代", score_val=65.0, bias_pct=-6.0
        ),
    }

    result = eod_pipeline.main(
        target_date=date(2026, 5, 4),
        push=True,
        logs_dir=tmp_path / "logs",
    )

    assert result.target_date == date(2026, 5, 4)
    # benchmark + manual 不属于 accounts_processed 的常规跑（manual 仍处理但 advisory）
    # benchmark 跳过；其他 5 个进 specs
    assert ids["bench"] not in result.accounts_processed
    assert ids["sma"] in result.accounts_processed
    assert ids["macd"] in result.accounts_processed
    assert ids["mr"] in result.accounts_processed
    assert ids["manual"] in result.accounts_processed
    assert ids["unknown"] in result.accounts_processed

    # sma_cross 1 BUY；macd 1 BUY；mean_reversion 1 BUY；manual advisory（不入队）；unknown 跳过
    sma_br = result.accounts_breakdown[ids["sma"]]
    assert sma_br["signals_total"] == 1
    assert sma_br["signals_passed"] == 1
    assert sma_br["pending_enqueued"] == 1

    macd_br = result.accounts_breakdown[ids["macd"]]
    assert macd_br["signals_total"] == 1
    assert macd_br["pending_enqueued"] == 1

    mr_br = result.accounts_breakdown[ids["mr"]]
    assert mr_br["signals_total"] == 1
    assert mr_br["pending_enqueued"] == 1

    # 入队总数：3
    assert result.pending_enqueued == 3
    # match_date = 2026-05-05（周二）
    pending = isolated_pending.list(limit=100)
    assert len(pending) == 3
    assert all(p.match_date == "2026-05-05" for p in pending)

    # 推送：被调用，且 push_success=True
    assert result.push_success is True
    # benchmark 跳过 + unknown 跳过 → 飞书调用数应等于参与的 4 个非跳过账户
    # sma + macd + mr + manual = 4 张卡片
    assert len(stub_externals["feishu_calls"]) == 4

    # 落库
    log_file = tmp_path / "logs" / "2026-05-04.json"
    assert log_file.exists()


def test_halted_signal_filtered(
    virtual_clock: Any,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    sma_id = isolated_manager.create("保守", 500_000.0, strategy_id="sma_cross").id
    stub_externals["scores"] = {
        "600519": _score("600519", "贵州茅台", score_val=75.0),
        "000858": _score("000858", "五粮液", score_val=80.0),
        "300750": _score("300750", "宁德时代", score_val=80.0),
    }
    stub_externals["halted"] = {"600519"}

    result = eod_pipeline.main(
        target_date=date(2026, 5, 4),
        push=False,
        logs_dir=tmp_path / "logs",
    )
    br = result.accounts_breakdown[sma_id]
    # 3 个候选 → 3 个 BUY 信号；停牌过滤掉 600519
    assert br["signals_total"] == 3
    assert br["signals_halted"] == 1
    assert br["signals_passed"] == 2
    assert br["pending_enqueued"] == 2
    # 入队的两个不应包含 600519
    pending = isolated_pending.list(limit=10)
    codes = {p.code for p in pending}
    assert "600519" not in codes


def test_manual_account_advisory_only(
    virtual_clock: Any,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    manual_id = isolated_manager.create(
        "人工", 500_000.0, strategy_id="manual"
    ).id
    stub_externals["scores"] = {
        "600519": _score("600519", "贵州茅台", score_val=75.0),
    }
    result = eod_pipeline.main(
        target_date=date(2026, 5, 4),
        push=False,
        logs_dir=tmp_path / "logs",
    )
    br = result.accounts_breakdown[manual_id]
    assert br["advisory"] is True
    # 至少 1 条建议，但 enqueue=0
    assert br["signals_passed"] >= 1
    assert br["pending_enqueued"] == 0
    # 全局 pending_enqueued 也应是 0
    assert result.pending_enqueued == 0
    assert isolated_pending.count() == 0


def test_unknown_strategy_warns_and_skips(
    virtual_clock: Any,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    weird_id = isolated_manager.create(
        "未知", 500_000.0, strategy_id="weird_xyz"
    ).id
    stub_externals["scores"] = {
        "600519": _score("600519", "贵州茅台", score_val=75.0),
    }
    with caplog.at_level("WARNING"):
        result = eod_pipeline.main(
            target_date=date(2026, 5, 4),
            push=False,
            logs_dir=tmp_path / "logs",
        )
    br = result.accounts_breakdown[weird_id]
    assert br["skipped"] is True
    assert "weird_xyz" in br["skip_reason"]
    assert any(
        "未知策略" in record.message or "weird_xyz" in record.message
        for record in caplog.records
    )


def test_push_failure_does_not_block(
    virtual_clock: Any,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    isolated_manager.create("保守", 500_000.0, strategy_id="sma_cross")
    stub_externals["scores"] = {
        "600519": _score("600519", "贵州茅台", score_val=75.0),
    }
    stub_externals["feishu_raise"] = True

    result = eod_pipeline.main(
        target_date=date(2026, 5, 4),
        push=True,
        logs_dir=tmp_path / "logs",
    )
    # 推送整体记为失败，但 enqueue 仍然完成
    assert result.push_success is False
    assert result.pending_enqueued >= 1


def test_replay_mode_skips_feishu(
    virtual_clock: Any,
    isolated_manager: accounts_mod.AccountManager,
    isolated_pending: pending_mod.PendingOrderStore,
    stub_externals: dict[str, Any],
    tmp_path: Path,
) -> None:
    isolated_manager.create("保守", 500_000.0, strategy_id="sma_cross")
    stub_externals["scores"] = {
        "600519": _score("600519", "贵州茅台", score_val=75.0),
    }
    eod_pipeline.main(
        target_date=date(2026, 5, 4),
        push=False,
        logs_dir=tmp_path / "logs",
    )
    assert stub_externals["feishu_calls"] == []


def test_next_trading_day_skips_weekend() -> None:
    # 周五 2026-05-08 → 下一交易日 = 周一 2026-05-11
    assert eod_pipeline._next_trading_day(date(2026, 5, 8)) == date(2026, 5, 11)
    # 周一 2026-05-04 → 周二
    assert eod_pipeline._next_trading_day(date(2026, 5, 4)) == date(2026, 5, 5)
    # 周六 → 周一
    assert eod_pipeline._next_trading_day(date(2026, 5, 9)) == date(2026, 5, 11)
