from __future__ import annotations

import threading
import time


class CircuitBreaker:
    """连续 N 次失败后短路一段时间，避免对抖动的上游持续重试。"""

    def __init__(self, threshold: int = 5, cooldown_seconds: float = 30.0) -> None:
        self._threshold = max(1, threshold)
        self._cooldown = max(0.0, cooldown_seconds)
        self._failures = 0
        self._opened_until = 0.0
        self._lock = threading.Lock()

    @property
    def open(self) -> bool:
        with self._lock:
            return time.monotonic() < self._opened_until

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_until = 0.0

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self._threshold:
                self._opened_until = time.monotonic() + self._cooldown
                self._failures = 0
