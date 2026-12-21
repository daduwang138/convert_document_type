"""已弃用的 JSON 文件任务仓储。

仅为兼容旧配置（CONVERT_TASK_STORE=json）与首次启动迁移 tasks.json 保留；
新部署使用 SqliteTaskRepository，后续版本将移除本模块。
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from collections.abc import Sequence
from pathlib import Path

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import ConcurrentTaskUpdateError, StorageError
from convert_tool.domain.value_objects import TaskStatus

from .serialization import task_from_dict, task_to_dict

logger = logging.getLogger(__name__)


class JsonFileTaskRepository:
    """已弃用：兼容期与 tasks.json 迁移专用，不要在新代码中直接使用。"""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._items: dict[str, ConversionTask] = {}
        if not self._path.exists():
            return
        try:
            raw = self._path.read_text(encoding="utf-8")
        except OSError as error:
            # 读不到（占用 / 权限）不代表文件损坏：不动原文件，按空列表启动。
            logger.warning("读取任务文件失败，按空任务列表启动：%s", error)
            return
        try:
            self._items = {item["id"]: task_from_dict(item) for item in json.loads(raw)}
        except (ValueError, KeyError, TypeError) as error:
            # 文件确实损坏：原文件改名备份再从空列表启动，否则下一次写入会把它覆盖掉。
            backup = self._path.with_name(f"{self._path.name}.corrupt")
            try:
                os.replace(self._path, backup)
            except OSError:
                logger.warning("备份损坏的任务文件失败：%s", backup)
            logger.warning("任务文件损坏（%s），原文件已备份到 %s", error, backup)

    def _flush(self) -> None:
        payload = [task_to_dict(task) for task in self._items.values()]
        temporary = self._path.with_name(f"{self._path.name}.tmp")
        try:
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(temporary, self._path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    def add(self, task: ConversionTask) -> None:
        with self._lock:
            # 与 SQLite 仓储一致：同一 id 不得静默覆盖已有任务。
            if task.id in self._items:
                raise StorageError(f"任务 {task.id} 已存在，拒绝覆盖")
            self._items[task.id] = copy.deepcopy(task)
            self._flush()

    def get(self, task_id: str) -> ConversionTask | None:
        with self._lock:
            task = self._items.get(task_id)
            return copy.deepcopy(task) if task else None

    def update(self, task: ConversionTask, expected_version: int | None = None) -> None:
        with self._lock:
            if expected_version is not None:
                current = self._items.get(task.id)
                if current is None or current.version != expected_version:
                    raise ConcurrentTaskUpdateError(f"任务 {task.id} 已被其他操作更新，请重试")
            self._items[task.id] = copy.deepcopy(task)
            self._flush()

    def purge_terminal_versions(self, versions: Sequence[tuple[str, int]]) -> bool:
        if not versions:
            return True
        with self._lock:
            for task_id, version in versions:
                task = self._items.get(task_id)
                if (
                    task is None
                    or task.version != version
                    or task.status not in TaskStatus.terminal()
                ):
                    return False
            snapshot = {task_id: self._items[task_id] for task_id, _ in versions}
            for task_id, _ in versions:
                self._items.pop(task_id, None)
            try:
                self._flush()
            except Exception:
                self._items.update(snapshot)
                raise
            return True

    def purge(self, task_ids) -> int:
        with self._lock:
            removed = 0
            for task_id in set(task_ids):
                if self._items.pop(task_id, None) is not None:
                    removed += 1
            if removed:
                self._flush()
            return removed

    def list_all(self) -> list[ConversionTask]:
        with self._lock:
            return [copy.deepcopy(task) for task in self._items.values()]

    def list_by_ids(self, task_ids: Sequence[str]) -> list[ConversionTask]:
        with self._lock:
            return [
                copy.deepcopy(task)
                for task_id in dict.fromkeys(task_ids)
                if (task := self._items.get(task_id)) is not None
            ]

    def list_recent(self, limit: int) -> list[ConversionTask]:
        with self._lock:
            tasks = sorted(self._items.values(), key=lambda item: item.created_at, reverse=True)
            return [copy.deepcopy(task) for task in tasks[:limit]]

    def count(self) -> int:
        with self._lock:
            return len(self._items)

    def status_counts(self) -> dict[str, int]:
        with self._lock:
            counts: dict[str, int] = {}
            for task in self._items.values():
                key = task.status.value
                counts[key] = counts.get(key, 0) + 1
            return counts

    def list_active(self) -> list[ConversionTask]:
        with self._lock:
            return [
                copy.deepcopy(task)
                for task in self._items.values()
                if task.status not in TaskStatus.terminal()
            ]

    def terminal_versions_before(self, cutoff_ts: float) -> list[tuple[str, int]]:
        with self._lock:
            return [
                (task.id, task.version)
                for task in self._items.values()
                if task.status in TaskStatus.terminal() and task.updated_at.timestamp() < cutoff_ts
            ]

    def completed_since(self, cutoff_ts: float) -> list[ConversionTask]:
        with self._lock:
            return [
                copy.deepcopy(task)
                for task in self._items.values()
                if task.status is TaskStatus.COMPLETED and task.updated_at.timestamp() >= cutoff_ts
            ]
