from __future__ import annotations

from convert_tool.infrastructure.external.office_engine import OfficeEngine

from .contracts import ConversionContext


class LibreOfficeConverter:
    """Office → PDF：实际引擎是 OfficeEngine（LibreOffice 优先，退 WPS / Office）。"""

    def __init__(self, runner: OfficeEngine) -> None:
        self._runner = runner

    def convert(self, context: ConversionContext) -> None:
        self._runner.convert_to(
            source=context.source_path,
            target_path=context.target_path,
            target=context.key.target,
        )
