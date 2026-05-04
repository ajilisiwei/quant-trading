"""通用 JSON 文件缓存（Sprint 16-B）.

用于消息面 / 财报类工具——AKShare 限频明显且数据更新慢，做本地 cache
减少重复请求。

存储约定::

    data/cache/<namespace>/<key>.json

文件内容::

    {"_at": "<ISO datetime>", "_ttl": <seconds>, "data": <payload>}

调用方::

    cache = JSONCache("financials", ttl_seconds=4 * 3600)
    payload = cache.get_or_fetch("600519", lambda: _fetch_remote("600519"))
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_ROOT = PROJECT_ROOT / "data" / "cache"

_SAFE_KEY = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_filename(key: str) -> str:
    """确保 key 落到磁盘时不引入非法字符 / 路径穿越."""
    cleaned = _SAFE_KEY.sub("_", key.strip())
    if not cleaned:
        return "_"
    # 防止恶意 .. 路径
    return cleaned[:120]


class JSONCache:
    """单 namespace 内的 JSON 缓存. 线程安全（每次读写都是单文件操作）."""

    def __init__(
        self,
        namespace: str,
        *,
        ttl_seconds: int,
        root: Path | str = DEFAULT_CACHE_ROOT,
    ) -> None:
        if not namespace:
            raise ValueError("namespace 不能为空")
        if ttl_seconds <= 0:
            raise ValueError(f"ttl_seconds 必须 > 0，实际 {ttl_seconds}")
        self.namespace = namespace
        self.ttl_seconds = ttl_seconds
        self._dir = Path(root) / namespace
        self._dir.mkdir(parents=True, exist_ok=True)

    def _path_for(self, key: str) -> Path:
        return self._dir / f"{_safe_filename(key)}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        """读未过期的缓存；过期 / 不存在 / 解析失败均返回 None."""
        path = self._path_for(key)
        if not path.exists():
            return None
        try:
            with path.open("r", encoding="utf-8") as fh:
                env = json.load(fh)
        except Exception as exc:  # noqa: BLE001
            logger.warning("读 cache 失败 %s: %s", path, exc)
            return None
        try:
            ts = datetime.fromisoformat(str(env.get("_at")))
        except Exception:  # noqa: BLE001
            return None
        ttl = int(env.get("_ttl") or self.ttl_seconds)
        if (time.time() - ts.timestamp()) > ttl:
            return None
        data = env.get("data")
        return data if isinstance(data, dict) else None

    def set(self, key: str, data: dict[str, Any]) -> None:
        """写缓存. ``data`` 必须是 dict."""
        if not isinstance(data, dict):
            raise TypeError("缓存 payload 必须是 dict")
        path = self._path_for(key)
        # 用 local-naive 时间，与 fromisoformat().timestamp() 的本地解释配套
        env = {
            "_at": datetime.now().isoformat(timespec="seconds"),
            "_ttl": self.ttl_seconds,
            "data": data,
        }
        # 临时文件 + rename，避免半写状态被并发读到
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(env, fh, ensure_ascii=False)
        tmp.replace(path)

    def get_or_fetch(
        self,
        key: str,
        fetcher: Callable[[], dict[str, Any]],
    ) -> dict[str, Any]:
        """命中返回缓存；miss 则调 fetcher，写入再返回.

        fetcher 抛异常时缓存不写，异常向上抛（让调用方决定如何降级）.
        若 fetcher 返回 ``{"error": ...}`` 字段，**不写缓存**（不缓存错误状态）.
        """
        hit = self.get(key)
        if hit is not None:
            return hit
        result = fetcher()
        if not isinstance(result, dict):
            raise TypeError("fetcher 必须返回 dict")
        if "error" in result:
            return result
        self.set(key, result)
        return result

    def invalidate(self, key: str) -> None:
        path = self._path_for(key)
        if path.exists():
            path.unlink()

    def clear(self) -> int:
        """清空 namespace 下全部缓存. 返回删除文件数."""
        n = 0
        for p in self._dir.glob("*.json"):
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
        return n


__all__ = ["JSONCache", "DEFAULT_CACHE_ROOT"]
