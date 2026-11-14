from __future__ import annotations

from convert_tool.infrastructure.external.libreoffice import LibreOfficeRunner

from .contracts import ConversionContext


class LibreOfficeConverter:
    def __init__(self, runner: LibreOfficeRunner) -> None:
        self._runner = runner

    def convert(self, context: ConversionContext) -> None:
        self._runner.convert_to(
            source=context.source_path,
            target_path=context.target_path,
            target=context.key.target,
        )
