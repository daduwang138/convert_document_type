from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    ConversionError,
    DomainError,
    TaskCancelledError,
)
from convert_tool.domain.value_objects import (
    ArtifactInfo,
    BlobRef,
    ConversionKey,
    Document,
    FileFormat,
)

from ..persistence.local_storage import LocalFileStorage
from .contracts import ConversionContext
from .input_guard import SourceCheckedConverter
from .registry import ConverterRegistry

logger = logging.getLogger(__name__)


class LocalConversionRunner:
    def __init__(
        self,
        storage: LocalFileStorage,
        registry: ConverterRegistry,
        cancellation_probe: Callable[[str], bool] | None = None,
    ) -> None:
        self._storage = storage
        self._registry = registry
        self._probe = cancellation_probe

    def run(
        self,
        task: ConversionTask,
        on_progress: Callable[[int], None] | None = None,
        on_artifact: Callable[[ArtifactInfo], None] | None = None,
    ) -> Document:
        key = ConversionKey(task.source.format, task.target_format)
        converter = self._registry.resolve(key)
        probe = self._probe
        allocated = self._storage.allocate_result(task.id, task.target_format)
        context = ConversionContext(
            key=key,
            source_path=self._storage.path_of(task.source),
            target_path=self._storage.path_of_ref(allocated),
            should_abort=(lambda: probe(task.id)) if probe is not None else None,
            report_progress=on_progress,
            report_artifact=on_artifact,
            layout=task.layout,
            image_options=task.image_options,
        )
        started = time.perf_counter()
        logger.debug(
            "conversion_start task_id=%s key=%s converter=%s",
            task.id,
            key,
            type(converter).__name__,
        )
        try:
            # 只对带源文件检查包装的转换器做预检查：包装器会用 blob 的内部文件名报错，
            # 这里先拦一次，改用用户上传时的文件名。未包装的自定义转换器不强制源文件存在。
            if isinstance(converter, SourceCheckedConverter) and not context.source_path.is_file():
                raise ConversionError(f"源文件不存在或已被删除：{task.source.name}")
            actual_extension = converter.convert(context)
            self._storage.validate_result(allocated)
            logger.debug(
                "conversion_done task_id=%s key=%s elapsed_ms=%.1f result_ext=%s",
                task.id,
                key,
                (time.perf_counter() - started) * 1000,
                actual_extension or task.target_format.extension,
            )
            if actual_extension and actual_extension != task.target_format.extension:
                return self._publish_renamed(task, context, allocated, actual_extension)
            return self._storage.publish_result(task.id, task.source.name, task.target_format)
        except TaskCancelledError:
            context.target_path.unlink(missing_ok=True)
            logger.debug("conversion_cancelled task_id=%s key=%s", task.id, key)
            raise
        except Exception as error:
            # 发布失败（结果缺失或为空）同样必须回收目标文件，否则残留无效 blob。
            context.target_path.unlink(missing_ok=True)
            logger.warning(
                "conversion_failed task_id=%s key=%s error_type=%s error=%s",
                task.id,
                key,
                type(error).__name__,
                error,
            )
            if isinstance(error, DomainError):
                raise
            raise ConversionError(f"{key} 转换失败: {error}") from error

    def _publish_renamed(
        self,
        task: ConversionTask,
        context: ConversionContext,
        allocated: BlobRef,
        extension: str,
    ) -> Document:
        """转换器报告了不同的实际格式：重命名 blob 并按新扩展名发布。"""
        final_ref = BlobRef(f"{task.id}{extension}")
        final_path = self._storage.path_of_ref(final_ref)
        context.target_path.rename(final_path)
        # 多页/多帧图片打包 ZIP 时，若目标格式不是 PNG，文件名带上目标格式：
        # 同一份 PDF 同时导出 JPG 与 JPEG2000 会得到两个同名 zip 互相覆盖。
        target = task.target_format.value
        tag = f"_{target}" if extension == ".zip" and target not in ("png", "zip") else ""
        return Document(
            file_id=task.id,
            name=f"{Path(task.source.name).stem}{tag}{extension}",
            format=FileFormat(extension.removeprefix(".")),
            size=final_path.stat().st_size,
        )
