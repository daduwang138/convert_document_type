from __future__ import annotations

import os
from pathlib import Path

from convert_tool.config.settings import Settings, auto_concurrency
from convert_tool.infrastructure.auth import validate_binding
from convert_tool.infrastructure.external.libreoffice import LibreOfficeRunner


def test_storage_dir_is_configurable_not_hardcoded(monkeypatch, tmp_path):
    monkeypatch.setenv("CONVERT_STORAGE_DIR", str(tmp_path / "custom-store"))
    settings = Settings.from_env()
    assert settings.storage_dir == tmp_path / "custom-store"


def test_binding_validation_is_platform_independent():
    validate_binding(Settings(Path("/x"), Path("/y"), host="127.0.0.1"))
    validate_binding(Settings(Path("/x"), Path("/y"), host="::1"))
    validate_binding(
        Settings(Path("/x"), Path("/y"), host="0.0.0.0", api_token="t")
    )


def test_concurrency_varies_with_cpu(monkeypatch):
    for cpus, expected in ((1, 1), (2, 1), (4, 2), (8, 4), (32, 5)):
        monkeypatch.setattr(os, "cpu_count", lambda c=cpus: c)
        assert auto_concurrency() == expected


def test_explicit_libreoffice_path_works_on_any_platform(tmp_path):
    fake = tmp_path / "soffice"
    fake.write_text("stub", encoding="utf-8")
    runner = LibreOfficeRunner(str(fake))
    assert runner.available is True
    assert runner.executable == str(fake)


def test_invalid_libreoffice_path_is_reported(tmp_path):
    missing = tmp_path / "missing" / "soffice"
    runner = LibreOfficeRunner(str(missing))
    assert runner.configured_invalid is True
