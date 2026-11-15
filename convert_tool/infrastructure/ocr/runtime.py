from __future__ import annotations

import threading
import time
from typing import Callable

from convert_tool.domain.ports import OcrEngine
from convert_tool.domain.value_objects import Document, OcrPage, OcrStatus


class RuntimeOcrEngine:
    """带 TTL 缓存的引擎代理：每次读取状态/执行识别时按当前环境重新探测。"""

    def __init__(
        self, factory: Callable[[], OcrEngine], ttl_seconds: float = 5.0
    ) -> None:
        self._factory = factory
        self._ttl = ttl_seconds
        self._checked_at = 0.0
        self._cached: OcrEngine | None = None
        self._lock = threading.Lock()

    def _current(self) -> OcrEngine:
        with self._lock:
            now = time.monotonic()
            if self._cached is None or now - self._checked_at >= self._ttl:
                self._cached = self._factory()
                self._checked_at = now
            return self._cached

    def snapshot(self) -> OcrEngine:
        """为一次业务操作固定引擎实例，避免校验与执行落到不同引擎。"""
        return self._current()

    @property
    def status(self) -> OcrStatus:
        return self._current().status

    def recognize(self, document: Document) -> tuple[OcrPage, ...]:
        return self._current().recognize(document)

    def refresh(self) -> None:
        with self._lock:
            self._cached = None
