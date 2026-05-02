"""scripts.hs300_baseline 单测。

策略：
- AccountManager 隔离到 tmp_path；
- :func:`data.index_fetcher.fetch_index_daily` 通过 monkeypatch 返回固定价格；
- broker 真实使用（PaperBroker），便于验证现金/持仓变化。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from broker import accounts as accounts_mod
from scripts import hs300_baseline


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# Fixtures
# ---------------------------------------------------------------------- #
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
def stub_index(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """状态字典里的 ``price`` 是 **ETF NAV（元）**；mock 把 NAV ×1000 当作指数值
    返回，让 ``hs300_baseline._fetch_etf_close`` 通过 ÷1000 代理换算回原 NAV."""
    state: dict[str, Any] = {"price": 4.50}
    INDEX_RATIO = 1000.0

    def _fake_fetch(**kwargs: Any) -> pd.DataFrame:
        idx_value = state["price"] * INDEX_RATIO
        return pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-05-04"]),
                "open": [idx_value],
                "high": [idx_value],
                "low": [idx_value],
                "close": [idx_value],
            }
        )

    monkeypatch.setattr(
        hs300_baseline.index_fetcher, "fetch_index_daily", _fake_fetch
    )
    # 关掉 daily/510300.parquet 直读分支（保证测试只走 index_fetcher mock）
    fake_path = Path("/__nonexistent__/510300.parquet")
    monkeypatch.setattr(
        hs300_baseline,
        "_fetch_etf_close",
        # 直接重写，确保走 fallback 路径
        lambda target_date=None: state["price"] if state.get("_unavailable") is None else None,
    )
    return state


@pytest.fixture
def stub_index_real_path(monkeypatch: pytest.MonkeyPatch, tmp_path) -> dict[str, Any]:
    """另一个 fixture：保留 _fetch_etf_close 真实实现（含 parquet 优先）；
    只 mock 底层 index_fetcher，方便验证回退分支."""
    state: dict[str, Any] = {"price": 4.50}
    INDEX_RATIO = 1000.0

    def _fake_fetch(**kwargs: Any) -> pd.DataFrame:
        idx_value = state["price"] * INDEX_RATIO
        return pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-05-04"]),
                "open": [idx_value],
                "high": [idx_value],
                "low": [idx_value],
                "close": [idx_value],
            }
        )

    monkeypatch.setattr(
        hs300_baseline.index_fetcher, "fetch_index_daily", _fake_fetch
    )
    return state


# ---------------------------------------------------------------------- #
# Tests
# ---------------------------------------------------------------------- #
def test_first_buy_with_full_cash(
    isolated_manager: accounts_mod.AccountManager,
    stub_index: dict[str, Any],
) -> None:
    """现金 500_000，价格 4.50 → floor(500000/4.50/100)*100 = 1_111_00 = 111_100 股."""
    spec = isolated_manager.create(
        "HS300 基准", 500_000.0, strategy_id="benchmark_hs300"
    )
    stub_index["price"] = 4.50

    res = hs300_baseline.maintain_baseline_account(
        account_id=spec.id, target_date=date(2026, 5, 4)
    )
    assert res["action"] == "buy"
    # 含手续费缓冲（默认 commission=2.5e-4）：
    # floor(500000 / (4.50 * 1.00025) / 100) * 100 = 111_000
    assert res["qty"] == 111_000
    assert res["price"] == 4.50

    broker = isolated_manager.get_broker(spec.id)
    positions = broker.get_positions({hs300_baseline.HS300_ETF_CODE: 4.50})
    assert hs300_baseline.HS300_ETF_CODE in positions
    assert positions[hs300_baseline.HS300_ETF_CODE].qty == 111_000


def test_already_holding_only_snapshots(
    isolated_manager: accounts_mod.AccountManager,
    stub_index: dict[str, Any],
) -> None:
    spec = isolated_manager.create(
        "HS300 基准", 500_000.0, strategy_id="benchmark_hs300"
    )
    # 第一次：建仓
    res1 = hs300_baseline.maintain_baseline_account(
        account_id=spec.id, target_date=date(2026, 5, 4)
    )
    assert res1["action"] == "buy"
    qty_after_buy = res1["qty"]

    broker = isolated_manager.get_broker(spec.id)
    cash_after_buy = broker.get_cash()

    # 第二次：仅 snapshot；持仓不变；不再触发新订单
    stub_index["price"] = 4.60  # 价格变动也不应触发新订单
    res2 = hs300_baseline.maintain_baseline_account(
        account_id=spec.id, target_date=date(2026, 5, 5)
    )
    assert res2["action"] == "snapshot"
    assert res2["price"] == 4.60

    positions = broker.get_positions({hs300_baseline.HS300_ETF_CODE: 4.60})
    assert positions[hs300_baseline.HS300_ETF_CODE].qty == qty_after_buy
    # 现金未变（只 snapshot）
    assert broker.get_cash() == cash_after_buy


def test_account_not_found_skips(
    isolated_manager: accounts_mod.AccountManager,
    stub_index: dict[str, Any],
) -> None:
    res = hs300_baseline.maintain_baseline_account(account_id=999_999)
    assert res["action"] == "skip"
    assert res["reason"] == "account_not_found"


def test_wrong_strategy_skips(
    isolated_manager: accounts_mod.AccountManager,
    stub_index: dict[str, Any],
) -> None:
    spec = isolated_manager.create(
        "Other", 100_000.0, strategy_id="sma_cross"
    )
    res = hs300_baseline.maintain_baseline_account(account_id=spec.id)
    assert res["action"] == "skip"
    assert res["reason"] == "wrong_strategy"


def test_main_iterates_all_benchmarks(
    isolated_manager: accounts_mod.AccountManager,
    stub_index: dict[str, Any],
) -> None:
    a = isolated_manager.create(
        "HS300 A", 500_000.0, strategy_id="benchmark_hs300"
    )
    b = isolated_manager.create(
        "HS300 B", 300_000.0, strategy_id="benchmark_hs300"
    )
    isolated_manager.create("Other", 100_000.0, strategy_id="sma_cross")

    out = hs300_baseline.main(target_date=date(2026, 5, 4))
    assert out["processed"] == 2
    aids = {r["account_id"] for r in out["results"]}
    assert aids == {a.id, b.id}


def test_main_with_no_benchmark_accounts_returns_empty(
    isolated_manager: accounts_mod.AccountManager,
    stub_index: dict[str, Any],
) -> None:
    isolated_manager.create("Other", 100_000.0, strategy_id="sma_cross")
    out = hs300_baseline.main(target_date=date(2026, 5, 4))
    assert out["processed"] == 0
    assert out["results"] == []


def test_price_unavailable_skips(
    isolated_manager: accounts_mod.AccountManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = isolated_manager.create(
        "HS300 基准", 500_000.0, strategy_id="benchmark_hs300"
    )
    monkeypatch.setattr(
        hs300_baseline.index_fetcher,
        "fetch_index_daily",
        lambda **kwargs: pd.DataFrame(),
    )
    res = hs300_baseline.maintain_baseline_account(account_id=spec.id)
    assert res["action"] == "skip"
    assert res["reason"] == "price_unavailable"
