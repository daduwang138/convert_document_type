from __future__ import annotations

from dataclasses import dataclass

from .operations import ListOperationsUseCase
from .queries import ListCapabilitiesUseCase


@dataclass(frozen=True)
class TransformationSnapshot:
    kind: str
    source: str
    target: str
    identifier: str
    label: str
    quality: str
    available: bool
    reason: str
    min_files: int
    max_files: int | None = None


class ListTransformationsUseCase:
    def __init__(
        self,
        conversions: ListCapabilitiesUseCase,
        operations: ListOperationsUseCase,
    ) -> None:
        self._conversions = conversions
        self._operations = operations

    def execute(self) -> tuple[TransformationSnapshot, ...]:
        items: list[TransformationSnapshot] = []
        for capability in self._conversions.execute():
            items.append(
                TransformationSnapshot(
                    kind="conversion",
                    source=capability.source,
                    target=capability.target,
                    identifier=f"{capability.source}->{capability.target}",
                    label=capability.label,
                    quality=capability.quality,
                    available=capability.available,
                    reason=capability.reason,
                    min_files=1,
                )
            )
        for operation in self._operations.execute():
            items.append(
                TransformationSnapshot(
                    kind="operation",
                    source="",
                    target=operation.result_format,
                    identifier=operation.operation,
                    label=operation.label,
                    quality="high",
                    available=operation.available,
                    reason=operation.reason,
                    min_files=operation.min_files,
                    max_files=operation.max_files,
                )
            )
        return tuple(sorted(items, key=lambda item: (item.kind, item.identifier)))
