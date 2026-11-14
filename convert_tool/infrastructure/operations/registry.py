from __future__ import annotations

from pathlib import Path
from typing import Callable, Sequence

from convert_tool.domain.exceptions import UnsupportedOperationError
from convert_tool.domain.value_objects import OperationCapability, OperationType

OperationHandler = Callable[[Sequence[Path], Path], None]


class OperationRegistry:
    def __init__(
        self,
        capabilities: list[OperationCapability],
        handlers: dict[OperationType, OperationHandler],
    ) -> None:
        self._capabilities = {item.operation: item for item in capabilities}
        self._handlers = handlers

    def capabilities(self) -> tuple[OperationCapability, ...]:
        return tuple(self._capabilities.values())

    def require(self, operation: OperationType) -> OperationCapability:
        capability = self._capabilities.get(operation)
        if capability is None:
            raise UnsupportedOperationError(f"暂不支持该文档操作: {operation.value}")
        return capability

    def run(
        self,
        operation: OperationType,
        source_paths: Sequence[Path],
        target_path: Path,
    ) -> None:
        handler = self._handlers.get(operation)
        if handler is None:
            raise UnsupportedOperationError(f"暂不支持该文档操作: {operation.value}")
        handler(source_paths, target_path)
