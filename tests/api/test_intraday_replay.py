"""tests/api/test_intraday_replay.py — 盘中分钟级回放 API 集成测试."""

from __future__ import annotations

import time
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def _wait_done(client: TestClient, headers: dict, task_id: str, timeout: float = 8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/replay/{task_id}", headers=headers)
        body = resp.json()
        status = body.get("data", {}).get("status")
        if status in ("succeeded", "failed", "cancelled"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"intraday replay task {task_id} 未在 {timeout}s 内结束")


def _patched_session_factory():
    """快速 IntradayReplaySession，不真打 ParquetFeed 也不 set_clock."""

    class FakeReport:
        def to_dict(self) -> dict[str, Any]:
            return {
                "config": {
                    "target_date": "2026-04-30",
                    "granularity": "5min",
                    "speed": "instant",
                    "subscriptions": [
                        {"code": "600506", "strategy_id": "dsl_5"}
                    ],
                    "push": True,
                },
                "total_bars": 2,
                "bars": [
                    {
                        "bar_time": "2026-04-30T09:35:00",
                        "bars_loaded": 100,
                        "triggered_passed": 0,
                        "triggered_blocked": 0,
                        "skipped_warmup": 0,
                        "skipped_no_data": 0,
                        "failed": 0,
                        "signals": [],
                    },
                    {
                        "bar_time": "2026-04-30T09:40:00",
                        "bars_loaded": 101,
                        "triggered_passed": 1,
                        "triggered_blocked": 0,
                        "skipped_warmup": 0,
                        "skipped_no_data": 0,
                        "failed": 0,
                        "signals": [
                            {
                                "code": "600506",
                                "side": "BUY",
                                "price": 22.5,
                                "strategy": "dsl_5",
                                "reason": "test",
                                "blocked": False,
                            }
                        ],
                    },
                ],
                "total_passed": 1,
                "total_blocked": 0,
                "total_failed": 0,
                "sandbox_messages": 1,
                "elapsed_seconds": 0.01,
            }

    class FakeSession:
        def __init__(self, config, progress_cb=None):
            self.config = config
            self.cb = progress_cb

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def run(self):
            report = FakeReport()
            if self.cb:
                self.cb("bar", {"bar_time": "2026-04-30T09:35:00",
                                 "triggered_passed": 0})
                self.cb("bar", {"bar_time": "2026-04-30T09:40:00",
                                 "triggered_passed": 1})
                self.cb("done", {"summary": report.to_dict()})
            return report

    return FakeSession


@pytest.fixture
def patched_intraday(monkeypatch: pytest.MonkeyPatch):
    fake = _patched_session_factory()
    monkeypatch.setattr(
        "replay.intraday_runner.IntradayReplaySession", fake
    )
    monkeypatch.setattr(
        "api.routers.replay.IntradayReplaySession",
        fake,
        raising=False,
    )
    # 确保 global slot 在每个测试开始时是空的
    from replay.intraday_runner import _GLOBAL_LOCK

    if _GLOBAL_LOCK.locked():
        _GLOBAL_LOCK.release()
    yield
    if _GLOBAL_LOCK.locked():
        _GLOBAL_LOCK.release()


def _body() -> dict:
    return {
        "target_date": "2026-04-30",
        "granularity": "5min",
        "speed": "instant",
        "subscriptions": [
            {"code": "600506", "strategy_id": "dsl_5"},
        ],
        "push": True,
    }


def test_intraday_replay_returns_task_id(
    client: TestClient, auth_headers: dict, patched_intraday
) -> None:
    resp = client.post(
        "/api/replay/intraday", json=_body(), headers=auth_headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    data = body["data"]
    assert "task_id" in data
    assert data["kind"] == "intraday-replay"


def test_intraday_replay_status_then_report(
    client: TestClient, auth_headers: dict, patched_intraday
) -> None:
    # 启动
    resp = client.post(
        "/api/replay/intraday", json=_body(), headers=auth_headers
    )
    task_id = resp.json()["data"]["task_id"]

    # 等待完成
    final = _wait_done(client, auth_headers, task_id)
    assert final["data"]["status"] == "succeeded"

    # 拉报告
    rpt = client.get(
        f"/api/replay/intraday/{task_id}/report", headers=auth_headers
    )
    assert rpt.status_code == 200
    payload = rpt.json()["data"]
    assert payload["status"] == "succeeded"
    assert payload["report"]["total_bars"] == 2
    assert payload["report"]["total_passed"] == 1


def test_intraday_replay_validates_speed(
    client: TestClient, auth_headers: dict, patched_intraday
) -> None:
    body = _body()
    body["speed"] = "10000x"
    resp = client.post(
        "/api/replay/intraday", json=body, headers=auth_headers
    )
    assert resp.status_code == 400


def test_intraday_replay_requires_subscriptions(
    client: TestClient, auth_headers: dict, patched_intraday
) -> None:
    body = _body()
    body["subscriptions"] = []
    resp = client.post(
        "/api/replay/intraday", json=body, headers=auth_headers
    )
    assert resp.status_code == 400


def test_intraday_replay_global_lock_blocks_second(
    client: TestClient, auth_headers: dict
) -> None:
    """单任务锁：一次只允许一个回放."""
    from replay.intraday_runner import _GLOBAL_LOCK

    # 手动持锁模拟"已有任务运行"
    assert _GLOBAL_LOCK.acquire(blocking=False)
    try:
        resp = client.post(
            "/api/replay/intraday", json=_body(), headers=auth_headers
        )
        # 409 CONFLICT
        assert resp.status_code == 409
    finally:
        _GLOBAL_LOCK.release()


def test_intraday_replay_session_restores_global_singletons(tmp_path) -> None:
    """回放结束必须还原所有被替换的全局单例，否则生产 API
    访问已删的临时 db 会 OperationalError.
    """
    from datetime import date

    from broker import accounts as accounts_mod
    from data import (
        feed as feed_mod,
        signal_subscription_store as sub_mod,
        watchlist_store as wl_mod,
    )
    from data.granularity import Granularity
    from signals import store as sig_store_mod

    from replay.intraday_runner import (
        IntradayReplayConfig,
        IntradayReplaySession,
        SubscriptionPair,
    )

    before = {
        "feed": feed_mod._DEFAULT,
        "wl": wl_mod._DEFAULT,
        "sub": sub_mod._DEFAULT,
        "sig": sig_store_mod._DEFAULT,
        "accounts": accounts_mod._DEFAULT,
    }

    cfg = IntradayReplayConfig(
        target_date=date(2026, 4, 30),
        granularity=Granularity.MIN_5,
        speed="instant",
        subscriptions=(SubscriptionPair(code="600506", strategy_id="dsl_5"),),
        push=False,
    )
    with IntradayReplaySession(cfg) as sess:
        sess.run()

    # close() 后所有单例必须 is 同一对象（不是被新的实例覆盖了）
    assert feed_mod._DEFAULT is before["feed"], "ParquetFeed 单例未还原"
    assert wl_mod._DEFAULT is before["wl"], "WatchlistStore 单例未还原"
    assert sub_mod._DEFAULT is before["sub"], "SubscriptionStore 单例未还原"
    assert sig_store_mod._DEFAULT is before["sig"], "SignalStore 单例未还原"
    assert accounts_mod._DEFAULT is before["accounts"], (
        "AccountManager 单例未还原"
    )
