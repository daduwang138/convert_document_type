from __future__ import annotations

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import ConversionError, DomainError
from convert_tool.domain.value_objects import ConversionKey, Document

from ..persistence.local_storage import LocalFileStorage
from .contracts import ConversionContext
from .registry import ConverterRegistry


class LocalConversionRunner:
    def __init__(self, storage: LocalFileStorage, registry: ConverterRegistry) -> None:
        self._storage = storage
        self._registry = registry

    def run(self, task: ConversionTask) -> Document:
        key = ConversionKey(task.source.format, task.target_format)
        converter = self._registry.resolve(key)
        context = ConversionContext(
            key=key,
            source_path=self._storage.path_of(task.source),
            target_path=self._storage.path_of_ref(
                self._storage.allocate_result(task.id, task.target_format)
            ),
        )
        try:
            converter.convert(context)
        except Exception as error:
            context.target_path.unlink(missing_ok=True)
            if isinstance(error, DomainError):
                raise
            raise ConversionError(f"{key} 转换失败: {error}") from error
        return self._storage.publish_result(task.id, task.source.name, task.target_format)
