from __future__ import annotations

from dataclasses import asdict

from pydantic import BaseModel, Field

from convert_tool.application.dto import CapabilitySnapshot, TaskSnapshot


class CapabilityResponse(BaseModel):
    source: str
    target: str
    label: str
    quality: str
    available: bool
    reason: str

    @classmethod
    def from_snapshot(cls, snapshot: CapabilitySnapshot) -> CapabilityResponse:
        return cls(**asdict(snapshot))


class TaskResponse(BaseModel):
    id: str
    source_name: str
    source_format: str
    target_format: str
    status: str
    progress: int
    result_name: str | None = None
    error: str | None = None
    created_at: str
    updated_at: str

    @classmethod
    def from_snapshot(cls, snapshot: TaskSnapshot) -> TaskResponse:
        return cls(**asdict(snapshot))


class BatchResponse(BaseModel):
    task_ids: list[str]


class ArchiveRequest(BaseModel):
    task_ids: list[str] = Field(min_length=1)
