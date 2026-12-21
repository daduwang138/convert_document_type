from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TypeVar

from convert_tool.domain.ports import ExecutionGate

T = TypeVar("T")


class DeferredWork:
    def __init__(
        self, executor: GatedTaskExecutor, work: Callable[[], None], *, gated: bool = True
    ) -> None:
        self._executor = executor
        self._work = work
        self._gated = gated
        self._lock = threading.Lock()
        self.state = "pending"

    def __call__(self) -> None:
        with self._lock:
            if self.state != "pending":
                return
            self.state = "running"
        self._executor._execute(self, self._work)

    def cancel(self) -> bool:
        with self._lock:
            if self.state != "pending":
                return False
            self.state = "cancelled"
        self._executor._drop(self)
        return True


class GatedTaskExecutor:
    def __init__(self, gate: ExecutionGate) -> None:
        self._gate = gate
        self._condition = threading.Condition()
        self._pending: set[DeferredWork] = set()
        self._running = 0

    @property
    def active(self) -> int:
        with self._condition:
            return len(self._pending) + self._running

    @property
    def pending(self) -> int:
        with self._condition:
            return len(self._pending)

    @property
    def running(self) -> int:
        with self._condition:
            return self._running

    def _notify_if_idle(self) -> None:
        if not self._pending and self._running == 0:
            self._condition.notify_all()

    def run(self, work: Callable[[], T]) -> T:
        with self._condition:
            self._running += 1
        acquired = False
        try:
            self._gate.acquire()
            acquired = True
            return work()
        finally:
            if acquired:
                self._gate.release()
            with self._condition:
                self._running -= 1
                self._notify_if_idle()

    def deferred(self, work: Callable[[], None], *, gated: bool = True) -> DeferredWork:
        """登记一个排队单元。

        ``gated=True``（默认）：执行期间整段持有闸门，适合单任务单元。
        ``gated=False``：单元本身不占闸门，由 ``work`` 内部的每个任务通过
        ``run()`` 各自申请槽位；适合「一批多任务」，这样批内空闲槽位可以
        被同批或其它批的任务使用，而不是整批独占一个槽位串行执行。
        """
        task = DeferredWork(self, work, gated=gated)
        with self._condition:
            self._pending.add(task)
        return task

    def _execute(self, task: DeferredWork, work: Callable[[], None]) -> None:
        with self._condition:
            self._pending.discard(task)
            self._running += 1
        acquired = False
        try:
            if task._gated:
                self._gate.acquire()
                acquired = True
            work()
        finally:
            if acquired:
                self._gate.release()
            with self._condition:
                self._running -= 1
                self._notify_if_idle()

    def _drop(self, task: DeferredWork) -> None:
        with self._condition:
            self._pending.discard(task)
            self._notify_if_idle()

    def abandon_pending(self) -> int:
        with self._condition:
            tasks = list(self._pending)
        return sum(1 for task in tasks if task.cancel())

    def drain(self, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            while self._pending or self._running:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True
