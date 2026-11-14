from __future__ import annotations

import logging
import threading
from typing import Callable

from convert_tool.domain.ports import BlobCleaner

logger = logging.getLogger(__name__)


class StorageJanitor:
    def __init__(
        self,
        storage: BlobCleaner,
        ttl_seconds: float,
        interval_seconds: float,
        protected_ids: Callable[[], set[str]],
    ) -> None:
        self._storage = storage
        self._ttl = max(1.0, ttl_seconds)
        self._interval = max(0.1, interval_seconds)
        self._protected = protected_ids
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="storage-janitor", daemon=True
        )
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._storage.purge_stale(self._ttl, self._protected())
            except Exception:
                logger.exception("定时清理存储失败")

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
