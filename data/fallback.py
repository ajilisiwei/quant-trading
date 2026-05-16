"""统一 East Money → Sina 降级 wrapper.

背景
====
本地 Clash TUN 经常拒掉 ``push2.eastmoney.com`` 系列接口（``RemoteDisconnected``
/ ``ProxyError`` / ``ConnectionError``），导致市场速览 5+ 数据源同时空。
``utils.dns_bypass`` + ``utils.eastmoney_patch`` 处理网络层，
本模块在**业务层**统一封装：「先尝东财，连接异常 → 调新浪兜底」。

使用方式
========

.. code-block:: python

    from data.fallback import with_sina_fallback

    df = with_sina_fallback(
        primary=lambda: ak.stock_zh_index_spot_em(symbol="沪深重要指数"),
        fallback=lambda: _sina_indices(),
        label="indexes",
    )

异常分类
========
- ``CONNECTION_ERRORS``：网络层失败（push2 不可达 / DNS 解析失败 / 代理拒绝），
  必然触发 fallback。
- ``SOFT_ERRORS``：业务/数据层异常（接口签名变了、返回为空）。
  默认也触发 fallback，可由调用方通过 ``fallback_on_any_exception=False`` 关闭。

API 稳定性
==========
- 此模块不引入新依赖。
- 函数签名是 keyword-only，便于在 ``analytics`` / ``api`` 各 caller 之间统一调用风格。
- 任何 fallback 调用失败时，wrapper 不再吞异常 —— 让调用方决定降级数据或 raise。
"""

from __future__ import annotations

import logging
import socket
from collections.abc import Callable
from http.client import RemoteDisconnected
from typing import TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

# ---------------------------------------------------------------------- #
# 异常分类
# ---------------------------------------------------------------------- #
# 网络层"必然 fallback"的异常：连接被关闭 / 代理拒绝 / DNS / 超时。
# 这些都不是接口语义错误，单纯换源即可。
_CONNECTION_BASES: tuple[type[BaseException], ...] = (
    ConnectionError,        # 含 ProxyError、ConnectionResetError 等子类
    RemoteDisconnected,
    TimeoutError,
    socket.timeout,
    socket.gaierror,
    OSError,                # 兜底：某些 akshare 代码会把 urllib3 异常 reraise 成 OSError
)

try:  # pragma: no cover - requests 是 akshare 强依赖，几乎总是装上
    import requests as _requests

    _CONNECTION_BASES = _CONNECTION_BASES + (
        _requests.exceptions.ConnectionError,
        _requests.exceptions.Timeout,
        _requests.exceptions.ProxyError,
        _requests.exceptions.ChunkedEncodingError,
    )
except Exception:  # noqa: BLE001
    pass

try:  # pragma: no cover - urllib3 同上
    import urllib3.exceptions as _urllib3_exc

    _CONNECTION_BASES = _CONNECTION_BASES + (
        _urllib3_exc.ProtocolError,
        _urllib3_exc.MaxRetryError,
        _urllib3_exc.NewConnectionError,
    )
except Exception:  # noqa: BLE001
    pass

CONNECTION_ERRORS: tuple[type[BaseException], ...] = _CONNECTION_BASES


def is_connection_error(exc: BaseException) -> bool:
    """判断 ``exc`` 是否属于网络层（必然 fallback）异常类别."""
    return isinstance(exc, CONNECTION_ERRORS)


# ---------------------------------------------------------------------- #
# 通用 wrapper
# ---------------------------------------------------------------------- #
def with_sina_fallback(
    *,
    primary: Callable[[], T],
    fallback: Callable[[], T],
    label: str = "<unnamed>",
    fallback_on_any_exception: bool = True,
) -> T:
    """先调 ``primary``（东财），网络异常 → 调 ``fallback``（新浪）.

    :param primary: 东财 fetcher（无参 closure）
    :param fallback: 新浪 fetcher（无参 closure），返回值 shape 必须与 primary 兼容
    :param label: 日志用标签，便于排查到底是哪个数据源降级了
    :param fallback_on_any_exception: True（默认）= 任何异常都触发 fallback；
        False = 仅 :data:`CONNECTION_ERRORS` 触发 fallback，其它异常照常 raise。
        建议保持 True：东财接口偶尔会因为字段变更等抛 ``KeyError`` / ``ValueError``，
        此时同样需要降级。
    :raises: fallback 也失败时，抛 fallback 实际抛出的异常（保留原始 traceback）。
    """
    try:
        return primary()
    except Exception as exc:  # noqa: BLE001
        if not fallback_on_any_exception and not is_connection_error(exc):
            raise
        if is_connection_error(exc):
            logger.info(
                "east_money[%s] connection failed → sina fallback: %s",
                label, _short_repr(exc),
            )
        else:
            logger.warning(
                "east_money[%s] failed (non-network) → sina fallback: %s: %s",
                label, type(exc).__name__, _short_repr(exc),
            )
        return fallback()


