from __future__ import annotations

import threading
import time
from typing import Callable, TypeVar

from convert_tool.domain.ports import ExecutionGate

T = TypeVar("T")


class GatedTaskExecutor:
    def __init__(self, gate: ExecutionGate) -> None:
        self._gate = gate
        self._condition = threading.Condition()
        self._active = 0

    @property
    def active(self) -> int:
        with self._condition:
            return self._active

    def _begin(self) -> None:
        with self._condition:
            self._active += 1

    def _end(self) -> None:
        with self._condition:
            self._active -= 1
            if self._active == 0:
                self._condition.notify_all()

    def run(self, work: Callable[[], T]) -> T:
        self._begin()
        self._gate.acquire()
        try:
            return work()
        finally:
            self._gate.release()
            self._end()

    def deferred(self, work: Callable[[], None]) -> Callable[[], None]:
        self._begin()

        def wrapper() -> None:
            self._gate.acquire()
            try:
                work()
            finally:
                self._gate.release()
                self._end()

        return wrapper

    def drain(self, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            while self._active:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True
