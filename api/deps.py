"""FastAPI 依赖注入.

Broker / Settings 等"昂贵"对象通过 ``functools.lru_cache`` 做进程内单例。
路由处理函数用 ``Depends(get_broker)`` 拿到实例，便于测试时 monkey-patch。
"""

from __future__ import annotations

from functools import lru_cache

from broker import PaperBroker, open_paper_broker
from config.settings import Settings, get_settings


@lru_cache(maxsize=1)
def get_broker() -> PaperBroker:
    """返回全局唯一的 PaperBroker 实例（首次调用时打开 SQLite）."""
    return open_paper_broker()


@lru_cache(maxsize=1)
def get_app_settings() -> Settings:
    return get_settings()


def reset_caches() -> None:
    """测试用：清空所有依赖缓存，下次注入时重新创建."""
    get_broker.cache_clear()
    get_app_settings.cache_clear()


__all__ = [
    "get_broker",
    "get_app_settings",
    "reset_caches",
]
