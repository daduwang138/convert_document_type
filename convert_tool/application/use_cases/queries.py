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
            and all(self._storage.exists(document) for document in task.input_documents())
        )

    def execute(
        self,
        task_ids: Sequence[str] | None = None,
        limit: int | None = None,
    ) -> tuple[TaskSnapshot, ...]:
        # 轮询只查指定 id；首屏可加 limit 只取最近一页，避免反序列化全部历史任务。
        if task_ids is not None:
            found = self._tasks.list_by_ids(task_ids)
        elif limit is not None:
            found = self._tasks.list_recent(limit)
        else:
            found = self._tasks.list_all()
        return tuple(
            replace(
                TaskSnapshot.from_task(task),
                resumable=self._resumable(task),
            )
            for task in sorted(found, key=lambda item: item.created_at, reverse=True)
        )

    def count(self) -> int:
        return self._tasks.count()

    def status_counts(self) -> dict[str, int]:
        """轻量状态统计：供健康检查使用，不构造任务快照、不探测磁盘。"""
        return dict(self._tasks.status_counts())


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
            for task in self._tasks.list_by_ids(requested)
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
