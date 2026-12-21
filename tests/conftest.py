from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

import pytest

from convert_tool.config.settings import Settings
from convert_tool.domain.value_objects import (
    BlobRef,
    Capability,
    ConversionKey,
    Document,
    FileFormat,
    Quality,
)

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def web_app_source() -> str:
    """按 index.html 的加载顺序拼接全部 app*.js 页面脚本，供静态契约测试使用。"""
    web = ROOT / "web"
    index = (web / "index.html").read_text(encoding="utf-8")
    names = re.findall(r'/static/(app[^"?]*\.js)(?:\?[^"]*)?', index)
    assert names, "index.html 未加载任何 app*.js"
    return "\n".join((web / name).read_text(encoding="utf-8") for name in names)


def settings_for(tmp_path: Path, **overrides) -> Settings:
    """测试用配置：临时存储目录 + 关闭浏览器，可按需覆盖任意字段。"""
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
        **overrides,
    )


class FakeCatalog:
    def __init__(self, capabilities: list[Capability]) -> None:
        self._items = {item.key: item for item in capabilities}

    def find(self, key: ConversionKey) -> Capability | None:
        return self._items.get(key)

    def capabilities(self) -> tuple[Capability, ...]:
        return tuple(self._items.values())


class FakeStorage:
    def __init__(self, fail_at: int | None = None) -> None:
        self.blobs: dict[str, bytes] = {}
        self.discarded: list[str] = []
        self.fail_at = fail_at
        self.calls = 0

    def store_upload(self, name: str, content: BinaryIO) -> Document:
        self.calls += 1
        if self.fail_at == self.calls:
            raise OSError("模拟写盘失败")
        content.seek(0)
        data = content.read()
        document = Document(uuid.uuid4().hex, name, FileFormat.from_filename(name), len(data))
        self.blobs[document.file_id] = data
        return document

    def path_of(self, document: Document):
        raise NotImplementedError

    def allocate_result(self, task_id: str, target: FileFormat) -> BlobRef:
        return BlobRef(f"{task_id}{target.extension}")

    def read_bytes(self, document: Document) -> bytes:
        return self.blobs[document.file_id]

    def discard(self, document: Document) -> None:
        self.blobs.pop(document.file_id, None)
        self.discarded.append(document.file_id)

    def publish_result(self, task_id: str, source_name: str, target: FileFormat) -> Document:
        return Document(task_id, f"{Path(source_name).stem}{target.extension}", target, 1)

    def validate_result(self, path: Path) -> None:
        return None

    def release_result(self, path: Path) -> None:
        return None

    def exists(self, document: Document) -> bool:
        return document.file_id in self.blobs

    def purge_stale(self, max_age_seconds, protected_ids=None) -> int:
        return 0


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
    return lambda: NOW


@pytest.fixture
def ids():
    counter = iter(f"task-{index}" for index in range(1000))
    return lambda: next(counter)
