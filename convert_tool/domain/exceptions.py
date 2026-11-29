from __future__ import annotations

from typing import Any


class DomainError(Exception):
    code = "domain_error"
    category = "client"
    status_code = 400

    def __init__(self, message: str = "", **context: Any) -> None:
        super().__init__(message)
        self.message = message
        self.context = context

    def describe(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "category": self.category,
            "status_code": self.status_code,
            "context": self.context,
        }


class UnsupportedFormatError(DomainError):
    code = "unsupported_format"


class UnsupportedConversionError(DomainError):
    code = "unsupported_conversion"


class InvalidTaskStateError(DomainError):
    code = "invalid_task_state"


class TaskNotFoundError(DomainError):
    code = "task_not_found"
    status_code = 404


class ConversionError(DomainError):
    code = "conversion_failed"
    category = "server"
    status_code = 500


class StorageError(DomainError):
    code = "storage_failed"
    category = "server"
    status_code = 500


class UnsupportedOperationError(DomainError):
    code = "unsupported_operation"


class InvalidOperationInputError(DomainError):
    code = "invalid_operation_input"


class OcrUnavailableError(DomainError):
    code = "ocr_unavailable"


class QueueFullError(DomainError):
    code = "queue_full"
    status_code = 429


class UploadLimitError(DomainError):
    code = "upload_too_large"
    status_code = 413


class ConcurrentTaskUpdateError(DomainError):
    code = "concurrent_task_update"
    internal_signal = True


class TaskCancelledError(DomainError):
    code = "task_cancelled"
    internal_signal = True
