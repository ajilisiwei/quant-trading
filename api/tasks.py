"""进程内异步任务表 + SSE 进度桥.

设计要点（保持轻量）：
- 单进程，多线程：每个任务跑在 ``threading.Thread`` 里。
- 进度通过 ``queue.Queue`` 推送，SSE handler 端 pull。
- 任务终态保留 30 分钟，超时被惰性清理。
- 不依赖 Celery / Redis / asyncio queue —— 适合本机量化场景。

使用::

    task_id = REGISTRY.submit(
        kind="signals.scan",
        target=lambda update: _do_scan(update),
    )
    # update 形如 update("progress", {"current": i, "total": N})
    # 或 update("done", {"result": ...})

    for ev in REGISTRY.subscribe(task_id):  # 阻塞迭代器，超时自动结束
        yield f"data: {json.dumps(ev)}\\n\\n"
"""

from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterator, Literal

logger = logging.getLogger(__name__)

TaskStatus = Literal["pending", "running", "succeeded", "failed", "cancelled"]


@dataclass
class TaskEvent:
    """SSE 单条事件载荷。"""

    type: str  # progress / log / done / error / status
    data: dict[str, Any] = field(default_factory=dict)
    ts: str = field(
        default_factory=lambda: datetime.now().isoformat(timespec="seconds")
    )

    def as_payload(self) -> dict[str, Any]:
        return {"type": self.type, "data": self.data, "ts": self.ts}


@dataclass
class Task:
    """任务记录。状态机:: pending → running → (succeeded | failed | cancelled)."""

    id: str
    kind: str
    status: TaskStatus = "pending"
    started_at: str | None = None
    ended_at: str | None = None
    progress: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    error: str | None = None
    queue: "queue.Queue[TaskEvent | None]" = field(default_factory=queue.Queue)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "progress": self.progress,
            "result": self.result,
            "error": self.error,
        }


class TaskRegistry:
    """进程级任务表（线程安全）.

    任务结束后保留 ``retention`` 秒供前端拉取最终状态，超时被惰性 GC。
    """

    def __init__(self, retention: float = 1800.0) -> None:
        self._lock = threading.RLock()
        self._tasks: dict[str, Task] = {}
        self._retired_at: dict[str, float] = {}  # task_id -> wallclock when 终态写入
        self._retention = retention

    # -------------------- public -------------------- #
    def submit(
        self,
        kind: str,
        target: Callable[[Callable[[str, dict[str, Any]], None]], Any],
        *,
        task_id: str | None = None,
    ) -> str:
        """提交任务。``target`` 接一个 ``update(type, data)`` 回调，返回最终 result。

        :param task_id: 可选。**外部预生成**的 id —— 调用方需要在 target 闭包里
            提前知道 id（比如要把它传给会落盘的子组件，例如 ReplaySession）时，
            自己 ``uuid.uuid4().hex[:12]`` 一个 id 传进来。

        被吞下的异常会写入任务 error 字段，状态置 ``failed``。
        """
        self._gc()
        if task_id is None:
            task_id = uuid.uuid4().hex[:12]
        task = Task(id=task_id, kind=kind)
        with self._lock:
            self._tasks[task_id] = task

        def _runner() -> None:
            with self._lock:
                task.status = "running"
                task.started_at = datetime.now().isoformat(timespec="seconds")
            self._emit(task, TaskEvent(type="status", data={"status": "running"}))

            def update(ev_type: str, ev_data: dict[str, Any]) -> None:
                if ev_type == "progress":
                    with self._lock:
                        task.progress = dict(ev_data)
                self._emit(task, TaskEvent(type=ev_type, data=ev_data))

            try:
                result = target(update)
                with self._lock:
                    task.status = "succeeded"
                    task.result = result
                self._emit(
                    task,
                    TaskEvent(
                        type="done",
                        data={"status": "succeeded", "result": result},
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("task %s 失败", task_id)
                with self._lock:
                    task.status = "failed"
                    task.error = str(exc)
                self._emit(
                    task,
                    TaskEvent(
                        type="error",
                        data={"status": "failed", "error": str(exc)},
                    ),
                )
            finally:
                with self._lock:
                    task.ended_at = datetime.now().isoformat(timespec="seconds")
                    self._retired_at[task_id] = time.monotonic()
                # 哨兵 None 让 subscribe 退出循环
                task.queue.put(None)

        threading.Thread(
            target=_runner, name=f"task-{kind}-{task_id}", daemon=True
        ).start()
        return task_id

    def get(self, task_id: str) -> Task | None:
        with self._lock:
            return self._tasks.get(task_id)

    def subscribe(
        self, task_id: str, timeout: float = 60.0
    ) -> Iterator[dict[str, Any]]:
        """阻塞迭代任务事件流，包含一条初始 status 快照.

        每个事件返回 ``{type, data, ts}``。
        - 任务已终态时只发一条 ``done`` / ``error`` 然后结束。
        - ``timeout`` 是单次 ``queue.get`` 的等待时间（保证连接不会永远挂住）。
        """
        task = self.get(task_id)
        if task is None:
            yield TaskEvent(
                type="error",
                data={"status": "not_found", "error": f"task {task_id} 不存在"},
            ).as_payload()
            return
        # 立即发一条快照
        yield TaskEvent(
            type="status",
            data={"status": task.status, "progress": task.progress},
        ).as_payload()
        if task.status in ("succeeded", "failed", "cancelled"):
            yield TaskEvent(
                type="done",
                data={
                    "status": task.status,
                    "result": task.result,
                    "error": task.error,
                },
            ).as_payload()
            return
        while True:
            try:
                ev = task.queue.get(timeout=timeout)
            except queue.Empty:
                # 周期心跳 keep-alive
                yield TaskEvent(type="ping", data={}).as_payload()
                continue
            if ev is None:
                return
            yield ev.as_payload()
            if ev.type in ("done", "error"):
                return

    def list(self, kind: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            items = sorted(
                self._tasks.values(),
                key=lambda t: t.started_at or t.id,
                reverse=True,
            )
        if kind:
            items = [t for t in items if t.kind == kind]
        return [t.as_dict() for t in items[:limit]]

    # -------------------- internal -------------------- #
    def _emit(self, task: Task, ev: TaskEvent) -> None:
        task.queue.put(ev)

    def _gc(self) -> None:
        cutoff = time.monotonic() - self._retention
        with self._lock:
            stale = [
                tid for tid, t in self._retired_at.items() if t < cutoff
            ]
            for tid in stale:
                self._tasks.pop(tid, None)
                self._retired_at.pop(tid, None)


# 进程级单例
REGISTRY = TaskRegistry()
