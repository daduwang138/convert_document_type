"""把格式转换、文档操作与 OCR 聚合为统一的「可执行转换」视图。

三类能力在 UI 上都是"选一个动作"，因此用一个纯函数把它们投影成同一形状，
而不是为每种来源各造一个类。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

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
    descriptor: StaticTransformationDescriptor = OCR_TRANSFORMATION,
) -> tuple[TransformationSnapshot, ...]:
    """三类能力 → 统一视图；OCR 的可用性来自运行时状态。"""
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
    return tuple(items)
