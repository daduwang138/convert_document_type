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
        """删除一批任务；任一任务不可删则整批拒绝，不产生部分删除。

        条件删除（id + version + 终态）与续传的 CAS 互斥：删除期间任务被续传/更新时
        整批不删并报可重试错误，避免删掉输入 blob 后后台任务仍在执行。
        """
        unique_ids = tuple(dict.fromkeys(task_ids))
        documents: list[Document] = []
        versions: list[tuple[str, int]] = []
        for task_id in unique_ids:
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"任务不存在: {task_id}")
            if task.status not in TaskStatus.terminal():
                raise InvalidTaskStateError(f"任务 {task_id} 仍在运行，请先取消再删除")
            versions.append((task_id, task.version))
            documents.append(task.source)
            if task.result is not None:
                documents.append(task.result)
            documents.extend(task.artifacts)
            # 多文件操作的全部输入（source 是其中第一个，重复回收是幂等的）。
            documents.extend(task.inputs)

        if not self._tasks.purge_terminal_versions(versions):
            raise InvalidTaskStateError("任务状态在删除期间发生变化，请重试")
        for document in documents:
            self._uploads.discard(document)
        return len(versions)
