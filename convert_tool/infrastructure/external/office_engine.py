"""Office → PDF 的组合引擎：LibreOffice 优先，本机 Office / WPS 兜底。

优先级理由：LibreOffice 的版式还原更完整（分栏、页眉页脚、复杂表格），WPS / Office
的 COM 导出与原文一致度最高但依赖本机安装。两者都不在时才由调用方降级到内置排版。
"""

from __future__ import annotations

import logging
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import FileFormat

from .libreoffice import LibreOfficeRunner
from .office_com import OfficeComRunner

logger = logging.getLogger(__name__)


class OfficeEngine:
    def __init__(
        self,
        libreoffice: LibreOfficeRunner,
        com: OfficeComRunner | None = None,
    ) -> None:
        self.libreoffice = libreoffice
        self.com = com if com is not None else OfficeComRunner()

    @property
    def available(self) -> bool:
        return self.libreoffice.available or self.com.available

    def supports(self, source: FileFormat) -> bool:
        """该源格式能否交给这条链路（供能力探测按格式判定）。"""
        return self.libreoffice.available or self.com.supports(source)

    def describe(self) -> str:
        if self.libreoffice.available:
            return f"LibreOffice（{self.libreoffice.executable}）"
        return self.com.describe()

    def convert_to(self, source: Path, target_path: Path, target: FileFormat) -> None:
        source_format = FileFormat(source.suffix.lower().lstrip("."))
        errors: list[str] = []
        if self.libreoffice.available:
            try:
                self.libreoffice.convert_to(source, target_path, target)
                return
            except ConversionError as error:
                errors.append(f"LibreOffice: {error}")
                logger.warning("LibreOffice 转换失败，尝试本机 Office：%s", error)
        if self.com.supports(source_format):
            try:
                self.com.convert_to(source, target_path, target)
                return
            except ConversionError as error:
                errors.append(f"Office/WPS: {error}")
        if errors:
            raise ConversionError("；".join(errors))
        raise ConversionError(
            "未检测到 LibreOffice 或 Microsoft Office / WPS，无法执行 Office 文档转换"
        )
