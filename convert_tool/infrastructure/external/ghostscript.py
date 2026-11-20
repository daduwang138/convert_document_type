"""Ghostscript 适配：PDF/A 归档格式转换。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError

_WINDOWS_CANDIDATES = (
    r"C:\Program Files\gs\gs10.05.1\bin\gswin64c.exe",
    r"C:\Program Files\gs\gs10.04.0\bin\gswin64c.exe",
    r"C:\Program Files\gs\gs10.03.1\bin\gswin64c.exe",
    r"C:\Program Files (x86)\gs\gs9.56.1\bin\gswin32c.exe",
)

_MISSING_REASON = "需要安装 Ghostscript（gswin64c / gs）才能导出 PDF/A"


class GhostscriptRunner:
    def __init__(self, configured_path: str | None = None, timeout: float = 180.0) -> None:
        self.executable: str | None = None
        self._configured_path = configured_path
        self._timeout = timeout
        if configured_path and Path(configured_path).is_file():
            self.executable = configured_path
        if self.executable is None:
            self.executable = self._discover()

    @property
    def available(self) -> bool:
        return self.executable is not None

    def refresh(self) -> bool:
        if self._configured_path and Path(self._configured_path).is_file():
            self.executable = self._configured_path
        else:
            self.executable = self._discover()
        return self.available

    @staticmethod
    def _discover() -> str | None:
        found = shutil.which("gswin64c") or shutil.which("gs")
        if found:
            return found
        for pattern in (r"C:\Program Files\gs", r"C:\Program Files (x86)\gs"):
            root = Path(pattern)
            if root.is_dir():
                for found_path in sorted(root.glob("gs*/bin/gswin64c.exe"), reverse=True):
                    return str(found_path)
        for candidate_path in _WINDOWS_CANDIDATES:
            if Path(candidate_path).is_file():
                return candidate_path
        return None

    def to_pdfa(self, source: Path, target: Path) -> None:
        """转换为 PDF/A（以 RGB 保持色彩，尽力兼容归档要求）。"""
        if self.executable is None:
            raise ConversionError(_MISSING_REASON)
        command = [
            self.executable,
            "-dBATCH",
            "-dNOPAUSE",
            "-dSAFER",
            "-sDEVICE=pdfwrite",
            "-dPDFA=2",
            "-dPDFACompatibilityPolicy=1",
            "-sColorConversionStrategy=RGB",
            "-dAutoRotatePages=/None",
            f"-sOutputFile={target}",
            str(source),
        ]
        completed = subprocess.run(
            command,
            capture_output=True,
            timeout=self._timeout,
            check=False,
            env={**os.environ},
        )
        if completed.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
            detail = completed.stderr.decode("utf-8", errors="replace")[-500:]
            raise ConversionError(f"Ghostscript 转换 PDF/A 失败: {detail or '无输出'}")


class GhostscriptProber:
    """能力探测：可调用对象 + refresh，供注册表统一刷新。"""

    def __init__(self, runner: GhostscriptRunner) -> None:
        self._runner = runner

    def __call__(self) -> tuple[bool, str]:
        self._runner.refresh()
        return (True, "") if self._runner.available else (False, _MISSING_REASON)

    def refresh(self) -> bool:
        return self._runner.refresh()
