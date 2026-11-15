from __future__ import annotations

import time
from importlib.util import find_spec
from pathlib import Path
from typing import Callable

from ..external.libreoffice import LibreOfficeRunner

ProbeResult = tuple[bool, str]
Prober = Callable[[], ProbeResult]


def _has(module: str) -> bool:
    try:
        return find_spec(module) is not None
    except (ImportError, ValueError, AttributeError):
        return False


class DependencyProber:
    def __init__(
        self,
        groups: tuple[tuple[str, ...], ...],
        reason: str,
        ttl_seconds: float = 5.0,
    ) -> None:
        self._groups = groups
        self._reason = reason
        self._ttl = ttl_seconds
        self._checked_at = 0.0
        self._cached: ProbeResult | None = None

    def __call__(self) -> ProbeResult:
        now = time.monotonic()
        if self._cached is not None and now - self._checked_at < self._ttl:
            return self._cached
        ready = any(all(_has(module) for module in group) for group in self._groups)
        self._cached = (ready, "" if ready else self._reason)
        self._checked_at = now
        return self._cached

    def refresh(self) -> ProbeResult:
        self._cached = None
        return self()


class LibreOfficeProber:
    def __init__(
        self, configured_path: str | None = None, ttl_seconds: float = 5.0
    ) -> None:
        self._configured_path = configured_path
        self._ttl = ttl_seconds
        self._checked_at = 0.0
        self._cached: ProbeResult | None = None

    def __call__(self) -> ProbeResult:
        now = time.monotonic()
        if self._cached is not None and now - self._checked_at < self._ttl:
            return self._cached
        if self._configured_path:
            ready = Path(self._configured_path).is_file()
            reason = (
                "" if ready
                else "配置的 LIBREOFFICE_PATH 无效（文件不存在），请检查路径"
            )
        else:
            ready = LibreOfficeRunner._discover() is not None
            reason = (
                "" if ready
                else "未检测到 LibreOffice，请安装后启动，或通过环境变量 LIBREOFFICE_PATH 指定 soffice 路径"
            )
        self._cached = (ready, reason)
        self._checked_at = now
        return self._cached

    def refresh(self) -> ProbeResult:
        self._cached = None
        return self()
