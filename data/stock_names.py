"""A 股 ``code → name`` 名册服务.

设计目标：
- **覆盖完整**：用 AKShare ``stock_info_a_code_name()`` 拉沪深全 A 股名册（5500+ 只）
- **离线优先**：落到 ``data/cache/stock_names.json``，24 小时复用，避免每次启动都打外网
- **失败兜底**：AKShare 不可用时返回空 dict，调用方应自行回退到 watchlist 名称
- **零启动代价**：lazy import + 第一次调用才请求

使用::

    from data.stock_names import get_name, get_name_map

    name = get_name("600519")            # → "贵州茅台" 或 ""
    table = get_name_map()               # → {code: name, ...}
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CACHE_FILE = PROJECT_ROOT / "data" / "cache" / "stock_names.json"
CACHE_TTL_SEC = 24 * 3600  # 24h

_lock = threading.Lock()
_mem_cache: dict[str, Any] = {"loaded_at": 0.0, "table": {}}


def _read_disk_cache() -> dict[str, str] | None:
    """读磁盘缓存；过期 / 损坏 / 不存在返回 None."""
    try:
        if not CACHE_FILE.exists():
            return None
        st = CACHE_FILE.stat()
        if time.time() - st.st_mtime > CACHE_TTL_SEC:
            return None
        with CACHE_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        return {str(k): str(v) for k, v in data.items()}
    except (OSError, ValueError) as exc:
        logger.warning("读取 stock_names 缓存失败 %s: %s", CACHE_FILE, exc)
        return None


def _write_disk_cache(table: dict[str, str]) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_FILE.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(table, f, ensure_ascii=False, separators=(",", ":"))
        tmp.replace(CACHE_FILE)
    except OSError as exc:
        logger.warning("写入 stock_names 缓存失败: %s", exc)


def _fetch_from_akshare() -> dict[str, str]:
    """从 AKShare 拉全市场 A 股 code→name 映射；失败返回 {}."""
    try:
        import akshare as ak

        df = ak.stock_info_a_code_name()
    except Exception as exc:  # noqa: BLE001
        logger.warning("AKShare stock_info_a_code_name 失败: %s", exc)
        return {}
    if df is None or df.empty:
        return {}
    out: dict[str, str] = {}
    for _, row in df.iterrows():
        code = str(row.get("code") or "").strip().zfill(6)
        name = str(row.get("name") or "").strip()
        if code and name:
            out[code] = name
    return out


def get_name_map() -> dict[str, str]:
    """获取完整 ``{code: name}`` 映射（带 in-process / 磁盘 / 网络多级缓存）."""
    with _lock:
        # in-process cache 24h 内复用
        if _mem_cache["table"] and (
            time.time() - float(_mem_cache["loaded_at"]) < CACHE_TTL_SEC
        ):
            return _mem_cache["table"]

        # 磁盘 cache
        disk = _read_disk_cache()
        if disk is not None:
            _mem_cache["table"] = disk
            _mem_cache["loaded_at"] = time.time()
            return disk

        # 现拉
        fresh = _fetch_from_akshare()
        if fresh:
            _write_disk_cache(fresh)
            _mem_cache["table"] = fresh
            _mem_cache["loaded_at"] = time.time()
            return fresh

        # 失败：保留旧 in-mem（即使过期），避免反复打 AKShare
        return _mem_cache.get("table", {}) or {}


def get_name(code: str) -> str:
    """单个查询；找不到返回空字符串（调用方自行 fallback）."""
    if not code:
        return ""
    return get_name_map().get(str(code).strip().zfill(6), "")
