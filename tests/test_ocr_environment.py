from __future__ import annotations

import os
import subprocess
import sys

from convert_tool.config.settings import Settings
from convert_tool.infrastructure.ocr import factory as ocr_factory
from convert_tool.infrastructure.ocr.engines import TesseractOcrEngine
from tests.conftest import ROOT
from tests.fixtures.ocr_stub import disable_windows_ocr


def force_no_rapidocr(monkeypatch):
    def failing_import(name):
        raise ImportError(name)

    monkeypatch.setattr(ocr_factory.importlib, "import_module", failing_import)


def test_settings_reads_tesseract_path(monkeypatch):
    monkeypatch.setenv("CONVERT_TESSERACT_PATH", r"C:\OCR\tesseract.exe")
    assert Settings.from_env().tesseract_path == r"C:\OCR\tesseract.exe"


def test_settings_reads_ocr_workers(monkeypatch):
    monkeypatch.setenv("CONVERT_OCR_WORKERS", "2")
    assert Settings.from_env().ocr_workers == 2


def test_ocr_workers_default_is_serial(monkeypatch):
    from convert_tool.infrastructure.ocr import engines

    monkeypatch.delenv("CONVERT_OCR_WORKERS", raising=False)
    assert engines.default_ocr_workers() == 1
    monkeypatch.setenv("CONVERT_OCR_WORKERS", "3")
    assert engines.default_ocr_workers() == 3
    monkeypatch.setenv("CONVERT_OCR_WORKERS", "99")
    assert engines.default_ocr_workers() == 8
    monkeypatch.setenv("CONVERT_OCR_WORKERS", "abc")
    assert engines.default_ocr_workers() == 1


def test_rapidocr_engine_is_reused_across_tasks(monkeypatch):
    """OCR 引擎必须进程级复用，否则每个任务都要重新加载一次模型。"""
    from convert_tool.infrastructure.ocr import engines
    from convert_tool.infrastructure.resources import reset_process_resources

    calls: list[int] = []

    def loader():
        calls.append(1)
        return object()

    reset_process_resources()
    monkeypatch.setattr(engines, "_load_rapidocr", loader)
    try:
        first = engines.rapidocr_engine()
        assert engines.rapidocr_engine() is first
        assert calls == [1]
    finally:
        reset_process_resources()


def test_explicit_tesseract_path_is_used(tmp_path, monkeypatch):
    force_no_rapidocr(monkeypatch)
    executable = tmp_path / "tesseract.bin"
    executable.write_bytes(b"placeholder")

    engine = ocr_factory.build_ocr_engine(tesseract_path=str(executable))

    assert isinstance(engine, TesseractOcrEngine)
    assert engine._executable == str(executable)
    assert engine.status.available is True
    assert engine.status.engine == "tesseract"


def test_runtime_engine_honors_configured_path(tmp_path, monkeypatch):
    force_no_rapidocr(monkeypatch)
    executable = tmp_path / "tesseract.bin"
    executable.write_bytes(b"placeholder")

    engine = ocr_factory.build_runtime_ocr_engine(tesseract_path=str(executable))

    assert engine.status.available is True
    assert engine.status.engine == "tesseract"


def test_invalid_tesseract_path_is_reported(monkeypatch):
    force_no_rapidocr(monkeypatch)
    monkeypatch.setattr(ocr_factory.shutil, "which", lambda name: None)
    disable_windows_ocr(monkeypatch, ocr_factory)
    missing = r"C:\definitely\missing\tesseract.exe"

    engine = ocr_factory.build_ocr_engine(tesseract_path=missing)

    assert engine.status.available is False
    assert "CONVERT_TESSERACT_PATH" in engine.status.reason
    assert missing in engine.status.reason


def test_pypi_tesseract_mismatch_is_called_out(monkeypatch):
    force_no_rapidocr(monkeypatch)
    monkeypatch.setattr(ocr_factory.shutil, "which", lambda name: None)
    monkeypatch.setattr(ocr_factory, "pypi_tesseract_installed", lambda: True)
    disable_windows_ocr(monkeypatch, ocr_factory)

    reason = ocr_factory.build_ocr_engine().status.reason

    assert "它不是 OCR 引擎" in reason
    assert "pip install Tesseract" in reason
    assert "pip uninstall tesseract" in reason


