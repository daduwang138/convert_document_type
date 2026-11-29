from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import BinaryIO

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    DomainError,
    InvalidOperationInputError,
    TaskNotFoundError,
)
from convert_tool.domain.ports import (
    ArchiveWriter,
    CapabilityCatalog,
    TaskRepository,
    UploadStore,
)
from convert_tool.domain.value_objects import Document, TaskStatus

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
    def __init__(self, tasks: TaskRepository, storage: UploadStore | None = None) -> None:
        self._tasks = tasks
        self._storage = storage

    def _resumable(self, task: ConversionTask) -> bool:
        return (
            self._storage is not None
            and task.status is TaskStatus.FAILED
            and self._storage.exists(task.source)
        )

    def execute(self, task_ids: Sequence[str] | None = None) -> tuple[TaskSnapshot, ...]:
        selected = None if task_ids is None else set(task_ids)
        found = (task for task in self._tasks.list_all() if selected is None or task.id in selected)
        return tuple(
            replace(
                TaskSnapshot.from_task(task),
                resumable=self._resumable(task),
            )
            for task in sorted(found, key=lambda item: item.created_at, reverse=True)
        )


class LocateResultUseCase:
    def __init__(self, tasks: TaskRepository, storage: UploadStore) -> None:
        self._tasks = tasks
        self._storage = storage

    def execute(self, task_id: str) -> tuple[Document, str]:
        task = self._tasks.get(task_id)
        if task is None:
            raise TaskNotFoundError(f"任务不存在: {task_id}")
        if task.status is TaskStatus.EXPIRED:
            raise TaskNotFoundError("结果文件已过期，请重新转换")
        if task.status is not TaskStatus.COMPLETED or task.result is None:
            if task.error_code == "result_expired":
                raise TaskNotFoundError("结果文件已失效，请重新转换")
            raise DomainError("结果尚未生成")
        if not self._storage.exists(task.result):
            raise TaskNotFoundError("结果文件已失效，请重新转换")
        return task.result, task.result.name


MAX_ARCHIVE_TASKS = 50
MAX_ARCHIVE_BYTES = 200 * 1024 * 1024


class BuildResultArchiveUseCase:
    def __init__(self, tasks: TaskRepository, archive_writer: ArchiveWriter) -> None:
        self._tasks = tasks
        self._archive_writer = archive_writer

    def execute(self, task_ids: Sequence[str]) -> tuple[BinaryIO, str]:
        if len(task_ids) > MAX_ARCHIVE_TASKS:
            raise InvalidOperationInputError(
                f"一次最多打包 {MAX_ARCHIVE_TASKS} 个结果，实际 {len(task_ids)} 个"
            )
        # 按请求顺序打包（去重保序），不随仓储排序漂移，前端勾选顺序即zip内顺序。
        requested = list(dict.fromkeys(task_ids))
        wanted = set(requested)
        by_id = {
            task.id: task
            for task in self._tasks.list_all()
            if task.id in wanted and task.status is TaskStatus.COMPLETED and task.result is not None
        }
        results = [
            task.result
            for task_id in requested
            if (task := by_id.get(task_id)) is not None and task.result is not None
        ]
        if not results:
            raise DomainError("没有可下载的结果")
        total = sum(document.size for document in results)
        if total > MAX_ARCHIVE_BYTES:
            raise InvalidOperationInputError(
                f"打包结果总大小 {total} 字节超过 {MAX_ARCHIVE_BYTES} 字节上限，请分批下载"
            )
        return self._archive_writer.write(results)
