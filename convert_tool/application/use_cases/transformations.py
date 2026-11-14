from __future__ import annotations

from dataclasses import dataclass

from .ocr import ListOcrStatusUseCase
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
        ocr_status: ListOcrStatusUseCase,
    ) -> None:
        self._conversions = conversions
        self._operations = operations
        self._ocr_status = ocr_status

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
                    quality=operation.quality,
                    available=operation.available,
                    reason=operation.reason,
                    min_files=operation.min_files,
                    max_files=operation.max_files,
                )
            )
        status = self._ocr_status.execute()
        items.append(
            TransformationSnapshot(
                kind="ocr",
                source="pdf",
                target="pdf/txt",
                identifier="ocr",
                label="扫描件 OCR → 可搜索 PDF / TXT",
                quality="best_effort",
                available=status.available,
                reason=status.reason,
                min_files=1,
                max_files=1,
            )
        )
        return tuple(sorted(items, key=lambda item: (item.kind, item.identifier)))
