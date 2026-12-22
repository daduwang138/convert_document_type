"""Adobe Acrobat 桌面版 COM 导出适配器（仅用于外部对照基准）。

Acrobat 没有原生命令行 PDF→Word 导出参数；官方脚本接口是打开文档后通过
``PDDoc.GetJSObject().SaveAs(path, "com.adobe.acrobat.docx")`` 触发。本模块用
Windows 自带 ``cscript`` 执行一段内嵌 VBScript 调用 COM，不引入额外运行时依赖。
转换只使用本机已安装并授权的 Acrobat，不进入 convert_tool 的运行链路。
"""

from __future__ import annotations

import csv
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class AcrobatExportError(RuntimeError):
    """Acrobat COM 导出失败。"""


_VBS_SCRIPT = r"""Option Explicit
On Error Resume Next
Dim av, pd, js, src, dst, failed
src = WScript.Arguments(0)
dst = WScript.Arguments(1)
failed = False
Set av = CreateObject("AcroExch.AVDoc")
If Err.Number <> 0 Then
  WScript.Echo "create_failed:" & Hex(Err.Number)
  WScript.Quit 2
End If
If Not av.Open(src, "") Then
  WScript.Echo "open_failed"
  WScript.Quit 3
End If
Set pd = av.GetPDDoc()
If Err.Number <> 0 Then
  WScript.Echo "pddoc_failed:" & Hex(Err.Number)
  failed = True
End If
If Not failed Then
  Set js = pd.GetJSObject()
  If Err.Number <> 0 Then
    WScript.Echo "jsobject_failed:" & Hex(Err.Number)
    failed = True
  End If
End If
If Not failed Then
  Err.Clear
  js.SaveAs dst, "com.adobe.acrobat.docx"
  If Err.Number <> 0 Then
    WScript.Echo "save_failed:" & Hex(Err.Number) & ":" & Err.Description
    failed = True
  End If
End If
If Not failed Then
  pd.Close
  av.Close True
Else
  Err.Clear
  pd.Close
  Err.Clear
  av.Close True
End If
If failed Then WScript.Quit 4
WScript.Quit 0
"""

_ACROBAT_DEFAULT_PATHS = (
    "D:/Program Files/PDF/Acrobat/Acrobat.exe",
    "C:/Program Files/Adobe/Acrobat DC/Acrobat/Acrobat.exe",
    "C:/Program Files (x86)/Adobe/Acrobat DC/Acrobat/Acrobat.exe",
    "C:/Program Files/Adobe/Acrobat DC/Acrobat.exe",
)

_REGISTRY_INSTALL_PATHS = (
    r"SOFTWARE\Adobe\Adobe Acrobat\DC\InstallPath",
    r"SOFTWARE\WOW6432Node\Adobe\Adobe Acrobat\DC\InstallPath",
)


def find_acrobat_executable(override: str | Path | None = None) -> Path | None:
    """定位可用的 Acrobat 桌面版（不是 Acrobat Reader）；找不到时返回 None。"""
    if os.name != "nt":
        return None
    if override is not None:
        candidate = Path(override)
        return candidate if candidate.is_file() else None

    candidates: list[Path] = [Path(item) for item in _ACROBAT_DEFAULT_PATHS]
    try:
        import winreg

        for subkey in _REGISTRY_INSTALL_PATHS:
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        install_path = str(winreg.QueryValueEx(key, "")[0])
                except OSError:
                    continue
                candidates.append(Path(install_path) / "Acrobat.exe")
    except ImportError:  # pragma: no cover - 非 Windows 已在上面返回
        pass

    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate).lower()
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_file():
            return candidate
    return None


def acrobat_version(executable: Path | None = None) -> str:
    """读取 Acrobat 版本：优先文件产品版本，退回卸载注册表。"""
    if executable is not None and executable.is_file():
        try:
            completed = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    f"(Get-Item -LiteralPath '{str(executable)}').VersionInfo.ProductVersion",
                ],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=15,
                check=False,
            )
            version = completed.stdout.strip()
            if version:
                return version
        except (OSError, subprocess.SubprocessError):
            pass
    if os.name == "nt":
        try:
            import winreg

            for base in (
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
            ):
                try:
                    root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base)
                except OSError:
                    continue
                index = 0
                while True:
                    try:
                        name = winreg.EnumKey(root, index)
                        index += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(root, name) as key:
                            display = str(winreg.QueryValueEx(key, "DisplayName")[0])
                            if "Adobe Acrobat" not in display:
                                continue
                            return str(winreg.QueryValueEx(key, "DisplayVersion")[0])
                    except OSError:
                        continue
        except ImportError:  # pragma: no cover
            pass
    return "未知版本"


def export_pdf_to_docx(
    source: Path,
    target: Path,
    *,
    executable: Path | None = None,
    timeout: int = 180,
) -> None:
    """调用本机 Acrobat 将 PDF 导出为 DOCX；失败抛出 AcrobatExportError。"""
    acrobat = executable or find_acrobat_executable()
    if acrobat is None:
        raise AcrobatExportError("未检测到可用 Adobe Acrobat")
    cscript = shutil.which("cscript") or "cscript"
    source = source.resolve()
    target = target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    with tempfile.TemporaryDirectory(prefix="acrobat-export-") as folder:
        script = Path(folder) / "export.vbs"
        script.write_text(_VBS_SCRIPT, encoding="ascii")
        try:
            completed = subprocess.run(
                [cscript, "//nologo", str(script), str(source), str(target)],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise AcrobatExportError(f"Acrobat 导出超时（{timeout} 秒）") from error
        except OSError as error:
            raise AcrobatExportError(f"无法启动 cscript：{error}") from error
    output = " ".join(part for part in (completed.stdout.strip(), completed.stderr.strip()) if part)
    if completed.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
        detail = output or f"退出码 {completed.returncode}"
        raise AcrobatExportError(f"Acrobat 导出失败：{detail}")


def acrobat_pids() -> set[int]:
    """当前运行的 Acrobat.exe 进程 PID 集合。"""
    if os.name != "nt":
        return set()
    try:
        completed = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Acrobat.exe", "/NH", "/FO", "CSV"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    pids: set[int] = set()
    for line in completed.stdout.splitlines():
        try:
            row = next(csv.reader([line]))
        except (StopIteration, csv.Error):
            continue
        if len(row) < 2 or row[0].strip().lower() != "acrobat.exe":
            continue
        try:
            pids.add(int(row[1]))
        except ValueError:
            continue
    return pids


def stop_acrobat_pids(pids: set[int], *, wait_seconds: float = 1.0) -> None:
    """结束指定 PID 的 Acrobat 进程（只用于本基准启动的实例）。"""
    if not pids or os.name != "nt":
        return
    for pid in sorted(pids):
        subprocess.run(
            ["taskkill", "/F", "/PID", str(pid)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            check=False,
        )
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline and (pids & acrobat_pids()):
        time.sleep(0.1)


@contextmanager
def acrobat_session() -> Iterator[None]:
    """在块内复用 Acrobat 进程，退出时只关闭本基准新启动的进程。"""
    before = acrobat_pids()
    try:
        yield
    finally:
        stop_acrobat_pids(acrobat_pids() - before)
