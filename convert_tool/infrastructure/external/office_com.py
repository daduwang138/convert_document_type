"""用本机 WPS / Microsoft Office 的 COM 接口把 Office 文档导出为 PDF。

为什么要这条路径：LibreOffice 只在装了它的机器上可用，而国内用户绝大多数装的是
WPS 或 Microsoft Office。没有它，`doc/odt/rtf/xls/xlsx/ppt/pptx → pdf` 七条能力在
干净机器上全是「不可用」，直接违背「双击即用」。

实现上不引入 Python 依赖：探测走 `winreg` 看 ProgID 是否注册，转换时生成一段
PowerShell 脚本交给系统自带的 `powershell.exe` 调 COM。这样 PyInstaller 打包也不
需要捆绑 pywin32。默认先复用常驻的 PowerShell 宿主（省掉每个文件约 0.8 秒的进程
启动），宿主不可用或导出失败时自动退回一次性进程。

已知边界：
- 只处理 Windows；非 Windows 直接判不可用。
- 加密的 Office 文件会让 Office 弹密码框并卡住，超时后按失败处理（提示先解密）。
- 转换期间会启动 WORD/EXCEL/POWERPNT 进程，脚本无论成败都会 Quit。
"""

from __future__ import annotations

import logging
import os
import subprocess
import uuid
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import FileFormat

from .office_host import (
    HostUnavailable,
    decode_page_count_response,
    decode_response,
    encode_request,
    host_enabled,
    shared_pool,
)

logger = logging.getLogger(__name__)

# 家族 → 源格式；只覆盖当前能力表里注册为「Office → PDF」的格式。
_WORD_FORMATS = ("doc", "docx", "odt", "rtf")
_EXCEL_FORMATS = ("xls", "xlsx")
_PPT_FORMATS = ("ppt", "pptx")

# 优先 Microsoft Office，再退 WPS（WPS 注册了与 Office 同名的对象模型）。
_PROGIDS: dict[str, tuple[str, ...]] = {
    "word": ("Word.Application", "KWPS.Application"),
    "excel": ("Excel.Application", "KET.Application"),
    "ppt": ("PowerPoint.Application", "KWPP.Application"),
}

_DEFAULT_TIMEOUT = 180

_WORD_SCRIPT = """$ErrorActionPreference = 'Stop'
$source = '{source}'
$target = '{target}'
$app = New-Object -ComObject {progid}
try {{
  $app.Visible = $false
  $app.DisplayAlerts = 0
  $doc = $app.Documents.Open($source, $false, $true)
  try {{ $doc.ExportAsFixedFormat($target, 17) }} finally {{ try {{ $doc.Close($false) }} catch {{}} }}
}} finally {{ try {{ $app.Quit() }} catch {{}} }}
if (-not (Test-Path $target)) {{ throw 'Office 未生成 PDF 文件' }}
"""

_EXCEL_SCRIPT = """$ErrorActionPreference = 'Stop'
$source = '{source}'
$target = '{target}'
$app = New-Object -ComObject {progid}
try {{
  $app.Visible = $false
  $app.DisplayAlerts = $false
  $book = $app.Workbooks.Open($source, 0, $true)
  try {{ $book.ExportAsFixedFormat(0, $target) }} finally {{ try {{ $book.Close($false) }} catch {{}} }}
}} finally {{ try {{ $app.Quit() }} catch {{}} }}
if (-not (Test-Path $target)) {{ throw 'Office 未生成 PDF 文件' }}
"""

_PPT_SCRIPT = """$ErrorActionPreference = 'Stop'
$source = '{source}'
$target = '{target}'
$app = New-Object -ComObject {progid}
try {{
  $pres = $app.Presentations.Open($source, $true, $false, $false)
  try {{ $pres.SaveAs($target, 32) }} finally {{ try {{ $pres.Close() }} catch {{}} }}
}} finally {{ try {{ $app.Quit() }} catch {{}} }}
if (-not (Test-Path $target)) {{ throw 'Office 未生成 PDF 文件' }}
"""

_SCRIPTS = {"word": _WORD_SCRIPT, "excel": _EXCEL_SCRIPT, "ppt": _PPT_SCRIPT}

