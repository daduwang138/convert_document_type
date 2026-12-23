from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    InvalidOperationInputError,
    TaskCancelledError,
    UnsupportedOperationError,
)
from convert_tool.domain.ports import (
    FileStorage,
    OperationCatalog,
    OperationRunner,
    TaskRepository,
)
from convert_tool.domain.value_objects import (
    BlobRef,
    FileFormat,
    OperationCapability,
    OperationType,
    TaskStatus,
)

from ..dto import OperationSnapshot, SourceContent
from ..upload import UploadPolicy, store_uploads
from .task_commits import commit, converge

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]
IdGenerator = Callable[[], str]


class ListOperationsUseCase:
    def __init__(self, catalog: OperationCatalog) -> None:
        self._catalog = catalog

    def execute(self) -> tuple[OperationSnapshot, ...]:
        return tuple(
            OperationSnapshot.from_capability(item) for item in self._catalog.capabilities()
        )


def ensure_operation_accepts(capability: OperationCapability, filenames: Sequence[str]) -> None:
    """操作请求的统一准入校验：可用性、文件数、格式白名单。

    HTTP 用例与 CLI 共用同一实现，保证所有入口执行同一套业务规则。
    """
    if not capability.available:
        raise UnsupportedOperationError(capability.reason or "该操作当前不可用")
    count = len(filenames)
    if count < capability.min_files or (
        capability.max_files is not None and count > capability.max_files
    ):
        upper = capability.max_files if capability.max_files is not None else "不限"
        raise InvalidOperationInputError(
            f"{capability.label} 需要 {capability.min_files}–{upper} 个文件，实际 {count} 个"
        )
    if capability.accepted_formats:
        for index, name in enumerate(filenames):
            if index > 0 and capability.extra_accepted_formats:
                slot_formats = capability.extra_accepted_formats
                allowed = "/".join(slot_formats)
            else:
                slot_formats = capability.accepted_formats
                allowed = "/".join(slot_formats)
            file_format = FileFormat.from_filename(name)
            if file_format.value not in slot_formats:
                prefix = (
                    f"{capability.label} 的第 {index + 1} 个文件" if index else capability.label
                )
                raise InvalidOperationInputError(f"{prefix}只接受 {allowed} 文件，收到 {name}")


class RunDocumentOperationUseCase:
    """文档操作的同步执行入口：脚本 / CLI / 测试直接拿结果，HTTP 路由走 `OperationTaskUseCase`。"""

    def __init__(
        self,
        catalog: OperationCatalog,
        runner: OperationRunner,
        storage: FileStorage,
        upload_policy: UploadPolicy | None = None,
    ) -> None:
        self._catalog = catalog
        self._runner = runner
        self._storage = storage
        self._upload_policy = upload_policy

    def execute(
        self,
        operation: OperationType,
        sources: Sequence[SourceContent],
        params: Mapping[str, str] | None = None,
    ) -> tuple[BlobRef, str]:
        capability = self._catalog.require(operation)
        ensure_operation_accepts(capability, [item.name for item in sources])

        documents = store_uploads(self._storage, sources, self._upload_policy)
        logger.debug(
            "operation_start operation=%s files=%d params=%s",
            operation.value,
            len(sources),
            ",".join(sorted((params or {}).keys())) or "-",
        )
        ref: BlobRef | None = None
        try:
            ref = self._storage.allocate_result(uuid4().hex, capability.result_format)
            self._runner.run(operation, documents, ref, params)
            self._storage.validate_result(ref)
        except Exception:
            if ref is not None:
                self._storage.release_result(ref)
            raise
        finally:
            for document in documents:
                self._storage.discard(document)
        logger.debug("operation_done operation=%s files=%d", operation.value, len(sources))
        return ref, capability.result_name


class OperationTaskUseCase:
    """文档操作的后台任务入口：提交即返回 task_id，执行/取消/下载复用任务模型。

    与 `RunDocumentOperationUseCase` 共用准入校验与运行器；区别在生命周期：操作落库为
    `ConversionTask`（带操作类型、参数与全部输入文档），由后台按并发闸门执行，可取消、
    可续传、进任务历史，不再占住请求线程直到处理结束。
    """

    STAGE_PLAN = (("execute", "执行操作"),)

    def __init__(
        self,
        catalog: OperationCatalog,
        runner: OperationRunner,
        storage: FileStorage,
        tasks: TaskRepository,
        clock: Clock,
        id_generator: IdGenerator,
        upload_policy: UploadPolicy | None = None,
        param_validator: Callable[[OperationType, Mapping[str, str]], Mapping[str, str]]
        | None = None,
    ) -> None:
        self._catalog = catalog
        self._runner = runner
        self._storage = storage
        self._tasks = tasks
        self._clock = clock
        self._id_generator = id_generator
        self._upload_policy = upload_policy
        self._param_validator = param_validator

    def create(
        self,
        operation: OperationType,
        sources: Sequence[SourceContent],
        params: Mapping[str, str] | None = None,
    ) -> str:
        """校验并落盘上传，创建 PENDING 任务后立即返回 task_id。"""
        capability = self._catalog.require(operation)
        ensure_operation_accepts(capability, [item.name for item in sources])
        checked = dict(params or {})
        if self._param_validator is not None:
            checked = dict(self._param_validator(operation, checked))
        documents = store_uploads(self._storage, sources, self._upload_policy)
        task = ConversionTask.create(
            task_id=self._id_generator(),
            source=documents[0],
            target_format=capability.result_format,
            now=self._clock(),
            operation=operation,
            operation_params=checked,
            inputs=documents,
        )
        task.set_stages(self.STAGE_PLAN, self._clock())
        self._tasks.add(task)
        return task.id

    def execute(self, task_id: str) -> None:
        """后台执行：推进 PENDING → RUNNING → COMPLETED，失败/取消收敛到终态。"""
        task = self._tasks.get(task_id)
        if task is None or task.operation is None or task.status is not TaskStatus.PENDING:
            return
        now = self._clock
        if task.cancel_requested:
            self._mark_cancelled(task_id)
            return
        operation = task.operation
        ref: BlobRef | None = None
        published = False
        try:
            # 能力在提交时已校验；执行期再取一次，依赖在排队期间被移除时按失败收敛。
            capability = self._catalog.require(operation)
            ref = self._storage.allocate_result(task.id, task.target_format)
            commit(self._tasks, task_id, lambda current: current.start(now()))
            self._runner.run(operation, task.input_documents(), ref, task.operation_params)
            self._storage.validate_result(ref)
            result = replace(
                self._storage.publish_result(task.id, task.source.name, task.target_format),
                name=capability.result_name,
            )

            def finish(current: ConversionTask) -> None:
                current.complete_stage("execute", now())
                current.complete(result, now())

            commit(self._tasks, task_id, finish)
            published = True
        except TaskCancelledError:
            # 取消是控制流：释放未被采纳的结果并把任务收敛为取消态。
            if ref is not None and not published:
                self._storage.release_result(ref)
            self._mark_cancelled(task_id)
        except Exception as error:
            if ref is not None and not published:
                self._storage.release_result(ref)
            failure = error
            converge(self._tasks, task_id, lambda stored: stored.fail_with(failure, now()))

    def _mark_cancelled(self, task_id: str) -> None:
        converge(
            self._tasks,
            task_id,
            lambda stored: stored.interrupt(
                "任务已取消", self._clock(), "用户取消，阶段中断", code="task_cancelled"
            ),
        )
