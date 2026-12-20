"""运行时能力探测：把"这台机器现在能不能做某件事"收敛为可缓存的判断函数。"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from importlib.util import find_spec
from pathlib import Path

from .external.libreoffice import LibreOfficeRunner

ProbeResult = tuple[bool, str]
Prober = Callable[[], ProbeResult]

_DEFAULT_TTL = 5.0


def missing_dependency_reason(package: str, install: str) -> str:
    return f"缺少依赖 {package}，请执行: pip install {install}"


def module_available(module: str) -> bool:
    try:
        return find_spec(module) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def always_available() -> ProbeResult:
    """纯标准库能力无需外部依赖，但仍纳入统一的运行时探测契约。"""
    return (True, "")


class CachedProbe:
    """带 TTL 缓存的探针：命中锁内读取，未命中在锁外执行，慢探测不阻塞并发读者。"""

    def __init__(self, probe: Prober, ttl_seconds: float = _DEFAULT_TTL) -> None:
        self._probe = probe
        self._ttl = max(0.0, ttl_seconds)
        self._lock = threading.Lock()
        self._cached: ProbeResult | None = None
        self._checked_at = 0.0

    def __call__(self) -> ProbeResult:
        now = time.monotonic()
        with self._lock:
            if self._cached is not None and now - self._checked_at < self._ttl:
                return self._cached
        result = self._probe()
        with self._lock:
            self._cached = result
            self._checked_at = time.monotonic()
        return result

    def refresh(self) -> ProbeResult:
        """丢弃缓存并立刻重新探测；注册表在运行期依赖变化时调用。"""
        with self._lock:
            self._cached = None
        return self()


def cached_probe(probe: Prober, ttl_seconds: float = _DEFAULT_TTL) -> CachedProbe:
    return CachedProbe(probe, ttl_seconds)


def dependency_probe(
    groups: tuple[tuple[str, ...], ...],
    reason: str,
    ttl_seconds: float = _DEFAULT_TTL,
) -> Prober:
    """任一组依赖全部可用即视为就绪（组间为 or 关系）。"""

    def probe() -> ProbeResult:
        ready = any(all(module_available(module) for module in group) for group in groups)
        return (ready, "" if ready else reason)

    return cached_probe(probe, ttl_seconds)


def all_of(*probers: Prober) -> Prober:
    """全部子探针就绪才算就绪；返回第一个未就绪的原因（组内为 and 关系）。"""

    def probe() -> ProbeResult:
        for sub in probers:
            ready, reason = sub()
            if not ready:
                return (False, reason)
        return (True, "")

    return cached_probe(probe)


def libreoffice_probe(
    runner: LibreOfficeRunner | None = None,
    configured_path: str | None = None,
    ttl_seconds: float = _DEFAULT_TTL,
) -> Prober:
    """与执行器共用同一个 runner，避免探测与执行各自缓存发现结果。"""

    def probe() -> ProbeResult:
        if runner is not None:
            runner.refresh()
            if runner.configured_invalid:
                return (
                    False,
                    "配置的 LIBREOFFICE_PATH 无效（文件不存在），请检查路径",
                )
            ready = runner.available
        elif configured_path:
            ready = Path(configured_path).is_file()
            if not ready:
                return (
                    False,
                    "配置的 LIBREOFFICE_PATH 无效（文件不存在），请检查路径",
                )
        else:
            ready = LibreOfficeRunner.discover() is not None
        reason = (
            ""
            if ready
            else (
                "未检测到 LibreOffice。可用 WPS / Microsoft Office 打开该文件另存为 PDF；"
                "或安装 LibreOffice 后重启，或用环境变量 LIBREOFFICE_PATH 指定 soffice 路径"
            )
        )
        return (ready, reason)

    return cached_probe(probe, ttl_seconds)
