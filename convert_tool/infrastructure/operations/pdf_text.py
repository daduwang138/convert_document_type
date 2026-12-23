"""PDF 文本层读取的公共助手：分类归档与发票台账共用。"""

from __future__ import annotations

from pathlib import Path

from .pdf_io import open_pdf


def read_pdf_text(path: Path) -> str:
    with open_pdf(path) as document:
        return "\n".join(page.get_text("text") for page in document)
