"""Office → PDF 的 WPS / Microsoft Office COM 兜底：探测、脚本生成与失败映射。

真实转换只在装了 Office / WPS 的 Windows 上跑，其余环境 skip——CI 上没有 Word，
不能写成必然失败。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import FileFormat
from convert_tool.infrastructure.external import office_com
from convert_tool.infrastructure.external.office_com import OfficeComRunner, family_for


@pytest.mark.parametrize(
    ("suffix", "family"),
    [
        ("doc", "word"),
        ("docx", "word"),
        ("odt", "word"),
        ("rtf", "word"),
        ("xls", "excel"),
        ("xlsx", "excel"),
        ("ppt", "ppt"),
        ("pptx", "ppt"),
        ("pdf", None),
        ("txt", None),
        ("png", None),
    ],
)
def test_family_mapping(suffix: str, family: str | None):
    assert family_for(FileFormat(suffix)) == family


def test_non_windows_has_no_office(monkeypatch):
    monkeypatch.setattr(office_com.os, "name", "posix")
    runner = OfficeComRunner()
    assert runner.available is False
    assert runner.supports(FileFormat("docx")) is False
    with pytest.raises(ConversionError, match="未检测到"):
        runner.convert_to(Path("a.docx"), Path("a.pdf"), FileFormat("pdf"))


def test_office_com_can_be_disabled_by_env(monkeypatch):
    """CONVERT_OFFICE_COM=0 用于在任意机器上复现「没有 Office」的降级表现。"""
    monkeypatch.setattr(office_com, "_progid_registered", lambda progid: True)
    monkeypatch.setenv("CONVERT_OFFICE_COM", "0")

    runner = OfficeComRunner()

    assert runner.available is False
    assert runner.supports(FileFormat("docx")) is False
    assert "已按配置禁用" in runner.describe()


def test_refresh_keeps_only_registered_families(monkeypatch):
    registered = {"Word.Application", "KWPP.Application"}
    monkeypatch.setattr(office_com, "_progid_registered", lambda progid: progid in registered)

    runner = OfficeComRunner()

    assert runner.available is True
    assert runner.supports(FileFormat("docx")) is True
    assert runner.supports(FileFormat("pptx")) is True
    assert runner.supports(FileFormat("xlsx")) is False
    assert "Word.Application" in runner.describe()
    assert "KWPP.Application" in runner.describe()


def test_unsupported_source_raises(tmp_path):
    runner = OfficeComRunner()
    runner._progids = {"word": "Word.Application"}
    with pytest.raises(ConversionError, match="不支持用 Office 导出"):
        runner.convert_to(tmp_path / "a.csv", tmp_path / "a.pdf", FileFormat("pdf"))


class _Completed:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_convert_writes_utf8_bom_script_and_trusts_output(tmp_path, monkeypatch):
    """Office 退出时常抛 RPC 错误（退出码非 0），只要产物在就算成功。"""
    monkeypatch.setenv("CONVERT_OFFICE_HOST", "0")  # 这条只测一次性进程路径
    monkeypatch.setattr(office_com, "_progid_registered", lambda p: p == "Word.Application")
    runner = OfficeComRunner()
    source = tmp_path / "输入 文档.docx"
    source.write_bytes(b"x")
    target = tmp_path / "输出 文档.pdf"
    captured: dict[str, object] = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        script_path = Path(command[-1])
        captured["raw"] = script_path.read_bytes()
        captured["script"] = script_path.read_text(encoding="utf-8-sig")
        target.write_bytes(b"%PDF-1.7")
        return _Completed(returncode=1, stderr="The remote procedure call failed.")

    monkeypatch.setattr(office_com.subprocess, "run", fake_run)

    runner.convert_to(source, target, FileFormat("pdf"))

    assert captured["raw"].startswith(b"\xef\xbb\xbf")  # PowerShell 5.1 需 BOM 才认 UTF-8
    assert "ExportAsFixedFormat" in str(captured["script"])
    assert str(source.resolve()) in str(captured["script"])
    assert str(target.resolve()) in str(captured["script"])
    assert captured["command"][0] == "powershell.exe"
    assert not list(tmp_path.glob(".office_com_*.ps1"))


def test_convert_failure_reports_first_error_line(tmp_path, monkeypatch):
    monkeypatch.setenv("CONVERT_OFFICE_HOST", "0")
    monkeypatch.setattr(office_com, "_progid_registered", lambda p: p == "Word.Application")
    runner = OfficeComRunner()
    source = tmp_path / "a.docx"
    source.write_bytes(b"x")

    def fake_run(command, **kwargs):
        return _Completed(returncode=1, stderr="\n  Automation server can't create object  \n")

    monkeypatch.setattr(office_com.subprocess, "run", fake_run)

    with pytest.raises(ConversionError) as error:
        runner.convert_to(source, tmp_path / "a.pdf", FileFormat("pdf"))
    assert "Office 导出 PDF 失败" in str(error.value)
    assert "Automation server can't create object" in str(error.value)
    assert not list(tmp_path.glob(".office_com_*.ps1"))


def test_timeout_is_reported_as_conversion_error(tmp_path, monkeypatch):
    monkeypatch.setenv("CONVERT_OFFICE_HOST", "0")
    monkeypatch.setattr(office_com, "_progid_registered", lambda p: p == "Word.Application")
    runner = OfficeComRunner(timeout=3)
    source = tmp_path / "a.docx"
    source.write_bytes(b"x")

    def fake_run(command, **kwargs):
        raise office_com.subprocess.TimeoutExpired(cmd="powershell.exe", timeout=3)

    monkeypatch.setattr(office_com.subprocess, "run", fake_run)

    with pytest.raises(ConversionError, match="超时"):
        runner.convert_to(source, tmp_path / "a.pdf", FileFormat("pdf"))
    assert runner.timeout == 3


def test_engine_prefers_libreoffice_then_falls_back(monkeypatch, tmp_path):
    """LibreOffice 失败要自动落到 Office，而不是把错误抛给用户。"""
    from convert_tool.infrastructure.external.office_engine import OfficeEngine

    class FakeLibre:
        available = True
        configured_invalid = False
        executable = "soffice"

        def refresh(self) -> bool:
            return True

        def convert_to(self, source, target_path, target):
            raise ConversionError("LibreOffice 转换失败: boom")

    class FakeCom:
        available = True

        def refresh(self) -> bool:
            return True

        def supports(self, source):
            return True

        def describe(self) -> str:
            return "fake"

        def convert_to(self, source, target_path, target):
            Path(target_path).write_bytes(b"%PDF-1.7")

    engine = OfficeEngine(FakeLibre(), FakeCom())  # type: ignore[arg-type]
    source = tmp_path / "a.docx"
    source.write_bytes(b"x")
    target = tmp_path / "a.pdf"

    engine.convert_to(source, target, FileFormat("pdf"))

    assert target.exists()


def test_engine_reports_both_backends(monkeypatch, tmp_path):
    from convert_tool.infrastructure.external.office_engine import OfficeEngine

    class FakeLibre:
        available = False
        configured_invalid = False
        executable = None

        def refresh(self) -> bool:
            return False

        def convert_to(self, source, target_path, target):
            raise AssertionError("不可用时不应被调用")

    class FakeCom:
        available = False

        def refresh(self) -> bool:
            return False

        def supports(self, source):
            return False

        def describe(self) -> str:
            return "未检测到 Microsoft Office / WPS"

        def convert_to(self, source, target_path, target):
            raise AssertionError("不可用时不应被调用")

    engine = OfficeEngine(FakeLibre(), FakeCom())  # type: ignore[arg-type]
    assert engine.available is False
    assert engine.supports(FileFormat("docx")) is False
    with pytest.raises(
        ConversionError, match=r"WPS.*Microsoft Office.*LibreOffice.*安装后重新启动"
    ):
        engine.convert_to(tmp_path / "a.docx", tmp_path / "a.pdf", FileFormat("pdf"))


@pytest.mark.skipif(sys.platform != "win32", reason="Office COM 只在 Windows 可用")
def test_real_word_export_end_to_end(tmp_path):
    """装了 WPS / Office 的 Windows 上真跑一次；没有就 skip，不写假断言。"""
    runner = OfficeComRunner()
    if not runner.supports(FileFormat("docx")):
        pytest.skip("本机未检测到 Microsoft Office / WPS")

    docx = pytest.importorskip("docx")
    pymupdf = pytest.importorskip("pymupdf")

    document = docx.Document()
    document.add_paragraph("Office COM 端到端测试 COM-E2E-MARKER")
    source = tmp_path / "in.docx"
    document.save(source)
    target = tmp_path / "out.pdf"

    try:
        runner.convert_to(source, target, FileFormat("pdf"))
    except ConversionError as error:
        # 注册表残留但 COM 类未注册（80040154）：环境损坏而非代码回归
        if re.search(r"80040154|没有注册类|REGDB_E_CLASSNOTREG", str(error)):
            pytest.skip("Office COM 注册损坏或受限（80040154）")
        raise

    assert target.stat().st_size > 1000
    text = "".join(page.get_text() for page in pymupdf.open(target))
    assert "COM-E2E-MARKER" in text


def test_is_wps_reads_com_server_path_not_progid_name(monkeypatch):
    """WPS 也注册 Word.Application：要靠 CLSID\\LocalServer32 的可执行路径分辨。"""

    class FakeKey:
        def __init__(self, value):
            self.value = value

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def fake_open(_root, subkey):
        if subkey == r"Word.Application\CLSID":
            return FakeKey("{000209FF-0000-0000-C000-000000000046}")
        if subkey == r"CLSID\{000209FF-0000-0000-C000-000000000046}\LocalServer32":
            return FakeKey(r'"D:\Kingsoft\WPS Office\12.1\office6\wps.exe" /Automation')
        raise OSError

    def fake_query(key, _name):
        return (key.value, 1)

    winreg = pytest.importorskip("winreg")

    monkeypatch.setattr(office_com.os, "name", "nt")
    monkeypatch.setattr(winreg, "OpenKey", fake_open)
    monkeypatch.setattr(winreg, "QueryValueEx", fake_query)

    assert office_com._progid_is_wps("Word.Application") is True


def test_runner_is_wps_uses_progid_for_family(monkeypatch):
    runner = OfficeComRunner()
    runner._progids = {"word": "Word.Application"}
    monkeypatch.setattr(office_com, "_progid_is_wps", lambda progid: progid == "Word.Application")

    assert runner.progid_for(FileFormat("docx")) == "Word.Application"
    assert runner.is_wps(FileFormat("docx")) is True
    assert runner.is_wps(FileFormat("png")) is False
