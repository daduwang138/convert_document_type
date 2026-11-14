from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import BinaryIO

import pytest

from convert_tool.domain.value_objects import (
    Capability,
    ConversionKey,
    Document,
    FileFormat,
    Quality,
)


class FakeCatalog:
    def __init__(self, capabilities: list[Capability]) -> None:
        self._items = {item.key: item for item in capabilities}

    def find(self, key: ConversionKey) -> Capability | None:
        return self._items.get(key)

    def capabilities(self) -> tuple[Capability, ...]:
        return tuple(self._items.values())


class FakeStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def store_upload(self, name: str, content: BinaryIO) -> Document:
        document = Document(uuid.uuid4().hex, name, FileFormat.from_filename(name), 0)
        self.blobs[document.file_id] = content.read()
        return document

    def path_of(self, document: Document):
        raise NotImplementedError

    def read_bytes(self, document: Document) -> bytes:
        return self.blobs[document.file_id]


class FakeRunner:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[str] = []

    def run(self, task) -> Document:
        self.calls.append(task.id)
        if self.error:
            raise self.error
        return Document(task.id, f"result.{task.target_format}", task.target_format, 12)


def capability(source: str, target: str, available: bool = True) -> Capability:
    return Capability(
        key=ConversionKey(FileFormat(source), FileFormat(target)),
        quality=Quality.HIGH,
        label=f"{source} -> {target}",
        available=available,
        reason="" if available else "依赖未就绪",
    )


@pytest.fixture
def clock():
    fixed = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return lambda: fixed


@pytest.fixture
def ids():
    counter = iter(f"task-{index}" for index in range(1000))
    return lambda: next(counter)
