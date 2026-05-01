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
def _reset_settings_cache(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """每个测试前清空 Settings 单例缓存与 QT_* 环境变量."""
    for key in _QT_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    settings_mod._cached = None
    yield
    settings_mod._cached = None


@pytest.fixture()
def isolated_data_dir(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """提供临时数据目录并通过 QT_DATA_DIR 注入到 Settings."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("QT_DATA_DIR", str(data_dir))
    settings_mod._cached = None
    return data_dir
