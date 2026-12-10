"""把各类能力聚合成统一的「可执行转换」视图。

转换、文档操作、OCR 与结构化解析在 UI 上都是"选一个动作"，
因此这里用一个纯函数把它们投影成同一形状，而不是为每种来源各造一个类。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from convert_tool.domain.ports import DocumentUnderstandingProvider

from ..dto import CapabilitySnapshot, OperationSnapshot, TransformationSnapshot
from .ocr import OcrStatusSnapshot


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


def compose_transformations(
    conversions: Sequence[CapabilitySnapshot],
    operations: Sequence[OperationSnapshot],
    ocr: OcrStatusSnapshot,
    providers: Sequence[DocumentUnderstandingProvider],
    descriptor: StaticTransformationDescriptor = OCR_TRANSFORMATION,
) -> tuple[TransformationSnapshot, ...]:
    """四类能力 → 统一视图；OCR 与结构化解析的可用性来自运行时状态。"""
    items = [
        TransformationSnapshot(
            kind="conversion",
            source=capability.source,
            target=capability.target,
            identifier=f"{capability.source}->{capability.target}",
            label=capability.label,
            quality=capability.quality,
            available=capability.available,
            reason=capability.reason,
            hint=capability.hint,
            min_files=1,
        )
        for capability in conversions
    ]
    items.extend(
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
            category=operation.category,
        )
        for operation in operations
    )
    items.append(
        TransformationSnapshot(
            kind=descriptor.kind,
            source=descriptor.source,
            target=descriptor.target,
            identifier=descriptor.identifier,
            label=descriptor.label,
            quality=descriptor.quality,
            available=ocr.available,
            reason=ocr.reason,
            min_files=descriptor.min_files,
            max_files=descriptor.max_files,
        )
    )
    active = next((provider for provider in providers if provider.available), None)
    items.append(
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
        )
    )
    return tuple(items)
