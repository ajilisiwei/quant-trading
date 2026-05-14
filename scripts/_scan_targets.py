"""扫描目标解析（Sprint 17）— 把"自选 × 全策略"统一成订阅驱动.

两个 scanner（``daily_signal_scan`` / ``intraday_signal_scan``）共用此 helper，
保证它们的"扫哪些 (code, strategy)"逻辑一致.

决策规则
~~~~~~~~

1. 订阅表为空（``signal_subscription_store.SubscriptionStore.count() == 0``）
   → fallback 到老逻辑：``自选列表 × 全部默认策略``
2. 订阅表非空 → 严格按订阅扫描，没在订阅表里的 (code, strategy) 不扫
3. 订阅 ``kind`` 为 ``both`` 时同时匹配 EOD 和 Intraday；为单一值时只匹配对应的扫描.

返回值是一个 ``[ScanTarget(code, name, strategy_ids), ...]`` 列表。
具体策略对象（DSL/backtrader 类）由调用方按 ``strategy_ids`` 自行加载。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Literal

logger = logging.getLogger(__name__)

ScanKind = Literal["eod", "intraday"]


@dataclass(frozen=True)
class ScanTarget:
    code: str
    name: str
    strategy_ids: tuple[str, ...]


@dataclass(frozen=True)
class ScanPlan:
    """一次扫描的完整计划."""

    targets: tuple[ScanTarget, ...]
    mode: Literal["fallback", "subscription"]
    total_pairs: int  # sum(len(strategy_ids) for t in targets)

    def is_empty(self) -> bool:
        return len(self.targets) == 0


def resolve_scan_targets(
    *,
    kind: ScanKind,
    fallback_strategy_ids: list[str] | tuple[str, ...] = (),
) -> ScanPlan:
    """解析本次扫描应处理哪些 ``(code, [strategies])`` 对.

    :param kind: 当前扫描类型.
    :param fallback_strategy_ids: 表为空时使用的默认策略集（调用方按 kind 自定）.
        EOD 一般传 ``REGISTERED_STRATEGIES + promoted DSL``；
        Intraday 一般只传 ``promoted DSL``.
    :returns: :class:`ScanPlan`，调用方按 ``targets`` 顺序逐个扫描.
    """
    from data.signal_subscription_store import get_default_store

    store = get_default_store()

    if store.count() == 0:
        # fallback：自选 × fallback_strategy_ids
        targets = _resolve_fallback(fallback_strategy_ids)
        plan = ScanPlan(
            targets=tuple(targets),
            mode="fallback",
            total_pairs=sum(len(t.strategy_ids) for t in targets),
        )
        logger.info(
            "[scan-target] mode=fallback targets=%d pairs=%d (订阅表为空)",
            len(targets), plan.total_pairs,
        )
        return plan

    # 严格订阅模式
    targets = _resolve_subscription(kind=kind)
    plan = ScanPlan(
        targets=tuple(targets),
        mode="subscription",
        total_pairs=sum(len(t.strategy_ids) for t in targets),
    )
    logger.info(
        "[scan-target] mode=subscription kind=%s targets=%d pairs=%d",
        kind, len(targets), plan.total_pairs,
    )
    return plan


def _get_strategy_applicable_codes(strategy_id: str) -> list[str] | None:
    """查 strategy 的 applicable_codes; None = 无限制（静态策略 / DSL 没限定）.

    - 静态策略（``sma_cross`` 等）→ ``None``（应用到全 watchlist）
    - DSL 策略（``dsl_xx``）→ 从 ``nl_strategies.dsl`` 读 ``applicable_codes``
    """
    if not strategy_id.startswith("dsl_"):
        return None
    try:
        from llm.strategy.store import get_strategy_store
        from strategies.dsl.spec import validate_dsl_payload

        store = get_strategy_store()
        for s in store.list(latest_per_name=True):
            if s.runtime_id() != strategy_id:
                continue
            try:
                dsl = validate_dsl_payload(s.dsl)
                codes = list(dsl.applicable_codes or [])
                return codes if codes else None
            except Exception:  # noqa: BLE001
                return None
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("查 applicable_codes(%s) 失败: %s", strategy_id, exc)
        return None


def _resolve_fallback(
    fallback_strategy_ids: list[str] | tuple[str, ...],
) -> list[ScanTarget]:
    """fallback 模式：按 strategy.applicable_codes 过滤 watchlist × strategies.

    - applicable_codes=None（静态策略）→ 该策略应用到全 watchlist
    - applicable_codes=[…]（DSL 限定）→ 仅 watchlist 内交集的 code 评估

    避免「dsl_58 限定 601866」却被加到 002245 上误命中，再因 strategy_id
    路由把 002245 买进 601866 账户的脏数据问题。
    """
    from data.watchlist_store import get_default_store as get_wl_store

    items = get_wl_store().list_all()
    sids = tuple(fallback_strategy_ids)
    if not sids or not items:
        return []

    # 先一次性查每个 strategy 的 applicable_codes（None = 不限）
    applicable_by_sid: dict[str, set[str] | None] = {}
    for sid in sids:
        codes = _get_strategy_applicable_codes(sid)
        applicable_by_sid[sid] = set(codes) if codes else None

    targets: list[ScanTarget] = []
    for it in items:
        code = str(it["code"])
        matched_sids = tuple(
            sid for sid in sids
            if applicable_by_sid[sid] is None or code in applicable_by_sid[sid]
        )
        if not matched_sids:
            continue
        targets.append(
            ScanTarget(
                code=code,
                name=str(it.get("name") or ""),
                strategy_ids=matched_sids,
            )
        )
    return targets


def _resolve_subscription(*, kind: ScanKind) -> list[ScanTarget]:
    from data.signal_subscription_store import get_default_store
    from data.watchlist_store import get_default_store as get_wl_store

    subs = get_default_store().resolve_active(scan_kind=kind)
    if not subs:
        return []

    # 反查名称（自选列表里有名字就用，没有就空）
    name_by_code: dict[str, str] = {}
    try:
        for it in get_wl_store().list_all():
            name_by_code[str(it["code"])] = str(it.get("name") or "")
    except Exception:  # noqa: BLE001
        pass

    by_code: dict[str, list[str]] = {}
    seen: dict[str, set[str]] = {}
    for s in subs:
        bucket = by_code.setdefault(s.code, [])
        seen_set = seen.setdefault(s.code, set())
        if s.strategy_id in seen_set:
            continue
        seen_set.add(s.strategy_id)
        bucket.append(s.strategy_id)

    return [
        ScanTarget(
            code=code,
            name=name_by_code.get(code, ""),
            strategy_ids=tuple(sids),
        )
        for code, sids in by_code.items()
    ]


__all__ = [
    "ScanKind",
    "ScanTarget",
    "ScanPlan",
    "resolve_scan_targets",
]
