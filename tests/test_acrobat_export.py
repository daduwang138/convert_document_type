"""Acrobat COM 导出适配器与 PDF→Word 对照的离线测试。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tools import acrobat_export


def test_find_acrobat_executable_respects_override(tmp_path):
    executable = tmp_path / "Acrobat.exe"
    executable.write_bytes(b"fake")
    assert acrobat_export.find_acrobat_executable(executable) == executable
    assert acrobat_export.find_acrobat_executable(tmp_path / "missing.exe") is None


def test_export_requires_acrobat(monkeypatch, tmp_path):
    monkeypatch.setattr(acrobat_export, "find_acrobat_executable", lambda _path=None: None)
    with pytest.raises(acrobat_export.AcrobatExportError, match="未检测到可用 Adobe Acrobat"):
        acrobat_export.export_pdf_to_docx(tmp_path / "in.pdf", tmp_path / "out.docx")


def test_export_runs_vbscript_and_produces_docx(monkeypatch, tmp_path):
    executable = tmp_path / "Acrobat.exe"
    executable.write_bytes(b"fake")
    source = tmp_path / "in.pdf"
    source.write_bytes(b"%PDF")
    target = tmp_path / "out.docx"
    calls: list[tuple[list[str], dict]] = []

    def fake_run(command, **kwargs):
        calls.append((list(command), kwargs))
        script = Path(command[2])
        assert script.suffix == ".vbs"
        assert script.read_text(encoding="ascii").count("com.adobe.acrobat.docx") == 1
        Path(command[4]).write_bytes(b"PK-docx")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(acrobat_export.shutil, "which", lambda _name: "cscript")
    monkeypatch.setattr(acrobat_export.subprocess, "run", fake_run)
    acrobat_export.export_pdf_to_docx(source, target, executable=executable, timeout=5)
    assert target.read_bytes() == b"PK-docx"
    assert len(calls) == 1
    assert calls[0][0][0] == "cscript"
    assert calls[0][1]["timeout"] == 5


def test_export_reports_script_failure(monkeypatch, tmp_path):
    executable = tmp_path / "Acrobat.exe"
    executable.write_bytes(b"fake")

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(
            command, 4, stdout="save_failed:80020005:type mismatch\r\n", stderr=""
        )

    monkeypatch.setattr(acrobat_export.shutil, "which", lambda _name: "cscript")
    monkeypatch.setattr(acrobat_export.subprocess, "run", fake_run)
    with pytest.raises(acrobat_export.AcrobatExportError, match="save_failed"):
        acrobat_export.export_pdf_to_docx(
            tmp_path / "in.pdf", tmp_path / "out.docx", executable=executable
        )


def test_export_reports_timeout(monkeypatch, tmp_path):
    executable = tmp_path / "Acrobat.exe"
    executable.write_bytes(b"fake")

    def fake_run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs.get("timeout", 0))

    monkeypatch.setattr(acrobat_export.shutil, "which", lambda _name: "cscript")
    monkeypatch.setattr(acrobat_export.subprocess, "run", fake_run)
    with pytest.raises(acrobat_export.AcrobatExportError, match="超时"):
        acrobat_export.export_pdf_to_docx(
            tmp_path / "in.pdf", tmp_path / "out.docx", executable=executable, timeout=3
        )


def test_pdf_word_benchmark_skips_without_acrobat(monkeypatch):
    from tools.competitive_benchmark import benchmark_pdf_word

    monkeypatch.setattr(acrobat_export, "find_acrobat_executable", lambda _path=None: None)
    result = benchmark_pdf_word()
    assert result["cases"] == []
    assert "未检测到" in result["competitor"]
