"""东方财富反爬绕过 patch（移植自 ZhuLinsen/daily_stock_analysis#453）.

问题:
    push2.eastmoney.com / push2his.eastmoney.com / fund.eastmoney.com
    对默认 Python ``requests`` UA + 无授权 cookie 的请求会立即断开
    （``RemoteDisconnected``）。

方案:
    monkey-patch ``requests.Session.request``：对目标域名:
    1. 调东财授权接口 ``anonflow2.eastmoney.com/backend/api/webreport``
       拿 ``nid`` 令牌（带 ``st_nvi`` cookie + 浏览器指纹 payload）
    2. 注入 ``nid18=<NID>`` cookie + 随机 User-Agent
    3. 短暂随机 sleep（0.2-0.8s）降低被识别为爬虫的概率

    NID 令牌缓存 20s，复用同令牌减少授权接口压力。

启用:
    环境变量 ``QT_EASTMONEY_PATCH=1`` 时启用；默认关闭（不破坏正常环境）。

注意:
    - 与 :mod:`utils.dns_bypass` 互补：dns_bypass 解决 DNS / proxy 路径
      问题，本模块解决服务器反爬识别问题
    - 永不抛异常 — 授权失败时 fallback 到只加 UA + 不加 cookie，让
      上游自己处理失败
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import secrets
import threading
import time
import uuid
from typing import Any

logger = logging.getLogger(__name__)

# 触发 patch 的目标域名
_TARGET_HOSTS: tuple[str, ...] = (
    "push2.eastmoney.com",
    "push2his.eastmoney.com",
    "fund.eastmoney.com",
    # push2 还有数字子域 17/79/80/82/48 等，统一关键词匹配 push2.eastmoney
    "push2",
)

# 备用 User-Agent 池（避免引入 fake_useragent 依赖）
_UA_POOL: tuple[str, ...] = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_2) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.2 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36 Edg/129.0.0.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
)


# ---------------------------------------------------------------------- #
# NID 缓存（20s TTL）
# ---------------------------------------------------------------------- #
class _NIDCache:
    def __init__(self) -> None:
        self.value: str | None = None
        self.expire_at: float = 0.0
        self.lock = threading.Lock()


_cache = _NIDCache()
_NID_TTL: float = 20.0
_NID_FAIL_TTL: float = 5 * 60.0  # 失败时拉长 TTL 避免反复重试


def _generate_uuid_md5() -> str:
    return hashlib.md5(str(uuid.uuid4()).encode("utf-8")).hexdigest()


def _generate_st_nvi() -> str:
    """生成 st_nvi cookie 值（前 21 字符随机串 + sha256 前 4 字符）."""
    charset = "useandom-26T198340PX75pxJACKVERYMINDBUSHWOLF_GQZbfghjklqvwyzrict"
    rand = "".join(secrets.choice(charset) for _ in range(21))
    h = hashlib.sha256(rand.encode("utf-8")).hexdigest()[:4]
    return rand + h


def _fetch_nid(user_agent: str) -> str | None:
    """调东财授权接口拿 NID（带 20s 缓存）."""
    import requests  # 延迟 import

    now = time.time()
    if _cache.value and now < _cache.expire_at:
        return _cache.value

    with _cache.lock:
        if _cache.value and time.time() < _cache.expire_at:
            return _cache.value

        try:
            screen = random.choice(["1920X1080", "2560X1440", "3840X2160"])
            payload = json.dumps(
                {
                    "osPlatform": "Windows",
                    "sourceType": "WEB",
                    "osversion": "Windows 10.0",
                    "language": "zh-CN",
                    "timezone": "Asia/Shanghai",
                    "webDeviceInfo": {
                        "screenResolution": screen,
                        "userAgent": user_agent,
                        "canvasKey": _generate_uuid_md5(),
                        "webglKey": _generate_uuid_md5(),
                        "fontKey": _generate_uuid_md5(),
                        "audioKey": _generate_uuid_md5(),
                    },
                }
            )
            headers = {
                "Cookie": f"st_nvi={_generate_st_nvi()}",
                "Content-Type": "application/json",
                "User-Agent": user_agent,
            }
            # 用 _orig_request 走原生 requests（避免递归 patched）
            r = _orig_request(
                requests.Session(),
                "POST",
                "https://anonflow2.eastmoney.com/backend/api/webreport",
                headers=headers,
                data=payload,
                timeout=10,
            )
            r.raise_for_status()
            nid = r.json()["data"]["nid"]
            _cache.value = nid
            _cache.expire_at = time.time() + _NID_TTL
            return nid
        except Exception as exc:  # noqa: BLE001
            logger.debug("eastmoney nid fetch failed: %s", exc)
            _cache.value = None
            _cache.expire_at = time.time() + _NID_FAIL_TTL
            return None


# ---------------------------------------------------------------------- #
# patch
# ---------------------------------------------------------------------- #
_orig_request: Any = None
_INSTALLED = False


def _is_target(url: str | None) -> bool:
    if not url:
        return False
    return any(d in url for d in _TARGET_HOSTS)


def _patched_request(self, method, url, **kwargs):  # type: ignore[no-untyped-def]
    if not _is_target(url):
        return _orig_request(self, method, url, **kwargs)

    ua = random.choice(_UA_POOL)
    headers = dict(kwargs.get("headers") or {})
    headers["User-Agent"] = ua
    nid = _fetch_nid(ua)
    if nid:
        # 业务代码可能已带 Cookie；追加而不是覆盖
        existing_cookie = headers.get("Cookie", "")
        nid_kv = f"nid18={nid}"
        headers["Cookie"] = (
            f"{existing_cookie}; {nid_kv}" if existing_cookie else nid_kv
        )
    kwargs["headers"] = headers
    # 短暂随机 sleep 降低风控（比原版 1-4s 缩短，避免阻塞 endpoint）
    time.sleep(random.uniform(0.2, 0.8))
    return _orig_request(self, method, url, **kwargs)


def install_patch() -> None:
    """全局安装 patch；幂等。仅当 env ``QT_EASTMONEY_PATCH=1`` 时生效."""
    global _orig_request, _INSTALLED
    if _INSTALLED:
        return
    if os.environ.get("QT_EASTMONEY_PATCH", "").strip() not in ("1", "true", "yes", "on"):
        logger.debug("eastmoney_patch: 未启用（QT_EASTMONEY_PATCH != 1）")
        return

    try:
        import requests
    except ImportError:
        logger.warning("eastmoney_patch: requests 未安装，跳过")
        return

    _orig_request = requests.Session.request
    requests.Session.request = _patched_request  # type: ignore[assignment]
    _INSTALLED = True
    logger.info(
        "eastmoney_patch 已启用 · 目标 %s · NID TTL=%ds",
        _TARGET_HOSTS, int(_NID_TTL),
    )


def uninstall_patch() -> None:
    """恢复原生 requests（测试用）."""
    global _INSTALLED
    if _orig_request is None:
        return
    import requests
    requests.Session.request = _orig_request  # type: ignore[assignment]
    _INSTALLED = False
    with _cache.lock:
        _cache.value = None
        _cache.expire_at = 0.0


__all__ = ["install_patch", "uninstall_patch"]
