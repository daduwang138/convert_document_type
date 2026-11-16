from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any


class InstanceAlreadyRunningError(RuntimeError):
    pass


class SemaphoreGate:
    def __init__(self, limit: int) -> None:
        self._semaphore = threading.BoundedSemaphore(max(1, limit))

    def acquire(self) -> None:
        self._semaphore.acquire()

    def release(self) -> None:
        self._semaphore.release()


class SingleInstanceGuard:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._handle: Any = None
        self._locked = False

    @property
    def locked(self) -> bool:
        return self._locked

    def acquire(self) -> None:
        if self._locked:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.touch(exist_ok=True)
        handle = open(self._path, "r+b")
        try:
            handle.seek(0)
            if handle.read(1) == b"":
                handle.seek(0)
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                # fcntl 仅在非 Windows 分支可用，mypy 在 Windows 上无法解析其属性。
                fcntl.flock(  # type: ignore[attr-defined]
                    handle.fileno(),
                    fcntl.LOCK_EX | fcntl.LOCK_NB,  # type: ignore[attr-defined]
                )
        except OSError as error:
            handle.close()
            raise InstanceAlreadyRunningError(
                f"已有实例正在使用 {self._path.parent}，请勿重复启动；"
                "如需多实例，请为每个实例配置独立的 CONVERT_STORAGE_DIR"
            ) from error
        self._handle = handle
        self._locked = True

    def release(self) -> None:
        if not self._locked or self._handle is None:
            return
        try:
            self._handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(  # type: ignore[attr-defined]
                    self._handle.fileno(),
                    fcntl.LOCK_UN,  # type: ignore[attr-defined]
                )
        finally:
            self._handle.close()
            self._handle = None
            self._locked = False

    def __enter__(self) -> SingleInstanceGuard:
        self.acquire()
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.release()
