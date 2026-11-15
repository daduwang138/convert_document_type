from __future__ import annotations

from ..analysis.formula import to_latex
from ..analysis.pdf_analysis import looks_like_formula
from .contracts import ConversionContext
from .omml import add_formula_paragraph


def _xml_compatible(text: str) -> str:
    return "".join(
        char for char in text
        if char in "\t\n\r"
        or 0x20 <= ord(char) <= 0xD7FF
        or 0xE000 <= ord(char) <= 0xFFFD
        or 0x10000 <= ord(char) <= 0x10FFFF
    )


class DocxToTextConverter:
    def convert(self, context: ConversionContext) -> None:
        from docx import Document as DocxDocument

        document = DocxDocument(str(context.source_path))
        lines = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                lines.append("\t".join(cell.text for cell in row.cells))
        context.target_path.write_text("\n".join(lines), encoding="utf-8")


class TextToDocxConverter:
    def convert(self, context: ConversionContext) -> None:
        from docx import Document as DocxDocument

        content = context.source_path.read_text(encoding="utf-8", errors="replace")
        document = DocxDocument()
        for line in content.splitlines():
            context.abort_if_requested()
            if looks_like_formula(line):
                add_formula_paragraph(document, to_latex(_xml_compatible(line)))
            else:
                document.add_paragraph(_xml_compatible(line))
        document.save(str(context.target_path))
