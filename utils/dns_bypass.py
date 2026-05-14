"""绕开 Clash TUN fake-ip 的 DNS patch.

问题背景:
    本地开启 Clash Verge TUN 模式时，所有走 ``socket.getaddrinfo`` 的
    DNS 解析都被劫持返回 fake-ip（``198.18.x.x``）。即使 Clash 配置里
    设置了 ``fake-ip-filter: +.eastmoney.com``，Clash Verge 的 profile
    机制可能覆盖运行时 dns 段，导致 filter 无效。

    后果: 任何调 ``push2.eastmoney.com`` / ``17.push2.eastmoney.com``
    等东财服务器的接口（板块资金流、行业概念榜、大盘指数等）的
    Python 代码都 ``RemoteDisconnected``，因为 fake-ip 节点把流量
    路由到一个不可达的代理。

实现:
    用 :mod:`dnspython` 直接查阿里 DoH / 国内公共 DNS（绕开 TUN），把
    白名单内的域名解析到**真实** IP，再让 ``socket.getaddrinfo`` 把这
    些真实 IP 返回给 ``requests`` / ``urllib3``。

    白名单内的域名（默认 ``.eastmoney.com``）会绕开 Clash；白名单外
    的域名保持原生 ``getaddrinfo`` 行为（GitHub / OpenAI 等仍走代理）。

启用方式:
    在 ``api/main.py`` 或 worker 入口最早处调用 :func:`install_bypass`
    （或导入此模块时自动安装，见底部）。

性能:
    - 解析结果 5 分钟 LRU 缓存
    - 默认 timeout=3s，失败 fallback 到原生 getaddrinfo
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

# 触发 bypass 的域名后缀白名单（小写，含起始的点便于后缀匹配）
_BYPASS_SUFFIXES: tuple[str, ...] = (".eastmoney.com",)

# 公共 DNS（境内可访问，不被 Clash 接管）
_PUBLIC_NAMESERVERS: tuple[str, ...] = ("223.5.5.5", "119.29.29.29", "114.114.114.114")

# 解析结果缓存 (host -> (ip, expire_at))
_CACHE: dict[str, tuple[str, float]] = {}
_CACHE_TTL: float = 300.0  # 5 分钟
_CACHE_LOCK = threading.Lock()

# 原生 getaddrinfo（patch 前保留）
_ORIG_GETADDRINFO = socket.getaddrinfo


def _should_bypass(host: str) -> bool:
    if not isinstance(host, str):
        return False
    h = host.lower()
    return any(h == s.lstrip(".") or h.endswith(s) for s in _BYPASS_SUFFIXES)


def _resolve_via_public_dns(host: str) -> str | None:
    """用 dnspython 查公共 DNS，返回首个 A 记录或 None."""
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(host)
        if hit is not None and hit[1] > now:
            return hit[0]

    try:
        import dns.resolver
    except ImportError:
        logger.warning("dnspython 未安装，DNS bypass 失效；pip install dnspython")
        return None

    r = dns.resolver.Resolver(configure=False)
    r.nameservers = list(_PUBLIC_NAMESERVERS)
    r.lifetime = 3.0
    r.timeout = 2.0
    try:
        answers = r.resolve(host, "A")
        if not answers:
            return None
        ip = answers[0].to_text()
    except Exception as exc:  # noqa: BLE001
        # CNAME 解析失败 / DNS 超时
        logger.debug("dns bypass resolve(%s) 失败: %s", host, exc)
        # 尝试 CNAME 链解析（dnspython 默认自动跟随，理论不需要）
        return None

    with _CACHE_LOCK:
        _CACHE[host] = (ip, now + _CACHE_TTL)
    logger.debug("dns bypass: %s → %s", host, ip)
    return ip


def _patched_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
    """对白名单域名走公共 DNS；其余走原生."""
    if isinstance(host, str) and _should_bypass(host):
        ip = _resolve_via_public_dns(host)
        if ip:
            # 把 host 替换成真实 IP，由原生 getaddrinfo 解析成 addrinfo 元组
            try:
                return _ORIG_GETADDRINFO(ip, *args, **kwargs)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "getaddrinfo(%s → %s) bypass 失败 fallback: %s",
                    host, ip, exc,
                )
    return _ORIG_GETADDRINFO(host, *args, **kwargs)


_INSTALLED = False


def install_bypass() -> None:
    """全局安装 patch。重复调用幂等。

    同时把白名单域名追加到 ``NO_PROXY`` 环境变量，让 ``requests`` 等
    库读到这些域名时跳过 ``HTTPS_PROXY`` 直连（否则即使 DNS 拿到真
    IP，requests 仍会走 Clash HTTP 代理 → ProxyError）。
    """
    import os
    global _INSTALLED
    if _INSTALLED:
        return
    socket.getaddrinfo = _patched_getaddrinfo  # type: ignore[assignment]

    # 把白名单后缀（去掉前置点）追加到 NO_PROXY / no_proxy
    bypass_hosts = ",".join(s.lstrip(".") for s in _BYPASS_SUFFIXES)
    for key in ("NO_PROXY", "no_proxy"):
        existing = os.environ.get(key, "")
        merged = f"{existing},{bypass_hosts}" if existing else bypass_hosts
        # 去重
        parts = [p.strip() for p in merged.split(",") if p.strip()]
        os.environ[key] = ",".join(dict.fromkeys(parts))

    _INSTALLED = True
    logger.info(
        "DNS bypass 已启用 · 白名单: %s · DNS: %s · NO_PROXY: %s",
        _BYPASS_SUFFIXES, _PUBLIC_NAMESERVERS, os.environ.get("NO_PROXY", ""),
    )


def uninstall_bypass() -> None:
    """恢复原生 getaddrinfo（测试用）."""
    global _INSTALLED
    socket.getaddrinfo = _ORIG_GETADDRINFO  # type: ignore[assignment]
    _INSTALLED = False
    with _CACHE_LOCK:
        _CACHE.clear()


__all__ = ["install_bypass", "uninstall_bypass"]
