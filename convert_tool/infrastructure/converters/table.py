from __future__ import annotations

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext
from .pdf import _pymupdf


class PdfToXlsxConverter:
    def convert(self, context: ConversionContext) -> None:
        from openpyxl import Workbook

        pymupdf = _pymupdf()
        document = pymupdf.open(context.source_path)
        tables: list[tuple[int, list]] = []
        try:
            for page_index in range(document.page_count):
                context.abort_if_requested()
                page = document[page_index]
                try:
                    detected = list(page.find_tables().tables)
                except (AttributeError, RuntimeError, ValueError, TypeError):
                    detected = []
                for table in detected:
                    rows = table.extract()
                    if rows:
                        tables.append((page_index, rows))
        finally:
            document.close()

        if not tables:
            raise ConversionError(
                "未在 PDF 中检测到可提取的线框表格；扫描件需先进行 OCR"
            )

        workbook = Workbook()
        workbook.remove(workbook.active)
        for number, (page_index, rows) in enumerate(tables, start=1):
            sheet = workbook.create_sheet(
                title=f"第{page_index + 1}页_表{number}"[:31]
            )
            for row in rows:
                sheet.append(["" if cell is None else str(cell) for cell in row])
                for cell in sheet[sheet.max_row]:
                    if cell.data_type == "f" and isinstance(cell.value, str):
                        cell.data_type = "s"
        workbook.save(context.target_path)
