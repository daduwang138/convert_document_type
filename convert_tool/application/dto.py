from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO, Optional

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.value_objects import Capability


@dataclass(frozen=True)
class SourceContent:
    name: str
    stream: BinaryIO
    size: int = 0


@dataclass(frozen=True)
class TaskSnapshot:
    id: str
    source_name: str
    source_format: str
    target_format: str
    status: str
    progress: int
    result_name: Optional[str]
    error: Optional[str]
    created_at: str
    updated_at: str

    @classmethod
    def from_task(cls, task: ConversionTask) -> TaskSnapshot:
        return cls(
            id=task.id,
            source_name=task.source.name,
            source_format=str(task.source.format),
            target_format=str(task.target_format),
            status=task.status.value,
            progress=task.progress,
            result_name=task.result.name if task.result else None,
            error=task.error,
            created_at=task.created_at.isoformat(),
            updated_at=task.updated_at.isoformat(),
        )


@dataclass(frozen=True)
class CapabilitySnapshot:
    source: str
    target: str
    label: str
    quality: str
    available: bool
    reason: str

    @classmethod
    def from_capability(cls, capability: Capability) -> CapabilitySnapshot:
        return cls(
            source=str(capability.key.source),
            target=str(capability.key.target),
            label=capability.label,
            quality=capability.quality.value,
            available=capability.available,
            reason=capability.reason,
        )
