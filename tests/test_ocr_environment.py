from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from convert_tool.config.settings import Settings
from convert_tool.infrastructure.ocr import factory as ocr_factory
from convert_tool.infrastructure.ocr.engines import TesseractOcrEngine
from tests.fixtures.ocr_stub import disable_windows_ocr

ROOT = Path(__file__).resolve().parents[1]


def force_no_rapidocr(monkeypatch):
    def failing_import(name):
        raise ImportError(name)

    monkeypatch.setattr(ocr_factory.importlib, "import_module", failing_import)


def test_settings_reads_tesseract_path(monkeypatch):
    monkeypatch.setenv("CONVERT_TESSERACT_PATH", r"C:\OCR\tesseract.exe")
    assert Settings.from_env().tesseract_path == r"C:\OCR\tesseract.exe"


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

    engine = ocr_factory.build_runtime_ocr_engine(
        tesseract_path=str(executable)
    )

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
    monkeypatch.setattr(ocr_factory, "_has_pypi_tesseract", lambda: True)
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

    monkeypatch.setattr(
        ocr_factory, "build_ocr_engine", lambda *args, **kwargs: StubEngine()
    )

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