def test_unavailable_reason_contains_install_guidance():
    reason = ocr_factory.UNAVAILABLE_REASON
    assert "UB-Mannheim.TesseractOCR" in reason
    assert "CONVERT_TESSERACT_PATH" in reason
    assert "chi_sim" in reason


def test_smoke_test_passes_with_available_engine(monkeypatch):
    from types import SimpleNamespace

    from convert_tool import doctor
    from convert_tool.domain.value_objects import (
        CoordinateSpace,
        OcrGeometry,
        OcrPage,
    )

    page = OcrPage(
        0,
        ("OCR SMOKE 123",),
        (),
        OcrGeometry(2.0, CoordinateSpace.IMAGE_PIXEL),
    )

    class StubEngine:
        status = SimpleNamespace(available=True)

        def recognize(self, document):
            return (page,)

    monkeypatch.setattr(ocr_factory, "build_ocr_engine", lambda *args, **kwargs: StubEngine())

    assert doctor.smoke_test() == 0


def test_doctor_smoke_reports_explicit_outcome():
    environment = {
        **os.environ,
        "CONVERT_TESSERACT_PATH": "",
        "PYTHONIOENCODING": "utf-8",
    }
    result = subprocess.run(
        [sys.executable, "-m", "convert_tool.doctor", "--smoke"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        cwd=ROOT,
        env=environment,
    )

    assert result.returncode in (0, 1, 2)
    assert "烟雾测试" in result.stdout
    if result.returncode == 0:
        assert "识别文本" in result.stdout
    else:
        assert "跳过烟雾测试" in result.stdout or "未通过" in result.stdout


def test_doctor_diagnoses_current_environment():
    environment = {
        **os.environ,
        "CONVERT_TESSERACT_PATH": "",
        "PYTHONIOENCODING": "utf-8",
    }
    result = subprocess.run(
        [sys.executable, "-m", "convert_tool.doctor"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        cwd=ROOT,
        env=environment,
    )

    assert result.returncode == 0
    assert "== convert_tool 环境诊断 ==" in result.stdout
    assert "PyPI 'tesseract' 包" in result.stdout
    assert "OCR 引擎:" in result.stdout
    assert "LibreOffice:" in result.stdout
    if "available=False" in result.stdout:
        assert "winget install -e --id UB-Mannheim.TesseractOCR" in result.stdout


def test_tesseract_language_probe_parses_stdout_and_stderr(monkeypatch):
    from types import SimpleNamespace

    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(
            stdout="List of available languages (3):\neng\nchi_sim\nchi_sim\n",
            stderr="jpn\n",
        )

    monkeypatch.setattr(ocr_factory.subprocess, "run", fake_run)
    assert ocr_factory.tesseract_installed_languages("tesseract") == ("eng", "chi_sim", "jpn")
    assert ocr_factory.tesseract_languages("tesseract") == ("chi_sim", "eng")
    assert calls == [["tesseract", "--list-langs"], ["tesseract", "--list-langs"]]


def test_tesseract_missing_requested_language_falls_back_with_note(tmp_path, monkeypatch):
    force_no_rapidocr(monkeypatch)
    executable = tmp_path / "tesseract.bin"
    executable.write_bytes(b"placeholder")
    monkeypatch.setattr(
        ocr_factory, "tesseract_installed_languages", lambda path: ("eng", "chi_sim")
    )

    engine = ocr_factory.build_ocr_engine(languages=("jpn", "eng"), tesseract_path=str(executable))

    assert isinstance(engine, TesseractOcrEngine)
    assert engine._languages == ("eng",)
    assert "已安装: eng+chi_sim" in engine.status.reason
    assert "jpn 未安装" in engine.status.reason
    assert "已回退到 eng" in engine.status.reason


def test_ocr_backend_selection_and_validation(monkeypatch):
    monkeypatch.setenv("CONVERT_OCR_BACKEND", "windows")
    settings = Settings.from_env()
    assert settings.ocr_backend == "windows"

    engine = ocr_factory.build_ocr_engine(backend="windows")
    assert engine.status.available is True
    assert engine.status.engine in ("windows-media-ocr", "rapidocr-onnxruntime", "tesseract")

    monkeypatch.setenv("CONVERT_OCR_BACKEND", "bogus")
    import pytest

    with pytest.raises(ValueError, match="ocr_backend"):
        Settings.from_env()
