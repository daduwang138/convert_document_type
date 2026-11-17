from __future__ import annotations

from collections.abc import Callable

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    ConversionError,
    DomainError,
    TaskCancelledError,
)
from convert_tool.domain.value_objects import ConversionKey, Document

from ..persistence.local_storage import LocalFileStorage
from .contracts import ConversionContext
from .registry import ConverterRegistry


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

    def run(self, task: ConversionTask) -> Document:
        key = ConversionKey(task.source.format, task.target_format)
        converter = self._registry.resolve(key)
        probe = self._probe
        context = ConversionContext(
            key=key,
            source_path=self._storage.path_of(task.source),
            target_path=self._storage.path_of_ref(
                self._storage.allocate_result(task.id, task.target_format)
            ),
            should_abort=(lambda: probe(task.id)) if probe is not None else None,
        )
        try:
            converter.convert(context)
            return self._storage.publish_result(task.id, task.source.name, task.target_format)
        except TaskCancelledError:
            context.target_path.unlink(missing_ok=True)
            raise
        except Exception as error:
            # 发布失败（结果缺失或为空）同样必须回收目标文件，否则残留无效 blob。
            context.target_path.unlink(missing_ok=True)
            if isinstance(error, DomainError):
                raise
            raise ConversionError(f"{key} 转换失败: {error}") from error
