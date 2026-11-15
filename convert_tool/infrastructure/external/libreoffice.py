from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import FileFormat

_WINDOWS_CANDIDATES = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
)


class LibreOfficeRunner:
    def __init__(self, configured_path: str | None = None) -> None:
        self.executable: str | None = None
        self.configured_invalid = False
        self._configured_path = configured_path
        if configured_path:
            if Path(configured_path).is_file():
                self.executable = configured_path
            else:
                self.configured_invalid = True
        if self.executable is None:
            self.executable = self._discover()

    @property
    def available(self) -> bool:
        return self.executable is not None

    def refresh(self) -> bool:
        """重新探测可执行文件，供运行时能力探测与执行路径共用。"""
        if self._configured_path:
            if Path(self._configured_path).is_file():
                self.executable = self._configured_path
                self.configured_invalid = False
            else:
                self.executable = None
                self.configured_invalid = True
        else:
            self.executable = self._discover()
            self.configured_invalid = False
        return self.available

    @staticmethod
    def _discover() -> str | None:
        found = shutil.which("soffice") or shutil.which("libreoffice")
        if found:
            return found
        for candidate in (
            *_WINDOWS_CANDIDATES,
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\LibreOffice\program\soffice.exe"),
            "/usr/bin/soffice",
            "/usr/local/bin/soffice",
            "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        ):
            if Path(candidate).is_file():
                return candidate
        return None

    def convert_to(self, source: Path, target_path: Path, target: FileFormat) -> None:
        if self.executable is None and self._configured_path is None:
            self.executable = self._discover()
        if not self.executable:
            raise ConversionError("未检测到 LibreOffice，无法执行 Office 文档转换")

        work_dir = target_path.parent / f".lo_{uuid.uuid4().hex[:8]}"
        work_dir.mkdir(parents=True, exist_ok=True)
        try:
            profile_uri = (work_dir.resolve() / "profile").as_uri()
            command = [
                self.executable,
                f"-env:UserInstallation={profile_uri}",
                "--headless",
                "--norestore",
                "--convert-to",
                target.value,
                "--outdir",
                str(work_dir),
                str(source),
            ]
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=180,
                check=False,
            )
            produced = work_dir / f"{source.stem}.{target.value}"
            if completed.returncode != 0 or not produced.exists():
                detail = (completed.stderr or completed.stdout or "").strip()
                raise ConversionError(f"LibreOffice 转换失败: {detail}")
            produced.replace(target_path)
        except subprocess.TimeoutExpired as error:
            raise ConversionError("LibreOffice 转换超时（超过 180 秒）") from error
        except OSError as error:
            raise ConversionError(f"无法启动 LibreOffice: {error}") from error
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
