class DomainError(Exception):
    pass


class UnsupportedFormatError(DomainError):
    pass


class UnsupportedConversionError(DomainError):
    pass


class InvalidTaskStateError(DomainError):
    pass


class TaskNotFoundError(DomainError):
    pass


class ConversionError(DomainError):
    pass


class StorageError(DomainError):
    pass


class UnsupportedOperationError(DomainError):
    pass


class InvalidOperationInputError(DomainError):
    pass


class OcrUnavailableError(DomainError):
    pass
