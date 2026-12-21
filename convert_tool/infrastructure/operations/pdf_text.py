"""PDF 文本层读取的公共助手：分类归档与发票台账共用。"""

from __future__ import annotations

from pathlib import Path

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf


def read_pdf_text(path: Path) -> str:
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(path))
    try:
        return "\n".join(page.get_text("text") for page in document)
    finally:
        document.close()
