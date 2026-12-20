from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from convert_tool.domain.exceptions import StorageError, UploadLimitError
from convert_tool.domain.ports import UploadStore
from convert_tool.domain.value_objects import Document

from .dto import SourceContent


@dataclass(frozen=True)
class UploadPolicy:
    max_upload_mb: int = 100
    max_batch_mb: int = 500

    @property
    def single_limit_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def batch_limit_bytes(self) -> int:
        return self.max_batch_mb * 1024 * 1024


def enforce_upload_limits(policy: UploadPolicy, sources: Sequence[SourceContent]) -> None:
    """上传限额校验：单文件与批量总量。HTTP 入口与落盘兜底共用同一实现。

    size 为 0 表示调用方未提供大小，跳过单文件检查（总量仍累计）。
    """
    total = 0
    for item in sources:
        if item.size and item.size > policy.single_limit_bytes:
            raise UploadLimitError(
                f"文件 {item.name} 超过 {policy.max_upload_mb} MB 限制；"
                "大文件请先拆分，或调大 CONVERT_MAX_UPLOAD_MB 后重启服务",
                name=item.name,
            )
        total += item.size
        if total > policy.batch_limit_bytes:
            raise UploadLimitError(
                f"本次上传总量超过 {policy.max_batch_mb} MB 限制；"
                "请分批上传，或调大 CONVERT_MAX_BATCH_MB 后重启服务"
            )


def resolve_upload_policy(policy: UploadPolicy | None) -> UploadPolicy:
    """用例未注入策略时退回基线限额；默认值只在这里出现一次。"""
    return policy or UploadPolicy()


def store_uploads(
    storage: UploadStore,
    sources: Sequence[SourceContent],
    policy: UploadPolicy | None = None,
) -> list[Document]:
    # 基线限额兜底：任何入口直接调用用例都不会绕过限额；
    # HTTP 入口另以配置级策略在路由层先行校验。
    enforce_upload_limits(resolve_upload_policy(policy), sources)
    stored: list[Document] = []
    try:
        for item in sources:
            document = storage.store_upload(item.name, item.stream)
            if item.size and document.size != item.size:
                raise StorageError(f"文件 {item.name} 落盘大小与上传大小不一致")
            stored.append(document)
        return stored
    except Exception:
        for document in stored:
            storage.discard(document)
        raise
