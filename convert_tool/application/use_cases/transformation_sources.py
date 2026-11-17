from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from convert_tool.domain.ports import DocumentUnderstandingProvider

from ..dto import TransformationSnapshot
from .ocr import ListOcrStatusUseCase
from .operations import ListOperationsUseCase
from .queries import ListCapabilitiesUseCase


# 应用层局部端口：返回类型 TransformationSnapshot 是应用层 DTO，
# 因此本端口不下沉到 domain.ports（domain 不感知应用层 DTO）。
class TransformationSource(Protocol):
    def transformations(self) -> Sequence[TransformationSnapshot]: ...


@dataclass(frozen=True)
class StaticTransformationDescriptor:
    kind: str
    source: str
    target: str
    identifier: str
    label: str
    quality: str
    min_files: int
    max_files: int | None = None


OCR_TRANSFORMATION = StaticTransformationDescriptor(
    kind="ocr",
    source="pdf",
    target="pdf/txt",
    identifier="ocr",
    label="扫描件 OCR → 可搜索 PDF / TXT",
    quality="best_effort",
    min_files=1,
    max_files=1,
)


class ConversionTransformationSource:
    def __init__(self, use_case: ListCapabilitiesUseCase) -> None:
        self._use_case = use_case

    def transformations(self) -> tuple[TransformationSnapshot, ...]:
        return tuple(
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
            for capability in self._use_case.execute()
        )


class OperationTransformationSource:
    def __init__(self, use_case: ListOperationsUseCase) -> None:
        self._use_case = use_case

    def transformations(self) -> tuple[TransformationSnapshot, ...]:
        return tuple(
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
                result_name=operation.result_name,
            )
            for operation in self._use_case.execute()
        )


class StatusBackedTransformationSource:
    def __init__(
        self,
        descriptor: StaticTransformationDescriptor,
        status: ListOcrStatusUseCase,
    ) -> None:
        self._descriptor = descriptor
        self._status = status

    def transformations(self) -> tuple[TransformationSnapshot, ...]:
        status = self._status.execute()
        descriptor = self._descriptor
        return (
            TransformationSnapshot(
                kind=descriptor.kind,
                source=descriptor.source,
                target=descriptor.target,
                identifier=descriptor.identifier,
                label=descriptor.label,
                quality=descriptor.quality,
                available=status.available,
                reason=status.reason,
                min_files=descriptor.min_files,
                max_files=descriptor.max_files,
            ),
        )


class UnderstandingTransformationSource:
    def __init__(self, providers: Sequence[DocumentUnderstandingProvider]) -> None:
        self._providers = tuple(providers)

    def transformations(self) -> tuple[TransformationSnapshot, ...]:
        active = next((item for item in self._providers if item.available), None)
        return (
            TransformationSnapshot(
                kind="understanding",
                source="pdf",
                target="json",
                identifier="document_understanding",
                label=f"文档结构化解析（{active.name if active else '无可用后端'}）",
                quality="best_effort",
                available=active is not None,
                reason="" if active else "没有可用的文档解析后端",
                min_files=1,
                max_files=1,
                result_name="understanding.json",
            ),
        )
