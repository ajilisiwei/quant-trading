"""API 测试 fixtures.

每个测试用一个隔离的 PaperBroker（临时 SQLite），通过 ``api.deps.get_broker``
依赖覆盖注入到 FastAPI 应用。
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.auth import ENV_TOKEN
from api.deps import get_broker, reset_caches
from api.main import app
from broker import PaperBroker
from broker import accounts as accounts_mod
from data import (
    signal_subscription_store as sub_store_mod,
    watchlist_store as wl_store_mod,
)
from llm.strategy import store as strategy_store_mod
from signals import store as sig_store_mod


TEST_TOKEN = "test-token-fixture"


@pytest.fixture
def auth_headers() -> dict[str, str]:
    """带 Bearer token 的 headers，所有受保护端点都需要."""
    return {"Authorization": f"Bearer {TEST_TOKEN}"}


@pytest.fixture
def broker(tmp_path: Path) -> PaperBroker:
    """临时 PaperBroker（每个测试独立 db）."""
    return PaperBroker(
        db_path=tmp_path / "paper.db",
        initial_cash=1_000_000.0,
        commission=2.5e-4,
    )


@pytest.fixture
def client(
    broker: PaperBroker,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[TestClient]:
    """带依赖覆盖 + token 已设置 的 TestClient.

    同时把 watchlist_store 单例重定向到 tmp_path，避免 API 测试污染
    生产 ``data/watchlist.db``。
    """
    monkeypatch.setenv(ENV_TOKEN, TEST_TOKEN)
    reset_caches()
    # 隔离 watchlist 持久化到 tmp_path，且不走 seed（保持初始空）
    isolated = wl_store_mod.WatchlistStore(
        db_path=tmp_path / "watchlist.db", seed_config=None
    )
    monkeypatch.setattr(wl_store_mod, "_DEFAULT", isolated)
    # 隔离 AccountManager 单例到 tmp_path —— 避免 seed_default_accounts
    # 与默认 4 账户写到生产 ``data/accounts.db``，并保证测试间互不污染
    isolated_mgr = accounts_mod.AccountManager(
        registry_path=tmp_path / "accounts.db",
        accounts_dir=tmp_path / "accounts",
    )
    monkeypatch.setattr(accounts_mod, "_DEFAULT", isolated_mgr)
    # 隔离信号订阅 store (Sprint 17)
    isolated_sub = sub_store_mod.SubscriptionStore(
        db_path=tmp_path / "signal_subscription.db"
    )
    monkeypatch.setattr(sub_store_mod, "_DEFAULT", isolated_sub)
    # 隔离 LLM strategy store — 防 test_llm_strategy_applicable 等测试
    # 把临时策略写入生产 data/llm.db
    isolated_strat = strategy_store_mod.StrategyStore(
        db_path=tmp_path / "llm.db"
    )
    monkeypatch.setattr(strategy_store_mod, "_default_store", isolated_strat)
    # 隔离 SignalStore —— 防 test_signals_read::_seed_signal 等测试把 smoke
    # 数据写入生产 data/signals.db（H8）。tests/conftest.py 也做了一次，这里
    # 显式 setattr 是为了在 client fixture 生命周期内对依赖 get_default_store()
    # 的 API 路由可见。
    isolated_sig = sig_store_mod.SignalStore(
        db_path=tmp_path / "signals_api_isolated.db"
    )
    monkeypatch.setattr(sig_store_mod, "_DEFAULT", isolated_sig)
    app.dependency_overrides[get_broker] = lambda: broker
    try:
        with TestClient(app) as c:
            yield c
    finally:
        app.dependency_overrides.clear()
        reset_caches()
        wl_store_mod._DEFAULT = None
        accounts_mod._DEFAULT = None
        sub_store_mod._DEFAULT = None
        strategy_store_mod._default_store = None
        sig_store_mod._DEFAULT = None
