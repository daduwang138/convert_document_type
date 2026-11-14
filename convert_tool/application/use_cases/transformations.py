from __future__ import annotations

from typing import Sequence

from .transformation_sources import TransformationSnapshot, TransformationSource

__all__ = ["ListTransformationsUseCase", "TransformationSnapshot"]


class ListTransformationsUseCase:
    def __init__(self, sources: Sequence[TransformationSource]) -> None:
        self._sources = tuple(sources)

    def execute(self) -> tuple[TransformationSnapshot, ...]:
        items: list[TransformationSnapshot] = []
        for source in self._sources:
            items.extend(source.transformations())
        return tuple(sorted(items, key=lambda item: (item.kind, item.identifier)))
