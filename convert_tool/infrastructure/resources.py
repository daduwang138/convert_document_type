"""进程级共享资源的唯一归属：Office 常驻宿主池与重型模型会话。

这些资源加载 / 拉起昂贵，必须在进程内复用（RapidOCR、表格结构 ONNX 会话、pix2tex 公式
模型、Office 宿主进程池），但它们持有子进程、模型会话与线程锁，生命周期又不属于任何一次
转换或一个容器。过去它们以模块级全局变量散落在 office_host / ocr.engines /
tables.learned_table / tables.tableformer / analysis.recognizers / converters.page_guard
六处，各自一套锁、失败标记与日志去重。

现在集中到 :class:`ProcessResources`：

- 模型会话用 :class:`LazyResource` 槽统一懒加载：成功缓存，``None`` 视为不可用并记住
  （加载器只需在返回 ``None`` 前记一次日志），异常不记忆并原样抛出；
- Office 宿主池由 ``office_pool()`` 首次使用时创建，``close()`` 时关闭；
- ``close()`` 关闭宿主池并释放已加载的会话，``reset_process_resources()`` 丢弃进程默认
  实例（测试隔离用），进程退出时 ``atexit`` 自动关闭。

需要跨进程隔离的测试可以构造独立的 ``ProcessResources`` 实例。
"""

from __future__ import annotations

import atexit
import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .external.office_host import HostPool

logger = logging.getLogger(__name__)


class LazyResource:
    """线程安全的一次性懒加载槽。

    ``loader`` 返回 ``None`` 表示资源不可用：结果会被记住，之后直接返回 ``None``，
    不再重复尝试；``loader`` 抛异常时不记忆，异常原样抛给调用方。
    """

    def __init__(self, name: str, loader: Callable[[], Any | None]) -> None:
        self._name = name
        self._loader = loader
        self._lock = threading.Lock()
        self._loaded = False
        self._value: Any = None

    @property
    def name(self) -> str:
        return self._name

    @property
    def loaded(self) -> bool:
        return self._loaded

    def get(self) -> Any:
        if self._loaded:
            return self._value
        with self._lock:
            if not self._loaded:
                value = self._loader()
                self._value = value
                self._loaded = True
            return self._value

    def reset(self) -> None:
        with self._lock:
            self._loaded = False
            self._value = None


class ProcessResources:
    """进程级共享资源的归属对象：创建、失败记忆、关闭与重置都只有这一个入口。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._slots: dict[str, LazyResource] = {}
        self._office_pool: HostPool | None = None

    def lazy(self, name: str, loader: Callable[[], Any | None]) -> LazyResource:
        """按名字取（或首次注册）一个懒加载槽；同一名字全进程共用一个槽。"""
        with self._lock:
            slot = self._slots.get(name)
            if slot is None:
                slot = LazyResource(name, loader)
                self._slots[name] = slot
            return slot

    def required(self, name: str, loader: Callable[[], Any]) -> Any:
        """取必须可用的资源（如 OCR 引擎、Office 渲染引擎）；不可用时直接抛错。"""
        value = self.lazy(name, loader).get()
        if value is None:
            raise RuntimeError(f"进程级资源 {name} 不可用")
        return value

    def office_pool(self) -> HostPool:
        """Office 常驻宿主池：首次使用时创建，随后全进程复用。"""
        with self._lock:
            if self._office_pool is None:
                from .external.office_host import HostPool

                self._office_pool = HostPool()
            return self._office_pool

    def set_office_pool(self, pool: HostPool | None) -> None:
        """替换宿主池（测试注入或切换配置）；旧的池会被关闭。"""
        with self._lock:
            previous, self._office_pool = self._office_pool, pool
        if previous is not None and previous is not pool:
            previous.close()

    def close(self) -> None:
        """关闭宿主池并释放已加载的会话；之后仍可按需重新懒加载。"""
        with self._lock:
            pool, self._office_pool = self._office_pool, None
            slots = list(self._slots.values())
        if pool is not None:
            pool.close()
        for slot in slots:
            slot.reset()


_DEFAULT_LOCK = threading.Lock()
_DEFAULT: ProcessResources | None = None


def process_resources() -> ProcessResources:
    """进程内共享的资源归属对象（单例）；每个进程只有一个。"""
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is None:
            _DEFAULT = ProcessResources()
            atexit.register(_close_default)
        return _DEFAULT


def reset_process_resources() -> None:
    """关闭并丢弃默认实例（测试隔离 / 进程内切换配置）；下次调用重新创建。"""
    global _DEFAULT
    with _DEFAULT_LOCK:
        previous, _DEFAULT = _DEFAULT, None
    if previous is not None:
        previous.close()


def _close_default() -> None:
    with _DEFAULT_LOCK:
        instance = _DEFAULT
    if instance is None:
        return
    try:
        instance.close()
    except Exception:  # pragma: no cover - 进程退出阶段尽力而为
        logger.debug("关闭进程级共享资源失败", exc_info=True)
