from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Sequence

from convert_tool.domain.exceptions import DomainError, TaskNotFoundError
from convert_tool.domain.ports import CapabilityCatalog, FileStorage, TaskRepository
from convert_tool.domain.value_objects import TaskStatus

from ..dto import CapabilitySnapshot, TaskSnapshot


class ListCapabilitiesUseCase:
    def __init__(self, catalog: CapabilityCatalog) -> None:
        self._catalog = catalog

    def execute(self) -> tuple[CapabilitySnapshot, ...]:
        return tuple(
            CapabilitySnapshot.from_capability(item)
            for item in sorted(
                self._catalog.capabilities(),
                key=lambda capability: (str(capability.key.source), str(capability.key.target)),
            )
        )


class QueryTasksUseCase:
    def __init__(self, tasks: TaskRepository) -> None:
        self._tasks = tasks

    def execute(self, task_ids: Sequence[str] | None = None) -> tuple[TaskSnapshot, ...]:
        selected = None if task_ids is None else set(task_ids)
        found = (
            task for task in self._tasks.list_all()
            if selected is None or task.id in selected
        )
        return tuple(
            TaskSnapshot.from_task(task)
            for task in sorted(found, key=lambda item: item.created_at, reverse=True)
        )


class LocateResultUseCase:
    def __init__(self, tasks: TaskRepository, storage: FileStorage) -> None:
        self._tasks = tasks
        self._storage = storage

    def execute(self, task_id: str) -> tuple[Path, str]:
        task = self._tasks.get(task_id)
        if task is None:
            raise TaskNotFoundError(f"任务不存在: {task_id}")
        if task.status is not TaskStatus.COMPLETED or task.result is None:
            raise DomainError("结果尚未生成")
        return self._storage.path_of(task.result), task.result.name


class BuildResultArchiveUseCase:
    def __init__(self, tasks: TaskRepository, storage: FileStorage) -> None:
        self._tasks = tasks
        self._storage = storage

    def execute(self, task_ids: Sequence[str]) -> tuple[bytes, str]:
        completed = [
            task for task in self._tasks.list_all()
            if task.id in set(task_ids)
            and task.status is TaskStatus.COMPLETED
            and task.result is not None
        ]
        if not completed:
            raise DomainError("没有可下载的结果")

        buffer = io.BytesIO()
        used_names: set[str] = set()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for task in completed:
                base = task.result.name
                stem, suffix = Path(base).stem, Path(base).suffix
                candidate = base
                counter = 1
                while candidate in used_names:
                    candidate = f"{stem}({counter}){suffix}"
                    counter += 1
                used_names.add(candidate)
                archive.writestr(candidate, self._storage.read_bytes(task.result))
        return buffer.getvalue(), "converted_files.zip"
