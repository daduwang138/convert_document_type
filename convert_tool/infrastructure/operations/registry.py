from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Protocol

from convert_tool.domain.exceptions import UnsupportedOperationError
from convert_tool.domain.value_objects import (
    BlobRef,
    Document,
    OperationCapability,
    OperationType,
)

from ..probers import Prober
from .source_names import bind_source_names

OperationHandler = Callable[[Sequence[Path], Path, Mapping[str, str]], None]


class PathResolver(Protocol):
    """基础设施窄端口：blob → 磁盘路径。领域端口刻意不暴露 Path 语义，
    路径解析只在基础设施层内部约定。"""

    def path_of(self, document: Document) -> Path: ...

    def path_of_ref(self, ref: BlobRef) -> Path: ...


class OperationRegistry:
    def __init__(
        self,
        capabilities: list[OperationCapability],
        handlers: Mapping[OperationType, OperationHandler],
        storage: PathResolver | None = None,
        probers: Mapping[OperationType, Prober] | None = None,
    ) -> None:
        self._capabilities = {item.operation: item for item in capabilities}
        self._handlers = handlers
        self._storage = storage
        self._probers = dict(probers or {})

    def _effective(self, capability: OperationCapability) -> OperationCapability:
        prober = self._probers.get(capability.operation)
        if prober is None:
            return capability
        available, reason = prober()
        return replace(capability, available=available, reason=reason)

    def capabilities(self) -> tuple[OperationCapability, ...]:
        return tuple(self._effective(item) for item in self._capabilities.values())

    def require(self, operation: OperationType) -> OperationCapability:
        capability = self._capabilities.get(operation)
        if capability is None:
            raise UnsupportedOperationError(f"暂不支持该文档操作: {operation.value}")
        return self._effective(capability)

    def run(
        self,
        operation: OperationType,
        documents: Sequence[Document],
        ref: BlobRef,
        params: Mapping[str, str] | None = None,
    ) -> None:
        capability = self.require(operation)
        if not capability.available:
            raise UnsupportedOperationError(capability.reason or "该操作当前不可用")
        handler = self._handlers.get(operation)
        if handler is None:
            raise UnsupportedOperationError(f"暂不支持该文档操作: {operation.value}")
        if self._storage is None:
            raise UnsupportedOperationError("文档操作缺少存储解析器")
        source_paths = [self._storage.path_of(document) for document in documents]
        pairs = [
            (path, document.name) for path, document in zip(source_paths, documents, strict=True)
        ]
        with bind_source_names(pairs):
            handler(source_paths, self._storage.path_of_ref(ref), dict(params or {}))

    def run_paths(
        self,
        operation: OperationType,
        sources: Sequence[Path],
        target: Path,
        params: Mapping[str, str] | None = None,
    ) -> None:
        """直接以磁盘路径执行，跳过 blob 分配（供 CLI 与脚本调用）。"""
        capability = self.require(operation)
        if not capability.available:
            raise UnsupportedOperationError(capability.reason or "该操作当前不可用")
        handler = self._handlers.get(operation)
        if handler is None:
            raise UnsupportedOperationError(f"暂不支持该文档操作: {operation.value}")
        with bind_source_names((path, path.name) for path in sources):
            handler(sources, target, dict(params or {}))

    def refresh(self) -> None:
        for prober in set(self._probers.values()):
            refresher = getattr(prober, "refresh", None)
            if refresher is not None:
                refresher()
