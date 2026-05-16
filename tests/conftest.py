"""Pytest 全局配置.

- 隔离全局 ``Settings`` 缓存，避免测试间互相污染。
- 清除可能影响测试的环境变量。
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

import config.settings as settings_mod


_QT_ENV_KEYS = (
    "QT_FEISHU_WEBHOOK",
    "QT_FEISHU_SANDBOX",
    "QT_DATA_DIR",
    "QT_AKSHARE_TIMEOUT",
    "QT_AKSHARE_MAX_RETRIES",
    "QT_AKSHARE_RETRY_BACKOFF",
    "QT_PROXY",
    "QT_MAX_WORKERS",
    "QT_LOG_LEVEL",
    "QT_CONFIG_FILE",
)


@pytest.fixture(autouse=True)
def _reset_settings_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> Iterator[None]:
    """每个测试前清空 Settings 单例缓存与 QT_* 环境变量；
    并把 watchlist_store 单例重定向到临时 SQLite，避免污染生产 DB."""
    for key in _QT_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    settings_mod._cached = None

    # 隔离 watchlist 持久化（首次启动 seed 也指向不存在的临时文件，确保空表）
    from data import watchlist_store as wl_store_mod

    wl_store_mod._DEFAULT = wl_store_mod.WatchlistStore(
        db_path=tmp_path / "_wl_isolated.db",
        seed_config=tmp_path / "_no_seed.yaml",  # 不存在 → 空表
    )

    # 隔离 signal_subscription 持久化 (Sprint 17)
    from data import signal_subscription_store as sub_store_mod

    sub_store_mod._DEFAULT = sub_store_mod.SubscriptionStore(
        db_path=tmp_path / "_sub_isolated.db",
    )

    # 隔离 SignalStore 单例 —— 避免任何用 get_default_store() 的测试
    # （如 tests/api/test_signals_read.py::_seed_signal）把 smoke / seed 数据
    # 写到生产 data/signals.db（H8：历史信号被测试污染甚至覆盖）。
    from signals import store as sig_store_mod

    sig_store_mod._DEFAULT = sig_store_mod.SignalStore(
        db_path=tmp_path / "_signals_isolated.db",
    )

    yield
    settings_mod._cached = None
    wl_store_mod._DEFAULT = None
    sub_store_mod._DEFAULT = None
    sig_store_mod._DEFAULT = None


@pytest.fixture()
def isolated_data_dir(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """提供临时数据目录并通过 QT_DATA_DIR 注入到 Settings."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("QT_DATA_DIR", str(data_dir))
    settings_mod._cached = None
    return data_dir
