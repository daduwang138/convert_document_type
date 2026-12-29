"""任务聚合的序列化契约：JSON 文件与 SQLite 两种仓储共用的编解码格式。

格式一旦变更需同时考虑两个后端的存量数据兼容，因此集中定义、公开维护。
"""

from __future__ import annotations

from datetime import datetime

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.value_objects import (
    ArtifactInfo,
    Document,
    FileFormat,
    ImageExportOptions,
    LayoutMode,
    OperationType,
    StageProgress,
    StageStatus,
    TaskKind,
    TaskStatus,
)


def document_to_dict(document: Document) -> dict:
    return {
        "file_id": document.file_id,
        "name": document.name,
        "format": str(document.format),
        "size": document.size,
    }


def document_from_dict(data: dict) -> Document:
    return Document(
        file_id=data["file_id"],
        name=data["name"],
        format=FileFormat(data["format"]),
        size=data["size"],
    )


def stage_to_dict(stage: StageProgress) -> dict:
    return {
        "name": stage.name,
        "label": stage.label,
        "status": stage.status.value,
        "progress": stage.progress,
        "message": stage.message,
    }


def stage_from_dict(data: dict) -> StageProgress:
    return StageProgress(
        name=data["name"],
        label=data["label"],
        status=StageStatus(data["status"]),
        progress=data["progress"],
        message=data["message"],
    )


def task_to_dict(task: ConversionTask) -> dict:
    return {
        "id": task.id,
        "source": document_to_dict(task.source),
        "target_format": str(task.target_format),
        "created_at": task.created_at.isoformat(),
        "updated_at": task.updated_at.isoformat(),
        "status": task.status.value,
        "progress": task.progress,
        "result": document_to_dict(task.result) if task.result else None,
        "error": task.error,
        "error_code": task.error_code,
        "version": task.version,
        "stages": [stage_to_dict(stage) for stage in task.stages],
        "artifacts": [document_to_dict(item) for item in task.artifacts],
        "current_stage": task.current_stage,
        "cancel_requested": task.cancel_requested,
        "layout": task.layout.value if task.layout else None,
        "image_options": task.image_options.to_dict() if task.image_options else None,
        "operation": task.operation.value if task.operation else None,
        "operation_params": dict(task.operation_params),
        "inputs": [document_to_dict(item) for item in task.inputs],
        "kind": task.kind.value,
        "artifact_info": task.artifact_info.to_dict() if task.artifact_info else None,
    }


def task_from_dict(data: dict) -> ConversionTask:
    operation = OperationType(data["operation"]) if data.get("operation") else None
    raw_kind = data.get("kind")
    kind = (
        TaskKind(raw_kind)
        if raw_kind
        else (TaskKind.OPERATION if operation is not None else TaskKind.CONVERSION)
    )
    return ConversionTask(
        id=data["id"],
        source=document_from_dict(data["source"]),
        target_format=FileFormat(data["target_format"]),
        created_at=datetime.fromisoformat(data["created_at"]),
        updated_at=datetime.fromisoformat(data["updated_at"]),
        status=TaskStatus(data["status"]),
        progress=data["progress"],
        result=document_from_dict(data["result"]) if data.get("result") else None,
        error=data.get("error"),
        stages=tuple(stage_from_dict(item) for item in data.get("stages", [])),
        artifacts=tuple(document_from_dict(item) for item in data.get("artifacts", [])),
        current_stage=data.get("current_stage"),
        cancel_requested=data.get("cancel_requested", False),
        error_code=data.get("error_code"),
        version=data.get("version", 0),
        layout=LayoutMode.parse(data.get("layout")),
        image_options=ImageExportOptions.from_dict(data.get("image_options")),
        operation=operation,
        operation_params=dict(data.get("operation_params") or {}),
        inputs=tuple(document_from_dict(item) for item in data.get("inputs", [])),
        kind=kind,
        artifact_info=ArtifactInfo.from_dict(data.get("artifact_info")),
    )
