"""``/api/market/sectors`` —— 板块资金流（行情 / 历史 / 轮动）.

端点：

- ``GET  /api/market/sectors/hot``                   行业 / 概念 当前榜单（窗口可选）
- ``POST /api/market/sectors/snapshot``              手动触发快照入库（cron 也调它）
- ``GET  /api/market/sectors/{name}/history``        单板块快照历史（折线用）
- ``GET  /api/market/sectors/rotation``              轮动雷达：rank 变化最大的板块

数据源：``data.news_fetcher.fetch_sector_flow_rank``（带 5min JSONCache）.
存储：``llm.session.store::sector_flow_snapshots``.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query

from api.auth import require_token
from api.envelope import Envelope, success
from api.errors import APIError, Code

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/market/sectors",
    tags=["sectors"],
    dependencies=[Depends(require_token)],
)


_VALID_KIND = {"industry", "concept"}
_VALID_WINDOW = {"today", "5d", "10d"}


@router.get(
    "/hot",
    response_model=Envelope,
    summary="板块资金流排行（行业 / 概念 × 今日 / 5日 / 10日）",
)
def hot_sectors(
    kind: str = Query("industry", description="industry / concept"),
    window: str = Query("today", description="today / 5d / 10d"),
    top: int = Query(30, ge=5, le=100),
) -> Envelope:
    """当前榜单 —— 与 LLM tool 共享 ``JSONCache("sector_flow_rank", 5min)``."""
    if kind not in _VALID_KIND:
        raise APIError("kind 仅支持 industry / concept", code=Code.INVALID_INPUT)
    if window not in _VALID_WINDOW:
        raise APIError("window 仅支持 today / 5d / 10d", code=Code.INVALID_INPUT)

    from data import news_fetcher
    from data.cache import JSONCache

    # 仅缓存非降级数据：东财一恢复立即切回；东财挂的时候每次请求都现拉
    # Sina（响应快，无需缓存）。
    cache = JSONCache("sector_flow_rank", ttl_seconds=5 * 60)
    cache_key = f"{kind}__{window}__{top}"
    hit = cache.get(cache_key)
    if hit is not None and not hit.get("degraded"):
        return success(hit)
    try:
        data = news_fetcher.fetch_sector_flow_rank(
            kind=kind, window=window, top=top,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("hot_sectors failed kind=%s window=%s", kind, window)
        raise APIError(f"AKShare 调用失败: {exc!s}", code=Code.TASK_FAILED) from exc
    # 只在非降级 + 有数据时写缓存，避免脏数据驻留
    if not data.get("degraded") and data.get("items"):
        cache.set(cache_key, data)
    return success(data)


@router.post(
    "/snapshot",
    response_model=Envelope,
    summary="入库板块资金流快照（手动或 cron）",
)
def snapshot_sectors(
    kinds: str = Query("industry,concept", description="逗号分隔: industry,concept"),
    windows: str = Query("today,5d,10d", description="逗号分隔"),
    top: int = Query(80, ge=10, le=100),
) -> Envelope:
    """同步拉取 + 落 ``sector_flow_snapshots``. ``snapshot_date`` = 今天.

    一次跑 (kinds × windows) 组合，例如默认 2 × 3 = 6 次 AKShare 请求；
    同 (date, kind, window, name) 已存在的覆盖。
    """
    kind_list = [k.strip() for k in kinds.split(",") if k.strip()]
    win_list = [w.strip() for w in windows.split(",") if w.strip()]
    if not kind_list or any(k not in _VALID_KIND for k in kind_list):
        raise APIError("非法 kinds", code=Code.INVALID_INPUT)
    if not win_list or any(w not in _VALID_WINDOW for w in win_list):
        raise APIError("非法 windows", code=Code.INVALID_INPUT)

    from data import news_fetcher
    from llm.session import get_session_store

    store = get_session_store()
    today = datetime.now().strftime("%Y-%m-%d")
    results: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    total_rows = 0
    for kind in kind_list:
        for window in win_list:
            try:
                payload = news_fetcher.fetch_sector_flow_rank(
                    kind=kind, window=window, top=top,
                )
                # 降级数据不入库（Sina 没主力净流入，会污染折线）
                if payload.get("degraded"):
                    skipped.append({
                        "kind": kind, "window": window,
                        "source": payload.get("source"),
                        "reason": payload.get("error") or "degraded source",
                    })
                    continue
                items = payload.get("items") or []
                n = store.save_sector_snapshots(
                    snapshot_date=today, kind=kind, window=window,
                    as_of=str(payload.get("as_of", "")),
                    items=items,
                    source=str(payload.get("source", "east_money")),
                )
                total_rows += n
                results.append({
                    "kind": kind, "window": window,
                    "rows": n,
                    "source": payload.get("source"),
                    "as_of": payload.get("as_of"),
                })
            except Exception as exc:  # noqa: BLE001
                logger.exception("snapshot %s/%s failed", kind, window)
                errors.append({"kind": kind, "window": window, "error": str(exc)[:200]})
    return success({
        "snapshot_date": today,
        "total_rows": total_rows,
        "results": results,
        "skipped": skipped,
        "errors": errors,
    })


@router.get(
    "/rotation",
    response_model=Envelope,
    summary="轮动雷达：rank 变化最大的板块",
)
def rotation(
    kind: str = Query("industry"),
    window: str = Query("today"),
    baseline_days_ago: int = Query(5, ge=1, le=30),
    top: int = Query(10, ge=3, le=30),
) -> Envelope:
    if kind not in _VALID_KIND:
        raise APIError("kind 仅支持 industry / concept", code=Code.INVALID_INPUT)
    if window not in _VALID_WINDOW:
        raise APIError("window 仅支持 today / 5d / 10d", code=Code.INVALID_INPUT)
    from llm.session import get_session_store

    data = get_session_store().list_sector_rotation(
        kind=kind, window=window,
        baseline_days_ago=baseline_days_ago, top=top,
    )
    return success(data)


@router.get(
    "/{name}/history",
    response_model=Envelope,
    summary="单板块快照历史（折线用）",
)
def sector_history(
    name: str,
    kind: str = Query("industry"),
    window: str = Query("today"),
    days: int = Query(30, ge=1, le=180),
) -> Envelope:
    if kind not in _VALID_KIND:
        raise APIError("kind 仅支持 industry / concept", code=Code.INVALID_INPUT)
    if window not in _VALID_WINDOW:
        raise APIError("window 仅支持 today / 5d / 10d", code=Code.INVALID_INPUT)
    name = name.strip()
    if not name:
        raise APIError("name 不能为空", code=Code.INVALID_INPUT)
    from llm.session import get_session_store

    items = get_session_store().list_sector_history(
        name=name, kind=kind, window=window, days=days,
    )
    return success({
        "name": name, "kind": kind, "window": window,
        "items": items, "total": len(items),
    })
