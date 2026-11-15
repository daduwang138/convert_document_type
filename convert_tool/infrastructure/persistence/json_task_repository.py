from __future__ import annotations

import copy
import json
import os
import threading
from datetime import datetime
from pathlib import Path

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import ConcurrentTaskUpdateError
from convert_tool.domain.value_objects import (
    Document,
    FileFormat,
    StageProgress,
    StageStatus,
    TaskStatus,
)


def _document_to_dict(document: Document) -> dict:
    return {
        "file_id": document.file_id,
        "name": document.name,
        "format": str(document.format),
        "size": document.size,
    }


def _document_from_dict(data: dict) -> Document:
    return Document(
        file_id=data["file_id"],
        name=data["name"],
        format=FileFormat(data["format"]),
        size=data["size"],
    )


def _stage_to_dict(stage: StageProgress) -> dict:
    return {
        "name": stage.name,
        "label": stage.label,
        "status": stage.status.value,
        "progress": stage.progress,
        "message": stage.message,
    }


def _stage_from_dict(data: dict) -> StageProgress:
    return StageProgress(
        name=data["name"],
        label=data["label"],
        status=StageStatus(data["status"]),
        progress=data["progress"],
        message=data["message"],
    )


def _task_to_dict(task: ConversionTask) -> dict:
    return {
        "id": task.id,
        "source": _document_to_dict(task.source),
        "target_format": str(task.target_format),
        "created_at": task.created_at.isoformat(),
        "updated_at": task.updated_at.isoformat(),
        "status": task.status.value,
        "progress": task.progress,
        "result": _document_to_dict(task.result) if task.result else None,
        "error": task.error,
        "error_code": task.error_code,
        "version": task.version,
        "stages": [_stage_to_dict(stage) for stage in task.stages],
        "artifacts": [_document_to_dict(item) for item in task.artifacts],
        "current_stage": task.current_stage,
        "cancel_requested": task.cancel_requested,
    }


def _task_from_dict(data: dict) -> ConversionTask:
    return ConversionTask(
        id=data["id"],
        source=_document_from_dict(data["source"]),
        target_format=FileFormat(data["target_format"]),
        created_at=datetime.fromisoformat(data["created_at"]),
        updated_at=datetime.fromisoformat(data["updated_at"]),
        status=TaskStatus(data["status"]),
        progress=data["progress"],
        result=_document_from_dict(data["result"]) if data.get("result") else None,
        error=data.get("error"),
        stages=tuple(_stage_from_dict(item) for item in data.get("stages", [])),
        artifacts=tuple(
            _document_from_dict(item) for item in data.get("artifacts", [])
        ),
        current_stage=data.get("current_stage"),
        cancel_requested=data.get("cancel_requested", False),
        error_code=data.get("error_code"),
        version=data.get("version", 0),
    )


class JsonFileTaskRepository:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._items: dict[str, ConversionTask] = {}
        if self._path.exists():
            try:
                payload = json.loads(self._path.read_text(encoding="utf-8"))
                self._items = {
                    item["id"]: _task_from_dict(item) for item in payload
                }
            except (OSError, ValueError, KeyError, TypeError):
                self._items = {}

    def _flush(self) -> None:
        payload = [_task_to_dict(task) for task in self._items.values()]
        temporary = self._path.with_name(f"{self._path.name}.tmp")
        try:
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(temporary, self._path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    def add(self, task: ConversionTask) -> None:
        with self._lock:
            self._items[task.id] = copy.deepcopy(task)
            self._flush()

    def get(self, task_id: str) -> ConversionTask | None:
        with self._lock:
            task = self._items.get(task_id)
            return copy.deepcopy(task) if task else None

    def update(
        self, task: ConversionTask, expected_version: int | None = None
    ) -> None:
        with self._lock:
            if expected_version is not None:
                current = self._items.get(task.id)
                if current is None or current.version != expected_version:
                    raise ConcurrentTaskUpdateError(
                        f"任务 {task.id} 已被其他操作更新，请重试"
                    )
            self._items[task.id] = copy.deepcopy(task)
            self._flush()

    def purge(self, task_ids) -> int:
        with self._lock:
            removed = 0
            for task_id in set(task_ids):
                if self._items.pop(task_id, None) is not None:
                    removed += 1
            if removed:
                self._flush()
            return removed

    def list_all(self) -> list[ConversionTask]:
        with self._lock:
            return [copy.deepcopy(task) for task in self._items.values()]
