"""缺少 Office 套件时必须给出统一、可执行的安装提示。"""

from pathlib import Path

import pytest

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import FileFormat
from convert_tool.infrastructure.external.office_engine import OfficeEngine
from convert_tool.infrastructure.external.office_messages import (
    OFFICE_MERGE_UNAVAILABLE,
    OFFICE_PDF_UNAVAILABLE,
)


class _UnavailableLibreOffice:
    available = False
    configured_invalid = False

    def refresh(self) -> None:
        pass


class _UnavailableCom:
    available = False

    def refresh(self) -> None:
        pass

    def supports(self, source_format) -> bool:  # noqa: ANN001
        return False


def test_office_engine_missing_suite_message_is_actionable() -> None:
    engine = OfficeEngine(_UnavailableLibreOffice(), _UnavailableCom())  # type: ignore[arg-type]

    with pytest.raises(ConversionError) as exc_info:
        engine.convert_to(Path("demo.doc"), Path("demo.pdf"), FileFormat("pdf"))

    message = str(exc_info.value)
    assert "WPS" in message
    assert "Microsoft Office" in message
    assert "LibreOffice" in message
    assert "安装后重新启动" in message


def test_shared_messages_cover_conversion_and_merge() -> None:
    for message in (OFFICE_PDF_UNAVAILABLE, OFFICE_MERGE_UNAVAILABLE):
        assert "WPS" in message
        assert "Microsoft Office" in message
        assert "LibreOffice" in message