_COUNT_PAGES_SCRIPT = """$ErrorActionPreference = 'Stop'
$source = '{source}'
$app = New-Object -ComObject {progid}
try {{
  $app.Visible = $false
  $app.DisplayAlerts = 0
  $doc = $app.Documents.Open($source, $false, $true)
  try {{
    try {{ $doc.Repaginate() }} catch {{}}
    $n = [int]$doc.ComputeStatistics(2)
    Write-Output ('PAGES=' + $n)
  }} finally {{ try {{ $doc.Close($false) }} catch {{}} }}
}} finally {{ try {{ $app.Quit() }} catch {{}} }}
"""

# 「另存为指定格式」用：{format_id} 是套件自己的枚举值（Word RTF=6、HTML=8 等）。
_SAVE_AS_SCRIPTS = {
    "word": """$ErrorActionPreference = 'Stop'
$source = '{source}'
$target = '{target}'
$app = New-Object -ComObject {progid}
try {{
  $app.Visible = $false
  $app.DisplayAlerts = 0
  $doc = $app.Documents.Open($source, $false, $true)
  try {{ $doc.SaveAs2($target, {format_id}) }} finally {{ try {{ $doc.Close($false) }} catch {{}} }}
}} finally {{ try {{ $app.Quit() }} catch {{}} }}
if (-not (Test-Path $target)) {{ throw 'Office 未生成目标文件' }}
""",
    "excel": """$ErrorActionPreference = 'Stop'
$source = '{source}'
$target = '{target}'
$app = New-Object -ComObject {progid}
try {{
  $app.DisplayAlerts = $false
  $book = $app.Workbooks.Open($source, 0, $true)
  try {{ $book.SaveAs($target, {format_id}) }} finally {{ try {{ $book.Close($false) }} catch {{}} }}
}} finally {{ try {{ $app.Quit() }} catch {{}} }}
if (-not (Test-Path $target)) {{ throw 'Office 未生成目标文件' }}
""",
    "ppt": """$ErrorActionPreference = 'Stop'
$source = '{source}'
$target = '{target}'
$app = New-Object -ComObject {progid}
try {{
  $pres = $app.Presentations.Open($source, $true, $false, $false)
  try {{ $pres.SaveAs($target, {format_id}) }} finally {{ try {{ $pres.Close() }} catch {{}} }}
}} finally {{ try {{ $app.Quit() }} catch {{}} }}
if (-not (Test-Path $target)) {{ throw 'Office 未生成目标文件' }}
""",
}


def _progid_registered(progid: str) -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
    except ImportError:  # pragma: no cover - 非 Windows 不会走到
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{progid}\CLSID"):
            return True
    except OSError:
        return False


def registered_progid(family: str) -> str | None:
    """返回该家族第一个已注册的 ProgID（供混合合并等外部调用方复用探测逻辑）。"""
    return next((item for item in _PROGIDS.get(family, ()) if _progid_registered(item)), None)


def _progid_is_wps(progid: str) -> bool:
    """判断 ProgID 背后的 COM 服务器是不是 WPS。

    WPS 会把 `Word.Application` 也注册到自己的 `wps.exe /Automation` 上，光看 ProgID
    名字分不出是微软 Office 还是 WPS；这里读 `CLSID\\LocalServer32` 的可执行路径。
    """
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{progid}\CLSID") as key:
            clsid = str(winreg.QueryValueEx(key, "")[0])
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\LocalServer32") as key:
            command = str(winreg.QueryValueEx(key, "")[0])
    except (OSError, ImportError):
        return False
    lowered = command.lower()
    return "kingsoft" in lowered or "\\wps.exe" in lowered


def com_disabled() -> bool:
    """`CONVERT_OFFICE_COM=0` 时整体禁用 COM 兜底。

    用途有二：① 在没有 Office 的机器上复现/验证降级表现（能力中心应标不可用而不是静默失败）；
    ② WPS 弹窗卡死一类现场问题的逃生开关。
    """
    return os.getenv("CONVERT_OFFICE_COM", "1").strip().lower() in {"0", "false", "no", "off"}


def family_for(source: FileFormat) -> str | None:
    """返回该源格式对应的 Office 家族（word/excel/ppt），不支持则 None。"""
    value = source.value
    if value in _WORD_FORMATS:
        return "word"
    if value in _EXCEL_FORMATS:
        return "excel"
    if value in _PPT_FORMATS:
        return "ppt"
    return None


