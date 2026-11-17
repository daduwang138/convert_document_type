from __future__ import annotations

import time
from collections.abc import Sequence

from convert_tool.domain.ports import DocumentUnderstandingProvider

from ..dto import TransformationSnapshot
from .ocr import ListOcrStatusUseCase
from .operations import ListOperationsUseCase
from .queries import ListCapabilitiesUseCase
from .transformation_sources import compose_transformations

__all__ = ["ListTransformationsUseCase", "TransformationSnapshot"]


class ListTransformationsUseCase:
    """聚合四类能力，5 秒 TTL 缓存；与依赖探测器的刷新窗口保持一致。"""

    def __init__(
        self,
        capabilities: ListCapabilitiesUseCase,
        operations: ListOperationsUseCase,
        ocr_status: ListOcrStatusUseCase,
        providers: Sequence[DocumentUnderstandingProvider],
        ttl_seconds: float = 5.0,
    ) -> None:
        self._capabilities = capabilities
        self._operations = operations
        self._ocr_status = ocr_status
        self._providers = tuple(providers)
        self._ttl = max(0.0, ttl_seconds)
        self._cached: tuple[TransformationSnapshot, ...] | None = None
        self._cached_at = 0.0

    def execute(self) -> tuple[TransformationSnapshot, ...]:
        now = time.monotonic()
        if self._cached is not None and now - self._cached_at < self._ttl:
            return self._cached
        items = compose_transformations(
            self._capabilities.execute(),
            self._operations.execute(),
            self._ocr_status.execute(),
            self._providers,
        )
        self._cached = tuple(sorted(items, key=lambda item: (item.kind, item.identifier)))
        self._cached_at = now
        return self._cached

    def refresh(self) -> tuple[TransformationSnapshot, ...]:
        self._cached = None
        return self.execute()
