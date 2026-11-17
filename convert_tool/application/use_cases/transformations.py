from __future__ import annotations

import time
from collections.abc import Sequence

from ..dto import TransformationSnapshot
from .transformation_sources import TransformationSource

__all__ = ["ListTransformationsUseCase", "TransformationSnapshot"]


class ListTransformationsUseCase:
    """5 秒 TTL 缓存；与依赖探测器的刷新窗口保持一致。"""

    def __init__(
        self,
        sources: Sequence[TransformationSource],
        ttl_seconds: float = 5.0,
    ) -> None:
        self._sources = tuple(sources)
        self._ttl = max(0.0, ttl_seconds)
        self._cached: tuple[TransformationSnapshot, ...] | None = None
        self._cached_at = 0.0

    def execute(self) -> tuple[TransformationSnapshot, ...]:
        now = time.monotonic()
        if self._cached is not None and now - self._cached_at < self._ttl:
            return self._cached
        items: list[TransformationSnapshot] = []
        for source in self._sources:
            items.extend(source.transformations())
        self._cached = tuple(sorted(items, key=lambda item: (item.kind, item.identifier)))
        self._cached_at = now
        return self._cached

    def refresh(self) -> tuple[TransformationSnapshot, ...]:
        self._cached = None
        return self.execute()
