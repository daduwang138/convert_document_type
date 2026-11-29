from __future__ import annotations

import pytest

from convert_tool.application.upload import UploadPolicy
from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import UnsupportedConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat, Quality
from convert_tool.infrastructure import probers
from convert_tool.infrastructure.converters import factory
from convert_tool.infrastructure.converters.registry import (
    ConversionRegistration,
    ConverterRegistry,
)
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.dependencies import ApiDependencies
from tests.conftest import ROOT, settings_for


class StubConverter:
    def convert(self, context) -> None:
        pass


class StubProber:
    def __init__(self, result) -> None:
        self.result = result
        self.refreshed = 0

    def __call__(self):
        return self.result

    def refresh(self):
        self.refreshed += 1
        return self.result


def test_dependency_prober_cache_and_refresh(monkeypatch):
    prober = probers.dependency_probe((("fake_module",),), "缺少 fake")
    monkeypatch.setattr(probers, "module_available", lambda name: False)
    assert prober() == (False, "缺少 fake")

    monkeypatch.setattr(probers, "module_available", lambda name: True)
    assert prober() == (False, "缺少 fake")

    assert prober.refresh() == (True, "")
    assert prober() == (True, "")


def test_registry_reflects_runtime_availability_without_restart():
    key = ConversionKey(FileFormat("txt"), FileFormat("pdf"))
    converter = StubConverter()
    prober = StubProber((False, "运行时未就绪"))
    registry = ConverterRegistry(
        [ConversionRegistration(key=key, converter=converter, quality=Quality.HIGH, label="测试")],
        {key: prober},
    )

    assert registry.find(key).available is False
    assert registry.find(key).reason == "运行时未就绪"
    with pytest.raises(UnsupportedConversionError):
        registry.resolve(key)

    prober.result = (True, "")
    registry.refresh()
    assert prober.refreshed == 1
    assert registry.find(key).available is True
    assert registry.resolve(key) is converter


def test_factory_registers_prober_for_every_capability():
    registry = factory.build_converter_registry()
    capabilities = registry.capabilities()
    assert capabilities
    assert set(registry._probers) == {item.key for item in capabilities}


def test_capabilities_endpoint_sees_runtime_dependency_change(monkeypatch, tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        original = probers.module_available
        monkeypatch.setattr(
            probers, "module_available", lambda name: False if name == "PIL" else original(name)
        )
        container.list_capabilities._catalog.refresh()
        unavailable = [
            item
            for item in container.list_capabilities.execute()
            if item.source == "pdf" and item.target == "png"
        ][0]
        assert unavailable.available is False
        assert "Pillow" in unavailable.reason

        monkeypatch.setattr(probers, "module_available", original)
        container.list_capabilities._catalog.refresh()
        restored = [
            item
            for item in container.list_capabilities.execute()
            if item.source == "pdf" and item.target == "png"
        ][0]
        assert restored.available is True
    finally:
        container.close()


def test_upload_policy_computes_byte_limits():
    policy = UploadPolicy(2, 5)
    assert policy.single_limit_bytes == 2 * 1024 * 1024
    assert policy.batch_limit_bytes == 5 * 1024 * 1024


def test_routes_use_policy_not_container_settings():
    source = (ROOT / "convert_tool" / "interfaces" / "http" / "routers.py").read_text(
        encoding="utf-8"
    )
    assert "container.settings" not in source
    assert "container.upload_policy" in source
    assert "UploadPolicy" in source


def test_api_dependencies_is_a_narrow_facade(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        api = container.api
        assert isinstance(api, ApiDependencies)
        assert api.upload_policy is container.upload_policy
        assert api.executor is container.executor
        assert api.list_capabilities is container.list_capabilities
        for internal in ("settings", "_tasks", "_storage", "_janitor", "cleanup"):
            assert not hasattr(api, internal)
    finally:
        container.close()


def test_from_env_reports_bad_integer_with_variable_name(monkeypatch):
    monkeypatch.setenv("CONVERT_PORT", "abc")
    with pytest.raises(ValueError, match="CONVERT_PORT"):
        Settings.from_env()


def test_from_env_reports_bad_float_with_variable_name(monkeypatch):
    monkeypatch.setenv("CONVERT_RENDER_ZOOM", "fast")
    with pytest.raises(ValueError, match="CONVERT_RENDER_ZOOM"):
        Settings.from_env()
