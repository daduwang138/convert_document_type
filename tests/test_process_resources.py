from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import convert_tool.infrastructure.resources as module_resources
from convert_tool.infrastructure.external import office_host
from convert_tool.infrastructure.resources import (
    LazyResource,
    ProcessResources,
    process_resources,
    reset_process_resources,
)


class _FakePool:
    def __init__(self, name: str = "pool") -> None:
        self.name = name
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


def test_lazy_resource_caches_value_and_loads_once():
    calls = {"count": 0}

    def loader():
        calls["count"] += 1
        return {"session": object()}

    slot = LazyResource("demo", loader)
    first = slot.get()
    assert first is not None
    assert slot.get() is first
    assert slot.loaded is True
    assert calls["count"] == 1


def test_lazy_resource_serializes_concurrent_loads():
    calls: list[int] = []
    started = threading.Event()
    release = threading.Event()

    def loader():
        calls.append(1)
        started.set()
        release.wait(timeout=5)
        return object()

    slot = LazyResource("slow", loader)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(slot.get) for _ in range(4)]
        assert started.wait(timeout=5)
        release.set()
        values = [future.result(timeout=5) for future in futures]

    assert len(calls) == 1
    assert all(value is values[0] for value in values)


def test_lazy_resource_remembers_unavailable_until_reset():
    calls = {"count": 0}

    def loader():
        calls["count"] += 1
        return None if calls["count"] == 1 else object()

    slot = LazyResource("optional", loader)
    assert slot.get() is None
    assert slot.get() is None  # None 表示不可用：记住结果，不重复尝试
    assert calls["count"] == 1

    slot.reset()
    assert slot.loaded is False
    assert slot.get() is not None
    assert calls["count"] == 2


def test_lazy_resource_does_not_memoize_exception():
    calls = {"count": 0}

    def loader():
        calls["count"] += 1
        if calls["count"] == 1:
            raise ImportError("模型依赖缺失")
        return "ready"

    slot = LazyResource("flaky", loader)
    with pytest.raises(ImportError):
        slot.get()
    assert slot.loaded is False
    assert slot.get() == "ready"
    assert calls["count"] == 2


def test_process_resources_shares_slot_by_name():
    resources = ProcessResources()

    first = resources.lazy("demo", lambda: "a")
    second = resources.lazy("demo", lambda: "b")
    assert first is second
    assert first.get() == "a"  # 首次注册的加载器生效


def test_process_resources_required_raises_when_unavailable():
    resources = ProcessResources()
    assert resources.required("ok", lambda: "value") == "value"
    with pytest.raises(RuntimeError, match="demo"):
        resources.required("demo", lambda: None)


def test_process_resources_office_pool_is_lazy_and_replaceable():
    resources = ProcessResources()
    pool = resources.office_pool()
    assert resources.office_pool() is pool
    assert isinstance(pool, office_host.HostPool)

    injected = _FakePool("injected")
    resources.set_office_pool(injected)  # type: ignore[arg-type]
    assert resources.office_pool() is injected
    assert injected.closed == 0

    resources.set_office_pool(None)
    assert injected.closed == 1


def test_process_resources_close_releases_pool_and_slots():
    resources = ProcessResources()
    reloads: list[int] = []

    def loader():
        reloads.append(1)
        return object()

    resources.lazy("model", loader).get()
    resources.set_office_pool(_FakePool("pool"))  # type: ignore[arg-type]
    assert reloads == [1]

    resources.close()

    resources.lazy("model", loader).get()
    assert reloads == [1, 1]  # 关闭后会话被释放，下次重新加载
    assert resources.office_pool() is not None  # 宿主池关闭后按需重建


def test_office_pool_closed_only_once_on_replace():
    resources = ProcessResources()
    first = _FakePool("first")
    resources.set_office_pool(first)  # type: ignore[arg-type]
    resources.set_office_pool(first)  # type: ignore[arg-type]
    assert first.closed == 0  # 同一个池重复设置不关闭
    resources.set_office_pool(None)
    assert first.closed == 1


def test_process_resources_singleton_and_reset():
    reset_process_resources()
    try:
        first = process_resources()
        assert process_resources() is first
        assert module_resources._DEFAULT is first

        reset_process_resources()
        second = process_resources()
        assert second is not first
        assert module_resources._DEFAULT is second
    finally:
        reset_process_resources()


def test_office_host_shared_pool_uses_process_resources():
    fake = _FakePool("fake")
    office_host.reset_pool(None)
    try:
        office_host.reset_pool(fake)  # type: ignore[arg-type]
        assert office_host.shared_pool() is fake
        assert process_resources().office_pool() is fake
    finally:
        office_host.reset_pool(None)
    assert fake.closed == 1
