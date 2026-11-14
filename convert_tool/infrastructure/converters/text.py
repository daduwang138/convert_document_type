from __future__ import annotations

from .contracts import ConversionContext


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
            document.add_paragraph(line)
        document.save(str(context.target_path))
