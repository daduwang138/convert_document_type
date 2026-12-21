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


class PdfPasswordRequiredError(DomainError):
    code = "pdf_password_required"
    status_code = 422

    def __init__(self, name: str) -> None:
        super().__init__(f"{name} 已加密，请填写 PDF 打开密码", name=name)


class PdfPasswordInvalidError(DomainError):
    code = "pdf_password_invalid"
    status_code = 422

    def __init__(self, name: str) -> None:
        super().__init__(f"{name} 的 PDF 打开密码错误，请重试", name=name)


class EncryptedPdfOperationError(DomainError):
    """文档操作入口收到加密 PDF：这些操作没有密码输入口，直接拦截并给出可执行的下一步。"""

    code = "pdf_encrypted_unsupported"
    status_code = 422

    def __init__(self, name: str) -> None:
        super().__init__(
            f"{name} 已加密，文档操作无法直接处理；"
            "请先用「加密 / 解除密码」操作解密（action=decrypt）后再试",
            name=name,
        )


class ConcurrentTaskUpdateError(DomainError):
    code = "concurrent_task_update"
    internal_signal = True


class TaskCancelledError(DomainError):
    code = "task_cancelled"
    internal_signal = True