def with_fallback_chain(
    *,
    sources: list[tuple[str, Callable[[], T]]],
    label: str = "<unnamed>",
    fallback_on_any_exception: bool = True,
    skip_empty: bool = False,
) -> T:
    """按顺序尝试 N 个数据源；每个失败 → 尝试下一个；全失败 → raise 最后异常.

    与 :func:`with_sina_fallback` 的区别：
        - 支持 N 个 fallback 源（east → sina → ths …）
        - 每个源带名字标签，便于 log 排查
        - ``skip_empty=True``：源返回空（``items=[]`` 或 ``(items=[], src)``）也视为
          失败，自动尝试下一个；适用于"宁可换源也别返回空"的场景

    :param sources: ``[(name, fn), ...]`` 按优先级排列；name 仅用于 log
    :param label: 日志标签
    :param fallback_on_any_exception: 同 :func:`with_sina_fallback`
    :param skip_empty: 若源返回 ``(empty_list, _)`` 也跳过；要求源返回 tuple
    :raises: 全部失败时抛最后一个源的异常；若 ``skip_empty=True`` 且所有源都返回空，
        返回最后一个源的结果（即空），不 raise
    """
    if not sources:
        raise ValueError("with_fallback_chain: sources 不能为空")

    last_exc: BaseException | None = None
    last_result: T | None = None
    for i, (name, fn) in enumerate(sources):
        try:
            result = fn()
            if skip_empty and _is_empty_result(result):
                logger.info(
                    "fallback_chain[%s/%s] source=%s returned empty → try next",
                    label, i, name,
                )
                last_result = result
                continue
            if i > 0:
                logger.info(
                    "fallback_chain[%s] succeeded with source=%s (after %d failed)",
                    label, name, i,
                )
            return result
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if not fallback_on_any_exception and not is_connection_error(exc):
                raise
            if is_connection_error(exc):
                logger.info(
                    "fallback_chain[%s] source=%s connection failed → try next: %s",
                    label, name, _short_repr(exc),
                )
            else:
                logger.warning(
                    "fallback_chain[%s] source=%s failed (non-network) → try next: %s: %s",
                    label, name, type(exc).__name__, _short_repr(exc),
                )

    if last_exc is not None and (not skip_empty or last_result is None):
        raise last_exc
    return last_result  # type: ignore[return-value]


def _is_empty_result(result: object) -> bool:
    """判断 source 返回值是否"空"——支持 list / tuple(items, src) 两种 shape."""
    if result is None:
        return True
    if isinstance(result, tuple) and len(result) >= 1:
        first = result[0]
        if first is None:
            return True
        try:
            return len(first) == 0  # type: ignore[arg-type]
        except TypeError:
            return False
    try:
        return len(result) == 0  # type: ignore[arg-type]
    except TypeError:
        return False


def safe_call(
    fn: Callable[[], T],
    *,
    default: T,
    label: str = "<unnamed>",
) -> T:
    """调 ``fn``，任何异常返回 ``default``；统一 log 用，避免 fetcher 散落 try/except.

    适用于"没有 fallback 数据源，失败就降级为空"的场景（如 individual_fund_flow_rank
    新浪无等价品）。
    """
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s failed → default: %s: %s",
                       label, type(exc).__name__, _short_repr(exc))
        return default


def _short_repr(exc: BaseException, limit: int = 200) -> str:
    s = str(exc)
    if len(s) > limit:
        return s[:limit] + "…"
    return s


__all__ = [
    "CONNECTION_ERRORS",
    "is_connection_error",
    "with_sina_fallback",
    "with_fallback_chain",
    "safe_call",
]
