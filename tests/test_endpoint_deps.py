from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi.routing import APIRoute

from convert_tool.config.settings import Settings
from convert_tool.domain.value_objects import (
    Document,
    FileFormat,
    OcrStatus,
    OperationType,
)
from convert_tool.infrastructure import probers
from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
from convert_tool.infrastructure.ocr.runtime import RuntimeOcrEngine
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.interfaces.http.app import create_app
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.dependencies import (
    ArchiveView,
    ReadDep,
    ReadView,
    TaskControlView,
    WorkDep,
    WorkView,
)
from convert_tool.interfaces.http.routers import router

ROOT = Path(__file__).resolve().parents[1]


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
    )


def endpoint_view(route: APIRoute) -> set[type]:
    return {
        view
        for dep in route.dependant.dependencies
        if (view := getattr(dep.call, "endpoint_view", None)) is not None
    }


def resolve_view(annotated, api):
    getter = annotated.__metadata__[0].dependency
    fake_request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(container=SimpleNamespace(api=api)))
    )
    return getter(fake_request)


class StubOcrEngine:
    def __init__(self, available: bool, reason: str = "") -> None:
        self._status = OcrStatus("stub", available, reason)

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(self, document: Document):
        return ()


def test_endpoints_use_coarse_grained_views():
    routes = [route for route in router.routes if isinstance(route, APIRoute)]
    by_key = {(sorted(route.methods)[0], route.path): route for route in routes}

    assert len(by_key) == 14
    assert endpoint_view(by_key[("GET", "/metrics")]) == set()

    read_only = (
        ("GET", "/health"),
        ("GET", "/transformations"),
        ("GET", "/tasks"),
        ("GET", "/tasks/{task_id}/result"),
    )
    for key in read_only:
        assert endpoint_view(by_key[key]) == {ReadView}

    workers = (
        ("POST", "/conversions"),
        ("POST", "/ocr"),
        ("POST", "/ocr/analyze"),
        ("POST", "/ocr/pipeline"),
        ("POST", "/understand"),
        ("POST", "/operations"),
    )
    for key in workers:
        assert endpoint_view(by_key[key]) == {WorkView}

    controls = (("POST", "/tasks/{task_id}/cancel"), ("POST", "/tasks/{task_id}/resume"))
    for key in controls:
        assert endpoint_view(by_key[key]) == {TaskControlView}

    assert endpoint_view(by_key[("POST", "/tasks/archive")]) == {ArchiveView}


def test_read_view_excludes_write_dependencies(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        api = container.api
        read_view = resolve_view(ReadDep, api)
        assert set(vars(read_view)) == {
            "query_tasks",
            "list_transformations",
            "locate_result",
            "path_for_document",
        }
        assert not hasattr(read_view, "create_batch")
        assert not hasattr(read_view, "executor")

        work_view = resolve_view(WorkDep, api)
        assert work_view.create_batch is api.create_batch
        assert work_view.executor is api.executor
        assert work_view.upload_policy is api.upload_policy
        assert not hasattr(work_view, "build_archive")
    finally:
        container.close()


def test_openapi_schema_builds_with_split_dependencies(tmp_path):
    app = create_app(settings_for(tmp_path))
    try:
        paths = app.openapi()["paths"]
        assert "/api/health" in paths
        assert "/api/tasks/{task_id}/cancel" in paths
        assert "/api/transformations" in paths
    finally:
        app.state.container.close()


def test_runtime_engine_reflects_factory_output():
    current = {"engine": StubOcrEngine(False, "未安装")}
    runtime = RuntimeOcrEngine(lambda: current["engine"], ttl_seconds=0.0)

    assert runtime.status.available is False
    current["engine"] = StubOcrEngine(True, "")
    assert runtime.status.available is True
    assert runtime.recognize(Document("src", "a.pdf", FileFormat("pdf"), 1)) == ()


def test_runtime_engine_caches_within_ttl_and_refreshes():
    calls: list[int] = []

    def factory():
        calls.append(1)
        return StubOcrEngine(True, "")

    runtime = RuntimeOcrEngine(factory, ttl_seconds=60.0)
    runtime.status
    runtime.status
    assert len(calls) == 1

    runtime.refresh()
    runtime.status
    assert len(calls) == 2


def test_composition_root_uses_runtime_engine():
    source = (ROOT / "convert_tool" / "interfaces" / "http" / "container.py").read_text(
        encoding="utf-8"
    )
    assert "build_runtime_ocr_engine" in source
    assert "build_ocr_engine(" not in source


def test_factory_returns_runtime_proxy():
    engine = build_runtime_ocr_engine()
    assert isinstance(engine, RuntimeOcrEngine)
    assert engine.status.available in (True, False)


def test_operation_factory_registers_prober_for_every_capability():
    registry = build_operation_registry()
    capabilities = registry.capabilities()
    assert capabilities
    assert set(registry._probers) == {item.operation for item in capabilities}


def test_operation_registry_reflects_runtime_dependency_change(monkeypatch):
    registry = build_operation_registry()
    original = probers.module_available
    monkeypatch.setattr(
        probers, "module_available", lambda name: False if name == "PIL" else original(name)
    )
    registry.refresh()

    unavailable = registry.require(OperationType.IMAGES_TO_PDF)
    assert unavailable.available is False
    assert "Pillow" in unavailable.reason

    monkeypatch.setattr(probers, "module_available", original)
    registry.refresh()
    restored = registry.require(OperationType.IMAGES_TO_PDF)
    assert restored.available is True
