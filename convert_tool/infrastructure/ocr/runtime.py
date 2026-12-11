from __future__ import annotations

import threading
import time
from collections.abc import Callable

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.ports import OcrEngine
from convert_tool.domain.value_objects import Document, OcrLine, OcrPage, OcrStatus


class RuntimeOcrEngine:
    """带 TTL 缓存的引擎代理：探测在锁外单飞执行，避免阻塞并发请求。"""

    def __init__(self, factory: Callable[[], OcrEngine], ttl_seconds: float = 5.0) -> None:
        self._factory = factory
        self._ttl = ttl_seconds
        self._checked_at = 0.0
        self._cached: OcrEngine | None = None
        self._lock = threading.Lock()
        self._building: threading.Event | None = None
        self._build_error: BaseException | None = None

    def _current(self) -> OcrEngine:
        now = time.monotonic()
        with self._lock:
            if self._cached is not None and now - self._checked_at < self._ttl:
                return self._cached
            if self._building is not None:
                event, owner = self._building, False
            else:
                event, owner = threading.Event(), True
                self._building = event

        if not owner:
            event.wait(timeout=30.0)
            with self._lock:
                if self._cached is not None:
                    return self._cached
                if self._build_error is not None:
                    raise self._build_error
                if self._building is event:
                    # owner 超时仍未完成：重新竞争单飞，而不是各自建引擎。
                    return self._current()
            return self._current()

        try:
            engine = self._factory()
        except BaseException as error:
            with self._lock:
                self._build_error = error
                self._building = None
                event.set()
            raise
        with self._lock:
            self._cached = engine
            self._checked_at = time.monotonic()
            self._build_error = None
            self._building = None
            event.set()
        return engine

    def snapshot(self) -> OcrEngine:
        """为一次业务操作固定引擎实例，避免校验与执行落到不同引擎。"""
        return self._current()

    @property
    def status(self) -> OcrStatus:
        return self._current().status

    def recognize(
        self,
        document: Document,
        on_page: Callable[[int, int], None] | None = None,
    ) -> tuple[OcrPage, ...]:
        engine = self._current()
        if on_page is None:
            return engine.recognize(document)
        # 底层引擎可能仍是旧签名（不支持页级进度回调），按签名探测后降级调用。
        from convert_tool.domain.compat import accepts_keyword

        if accepts_keyword(engine.recognize, "on_page"):
            return engine.recognize(document, on_page=on_page)
        return engine.recognize(document)

    def recognize_image_boxes(self, image: bytes) -> tuple[OcrLine, ...]:
        method = getattr(self._current(), "recognize_image_boxes", None)
        if method is None:
            raise ConversionError("当前 OCR 引擎不支持表格图片识别")
        return method(image)

    def refresh(self) -> None:
        with self._lock:
            self._cached = None
            self._build_error = None