class OfficeComRunner:
    """探测并用本机 Office / WPS 把文档导出 PDF。"""

    def __init__(self, timeout: int = _DEFAULT_TIMEOUT) -> None:
        self.timeout = timeout
        self._progids: dict[str, str] = {}
        self.refresh()

    def refresh(self) -> bool:
        """重新探测各家族可用的 ProgID；返回是否有任意家族可用。"""
        self._progids = {}
        if com_disabled():
            return False
        for family, candidates in _PROGIDS.items():
            for progid in candidates:
                if _progid_registered(progid):
                    self._progids[family] = progid
                    break
        return bool(self._progids)

    @property
    def available(self) -> bool:
        return bool(self._progids)

    def supports(self, source: FileFormat) -> bool:
        family = family_for(source)
        return bool(family and family in self._progids)

    def progid_for(self, source: FileFormat) -> str | None:
        """该格式所用家族的 ProgID（如 `KWPS.Application` / `Word.Application`），无则 None。"""
        family = family_for(source)
        return self._progids.get(family) if family else None

    def is_wps(self, source: FileFormat) -> bool:
        """该格式的 COM 引擎是不是 WPS（WPS 会占着 `Word.Application` 这个 ProgID）。"""
        progid = self.progid_for(source)
        return bool(progid and _progid_is_wps(progid))

    def describe(self) -> str:
        """给 doctor / 能力中心用的一行描述。"""
        if not self._progids:
            return (
                "未检测到 Microsoft Office / WPS（CONVERT_OFFICE_COM=0，已按配置禁用）"
                if com_disabled()
                else "未检测到 Microsoft Office / WPS"
            )
        names = {
            "word": "Word",
            "excel": "Excel",
            "ppt": "PowerPoint",
        }
        return " / ".join(
            f"{names[family]}（{progid}）" for family, progid in sorted(self._progids.items())
        )

    def convert_to(self, source: Path, target_path: Path, target: FileFormat) -> None:
        family = family_for(FileFormat(source.suffix.lower().lstrip(".")))
        if family is None:
            raise ConversionError(f"不支持用 Office 导出 {source.suffix} 为 PDF")
        progid = self._progids.get(family)
        if progid is None:
            raise ConversionError("未检测到可用的 Microsoft Office / WPS")

        source = source.resolve()
        target_path = target_path.resolve()
        if self._convert_via_host(source, target_path, progid, family):
            return
        self._convert_via_process(source, target_path, progid, family, target)

    def count_docx_pages(self, source: Path) -> int | None:
        """直接读取 Word/WPS 排版页数，避免整份导出 PDF 的耗时。

        仅支持 Word 家族（``docx``）；COM 不可用、失败或返回非法值时返回 None，
        由调用方决定是否退回渲染后数页。
        """
        progid = self._progids.get("word")
        if progid is None or source.suffix.lower() != ".docx":
            return None
        source = source.resolve()
        if host_enabled():
            target = source.with_name(f".{source.stem}.pages.pdf")
            payload = encode_request(source, target, progid, "word", action="count_pages")
            try:
                line = shared_pool().execute(payload, self.timeout)
                pages = decode_page_count_response(line)
                if pages is not None:
                    return pages
                ok, detail = decode_response(line)
                logger.warning(
                    "Office 宿主页数统计失败，改用一次性进程：%s", detail if not ok else "无页数"
                )
            except (HostUnavailable, ValueError) as error:
                logger.warning("Office 宿主页数统计异常，改用一次性进程：%s", error)

        script = _COUNT_PAGES_SCRIPT.format(
            source=_ps_quote(source),
            progid=progid,
        )
        script_path = source.parent / f".office_count_{uuid.uuid4().hex[:8]}.ps1"
        # PowerShell 5.1 只认带 BOM 的 UTF-8，中文路径不带 BOM 会乱码。
        script_path.write_text(script, encoding="utf-8-sig")
        try:
            completed = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                ],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=self.timeout,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as error:
            logger.warning("Office 直接统计页数失败：%s", error)
            return None
        finally:
            script_path.unlink(missing_ok=True)
        for line in (completed.stdout or "").splitlines():
            stripped = line.strip()
            if stripped.startswith("PAGES="):
                try:
                    pages = int(stripped.split("=", 1)[1])
                except ValueError:
                    return None
                return pages if pages > 0 else None
        return None

    def save_as(self, source: Path, target_path: Path, family: str, format_id: int) -> None:
        """把 Office 文档另存为指定格式（如 Word → RTF 的 format_id=6）。"""
        progid = self._progids.get(family)
        if progid is None:
            raise ConversionError("未检测到可用的 Microsoft Office / WPS")
        script = _SAVE_AS_SCRIPTS[family].format(
            source=_ps_quote(source.resolve()),
            target=_ps_quote(target_path.resolve()),
            progid=progid,
            format_id=format_id,
        )
        self._run_script(script, target_path.resolve(), "Office 另存为目标格式失败")

    def _run_script(self, script: str, target_path: Path, failure: str) -> None:
        script_path = target_path.parent / f".office_com_{uuid.uuid4().hex[:8]}.ps1"
        # PowerShell 5.1 只认带 BOM 的 UTF-8，中文路径不带 BOM 会乱码。
        script_path.write_text(script, encoding="utf-8-sig")
        try:
            completed = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                ],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=self.timeout,
                check=False,
            )
            # Office 在导出完成后释放 COM 时常抛 RPC 错误（退出码非 0），所以以产物为准。
            produced = target_path.exists() and target_path.stat().st_size > 0
            if not produced:
                detail = _first_line(completed.stderr or completed.stdout)
                raise ConversionError(failure + (f"：{detail}" if detail else ""))
        except subprocess.TimeoutExpired as error:
            raise ConversionError(
                f"Office 导出超时（超过 {self.timeout} 秒）：文件可能已加密或正被占用"
            ) from error
        except OSError as error:
            raise ConversionError(f"无法调用 PowerShell 执行 Office 转换: {error}") from error
        finally:
            script_path.unlink(missing_ok=True)
            if not target_path.exists():
                for leftover in target_path.parent.glob(target_path.name + ".*"):
                    leftover.unlink(missing_ok=True)

    def _convert_via_host(self, source: Path, target_path: Path, progid: str, family: str) -> bool:
        """走常驻宿主；任何不确定的情况都返回 False，让调用方退回一次性进程。"""
        if not host_enabled():
            return False
        payload = encode_request(source, target_path, progid, family)
        try:
            line = shared_pool().execute(payload, self.timeout)
        except HostUnavailable as error:
            logger.warning("Office 常驻宿主不可用，退回一次性进程：%s", error)
            return False
        try:
            ok, detail = decode_response(line)
        except ValueError as error:
            logger.warning("Office 常驻宿主返回异常，退回一次性进程：%s", error)
            return False
        if not ok:
            # 宿主内的 COM 失败（例如 WPS 复用后崩）并不代表新进程也失败，交给兜底再试。
            logger.warning("Office 常驻宿主导出失败，改用新进程重试：%s", detail)
            return False
        produced = target_path.exists() and target_path.stat().st_size > 0
        if not produced:
            logger.warning("Office 常驻宿主未产出 PDF，改用新进程重试")
            return False
        return True

    def _convert_via_process(
        self, source: Path, target_path: Path, progid: str, family: str, target: FileFormat
    ) -> None:
        script = _SCRIPTS[family].format(
            source=_ps_quote(source.resolve()),
            target=_ps_quote(target_path.resolve()),
            progid=progid,
        )
        script_path = target_path.parent / f".office_com_{uuid.uuid4().hex[:8]}.ps1"
        # PowerShell 5.1 只认带 BOM 的 UTF-8，中文路径不带 BOM 会乱码。
        script_path.write_text(script, encoding="utf-8-sig")
        try:
            completed = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                ],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=self.timeout,
                check=False,
            )
            # Office 在导出完成后释放 COM 时常抛 RPC 错误（退出码非 0），所以以产物为准。
            produced = target_path.exists() and target_path.stat().st_size > 0
            if not produced:
                detail = _first_line(completed.stderr or completed.stdout)
                raise ConversionError(
                    "Office 导出 PDF 失败"
                    + (f"：{detail}" if detail else "")
                    + "（文件若已加密，请先解除密码）"
                )
        except subprocess.TimeoutExpired as error:
            raise ConversionError(
                f"Office 导出 PDF 超时（超过 {self.timeout} 秒）：文件可能已加密或正被占用"
            ) from error
        except OSError as error:
            raise ConversionError(f"无法调用 PowerShell 执行 Office 转换: {error}") from error
        finally:
            script_path.unlink(missing_ok=True)
            if not target_path.exists():
                # COM 失败时可能留下空壳文件，避免调用方误判成功。
                for leftover in target_path.parent.glob(target_path.name + ".*"):
                    leftover.unlink(missing_ok=True)


def _ps_quote(path: Path) -> str:
    return str(path).replace("'", "''")


def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:300]
    return ""
