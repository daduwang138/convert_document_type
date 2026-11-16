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
    ConversionsDep,
    HealthDep,
    SyncOcrDep,
)
from convert_tool.interfaces.http.routers import router

ROOT = Path(__file__).resolve().parents[1]


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
    )


def dependency_fields(route: APIRoute) -> tuple[str, ...]:
    return tuple(
        name
        for dep in route.dependant.dependencies
        for name in getattr(dep.call, "endpoint_fields", ())
    )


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


def test_each_endpoint_declares_only_its_own_dependencies():
    routes = [route for route in router.routes if isinstance(route, APIRoute)]
    by_key = {(sorted(route.methods)[0], route.path): dependency_fields(route) for route in routes}

    assert len(by_key) == 14
    assert by_key[("GET", "/metrics")] == ()
    assert by_key[("GET", "/health")] == ("query_tasks",)
    assert by_key[("GET", "/transformations")] == ("list_transformations",)
    assert by_key[("POST", "/conversions")] == (
        "upload_policy",
        "executor",
        "create_batch",
        "run_batch",
    )
    assert by_key[("POST", "/tasks/{task_id}/cancel")] == ("cancel_task",)
    assert by_key[("POST", "/tasks/{task_id}/resume")] == (
        "resume_task",
        "run_batch",
    )
    assert by_key[("POST", "/tasks/archive")] == ("build_archive",)
    assert all(fields for key, fields in by_key.items() if key != ("GET", "/metrics"))
    assert all(len(fields) <= 5 for fields in by_key.values())


def test_endpoint_view_is_a_narrow_namespace(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        api = container.api
        health_view = resolve_view(HealthDep, api)
        assert vars(health_view) == {"query_tasks": api.query_tasks}
        assert not hasattr(health_view, "create_batch")

        ocr_view = resolve_view(SyncOcrDep, api)
        assert set(vars(ocr_view)) == {
            "upload_policy",
            "executor",
            "run_ocr",
            "path_for",
            "release_result",
        }
        assert not hasattr(ocr_view, "list_capabilities")
    finally:
        container.close()


def test_conversions_dep_keeps_direct_call_compatibility(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        view = resolve_view(ConversionsDep, container.api)
        assert view.create_batch is container.create_batch
        assert view.executor is container.executor
        assert view.upload_policy is container.upload_policy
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
    original = probers._has
    monkeypatch.setattr(probers, "_has", lambda name: False if name == "PIL" else original(name))
    registry.refresh()

    unavailable = registry.require(OperationType.IMAGES_TO_PDF)
    assert unavailable.available is False
    assert "Pillow" in unavailable.reason

    monkeypatch.setattr(probers, "_has", original)
    registry.refresh()
    restored = registry.require(OperationType.IMAGES_TO_PDF)
    assert restored.available is True
