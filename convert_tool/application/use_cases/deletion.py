"""任务删除：移除任务元数据并回收其持有的 blob。"""

from __future__ import annotations

from collections.abc import Sequence

from convert_tool.domain.exceptions import InvalidTaskStateError, TaskNotFoundError
from convert_tool.domain.ports import TaskRepository, UploadStore
from convert_tool.domain.value_objects import Document, TaskStatus

__all__ = ["DeleteTasksUseCase"]


class DeleteTasksUseCase:
    def __init__(self, tasks: TaskRepository, uploads: UploadStore) -> None:
        self._tasks = tasks
        self._uploads = uploads

    def execute(self, task_ids: Sequence[str]) -> int:
        """删除一批任务；任一任务不可删则整批拒绝，不产生部分删除。"""
        unique_ids = tuple(dict.fromkeys(task_ids))
        documents: list[Document] = []
        for task_id in unique_ids:
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"任务不存在: {task_id}")
            if task.status not in TaskStatus.terminal():
                raise InvalidTaskStateError(f"任务 {task_id} 仍在运行，请先取消再删除")
            documents.append(task.source)
            if task.result is not None:
                documents.append(task.result)
            documents.extend(task.artifacts)
            # 多文件操作的全部输入（source 是其中第一个，重复回收是幂等的）。
            documents.extend(task.inputs)

        removed = self._tasks.purge(unique_ids)
        for document in documents:
            self._uploads.discard(document)
        return removed
