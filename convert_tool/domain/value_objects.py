from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Mapping

from .exceptions import UnsupportedFormatError

_ALIASES: Mapping[str, str] = {
    "jpeg": "jpg",
    "tif": "tiff",
    "htm": "html",
    "text": "txt",
    "markdown": "md",
}


@dataclass(frozen=True)
class FileFormat:
    value: str

    def __post_init__(self) -> None:
        normalized = self.value.strip().lower().lstrip(".")
        normalized = _ALIASES.get(normalized, normalized)
        if not normalized or not normalized.replace("-", "").isalnum():
            raise UnsupportedFormatError(f"无法识别的文件格式: {self.value!r}")
        object.__setattr__(self, "value", normalized)

    @classmethod
    def from_filename(cls, filename: str) -> FileFormat:
        name = filename.replace("\\", "/").rsplit("/", 1)[-1]
        if "." not in name or name.endswith("."):
            raise UnsupportedFormatError(f"文件缺少扩展名: {filename!r}")
        return cls(name.rsplit(".", 1)[-1])

    @property
    def extension(self) -> str:
        return f".{self.value}"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class ConversionKey:
    source: FileFormat
    target: FileFormat

    def __str__(self) -> str:
        return f"{self.source} -> {self.target}"


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class Quality(str, Enum):
    LOSSLESS = "lossless"
    HIGH = "high"
    BEST_EFFORT = "best_effort"


@dataclass(frozen=True)
class Document:
    file_id: str
    name: str
    format: FileFormat
    size: int


@dataclass(frozen=True)
class Capability:
    key: ConversionKey
    quality: Quality
    label: str
    available: bool
    reason: str = ""
