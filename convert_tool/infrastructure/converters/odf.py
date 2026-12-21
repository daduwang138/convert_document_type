"""OpenDocument 表格 / 演示（ODS / ODP）读取：不依赖 WPS / LibreOffice。

ODS / ODP 与 ODT 一样是 ZIP + `content.xml`。这里只解析内容层：
- ODS：工作表、单元格值（数值/布尔/日期/文本）、合并单元格，输出标准 XLSX 或 CSV；
- ODP：页面、文本框位置、段落与表格文本，输出可编辑 PPTX。

复杂动画、母版样式与内嵌媒体不做还原，能力标签如实标为高保真/尽力还原，
遇到损坏包或缺失正文给出明确中文错误，不做静默兜底。
"""

from __future__ import annotations

import csv
import logging
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext

logger = logging.getLogger(__name__)

_OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
_PRESENTATION = "{urn:oasis:names:tc:opendocument:xmlns:presentation:1.0}"
_SVG = "{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}"
_STYLE = "{urn:oasis:names:tc:opendocument:xmlns:style:1.0}"
_FO = "{urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0}"
_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"

_MAX_REPEAT = 256
_MAX_COLUMNS = 128
_MAX_ROWS = 20000
_LENGTH_RE = re.compile(r"^\s*([+-]?[0-9]+(?:\.[0-9]+)?)\s*(cm|mm|in|pt|px|pc)?\s*$")


@dataclass
class Sheet:
    """一张 ODS 工作表：二维值矩阵 + 合并区间（0 基）。"""

    name: str
    rows: list[list[object]] = field(default_factory=list)
    merges: list[tuple[int, int, int, int]] = field(default_factory=list)


def _read_content(source: Path, kind: str) -> ET.Element:
    try:
        with zipfile.ZipFile(source) as archive:
            payload = archive.read("content.xml")
    except KeyError as error:
        raise ConversionError(f"{kind} 文件缺少 content.xml，可能已损坏") from error
    except zipfile.BadZipFile as error:
        raise ConversionError(f"{kind} 文件不是合法的 ZIP 包，可能已损坏") from error
    try:
        return ET.fromstring(payload)  # noqa: S314 - 本地文件
    except ET.ParseError as error:
        raise ConversionError(f"{kind} 的 content.xml 解析失败：{error}") from error


def _repeat(element: ET.Element, attribute: str) -> int:
    try:
        return max(1, min(int(element.get(attribute, "1")), _MAX_REPEAT))
    except ValueError:
        return 1


def _inline_text(element: ET.Element) -> str:
    parts: list[str] = []
    if element.text:
        parts.append(element.text)
    for child in element:
        if child.tag == f"{_TEXT}s":
            try:
                count = max(1, min(int(child.get(f"{_TEXT}c", "1")), _MAX_REPEAT))
            except ValueError:
                count = 1
            parts.append(" " * count)
        elif child.tag == f"{_TEXT}tab":
            parts.append("\t")
        elif child.tag == f"{_TEXT}line-break":
            parts.append("\n")
        else:
            parts.append(_inline_text(child))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _paragraphs_text(element: ET.Element) -> str:
    chunks = []
    for node in element.iter():
        if node.tag in {f"{_TEXT}p", f"{_TEXT}h"}:
            text = _inline_text(node).strip()
            if text:
                chunks.append(text)
    return "\n".join(chunks)


def _cell_value(cell: ET.Element) -> object:
    value_type = cell.get(f"{_OFFICE}value-type", "")
    if value_type in {"float", "percentage", "currency"}:
        raw = cell.get(f"{_OFFICE}value")
        if raw not in (None, ""):
            try:
                value = float(raw)
                return int(value) if value.is_integer() else value
            except ValueError:
                pass
    elif value_type == "boolean":
        raw = cell.get(f"{_OFFICE}boolean-value", "").strip().lower()
        if raw in {"true", "false"}:
            return raw == "true"
    elif value_type in {"date", "time"}:
        key = f"{_OFFICE}date-value" if value_type == "date" else f"{_OFFICE}time-value"
        raw = cell.get(key)
        if raw:
            return raw
    text = _paragraphs_text(cell).strip()
    if text:
        return text
    string_value = cell.get(f"{_OFFICE}string-value")
    return string_value or ""


def _parse_table(table: ET.Element) -> tuple[list[list[object]], list[tuple[int, int, int, int]]]:
    rows: list[list[object]] = []
    merges: list[tuple[int, int, int, int]] = []

    def visit(node: ET.Element) -> None:
        for child in node:
            if child.tag == f"{_TABLE}table-row":
                repeat_rows = _repeat(child, f"{_TABLE}number-rows-repeated")
                row_values: list[object] = []
                row_merges: list[tuple[int, int, int, int]] = []
                column = 0
                for cell in child:
                    if cell.tag not in {
                        f"{_TABLE}table-cell",
                        f"{_TABLE}covered-table-cell",
                    }:
                        continue
                    repeat_columns = _repeat(cell, f"{_TABLE}number-columns-repeated")
                    span_columns = _repeat(cell, f"{_TABLE}number-columns-spanned")
                    span_rows = _repeat(cell, f"{_TABLE}number-rows-spanned")
                    value = _cell_value(cell) if cell.tag.endswith("table-cell") else ""
                    for _ in range(repeat_columns):
                        if column >= _MAX_COLUMNS:
                            break
                        row_values.append(value)
                        if span_columns > 1 or span_rows > 1:
                            row_merges.append(
                                (
                                    len(rows),
                                    column,
                                    len(rows) + span_rows - 1,
                                    column + span_columns - 1,
                                )
                            )
                        column += 1
                while row_values and row_values[-1] in ("", None):
                    row_values.pop()
                for repeat_index in range(repeat_rows):
                    if len(rows) >= _MAX_ROWS:
                        return
                    rows.append(list(row_values))
                    for start_row, start_col, end_row, end_col in row_merges:
                        merges.append(
                            (
                                start_row + repeat_index,
                                start_col,
                                end_row + repeat_index,
                                end_col,
                            )
                        )
            elif child.tag in {
                f"{_TABLE}table-header-rows",
                f"{_TABLE}table-rows",
                f"{_TABLE}table-row-group",
            }:
                visit(child)

    visit(table)
    if any(bool(value) for row in rows for value in row):
        while rows and not any(value != "" and value is not None for value in rows[-1]):
            rows.pop()
    else:
        rows = []
    width = max((len(row) for row in rows), default=0)
    if width:
        rows = [row + [""] * (width - len(row)) for row in rows]
    merges = [
        (r0, c0, min(r1, len(rows) - 1), min(c1, width - 1))
        for r0, c0, r1, c1 in merges
        if rows and 0 <= r0 < len(rows) and 0 <= c0 < width and r1 >= r0 and c1 >= c0
    ]
    return rows, merges


def read_ods(source: Path) -> list[Sheet]:
    root = _read_content(source, "ODS")
    spreadsheet = root.find(f"{_OFFICE}body/{_OFFICE}spreadsheet")
    if spreadsheet is None:
        raise ConversionError("ODS 文件没有表格正文（office:spreadsheet）")
    sheets: list[Sheet] = []
    for index, table in enumerate(spreadsheet.findall(f"{_TABLE}table"), start=1):
        name = table.get(f"{_TABLE}name") or f"Sheet{index}"
        rows, merges = _parse_table(table)
        sheets.append(Sheet(name=name, rows=rows, merges=merges))
    if not any(sheet.rows for sheet in sheets):
        raise ConversionError("ODS 文件没有可转换的表格内容")
    return sheets


def _sheet_title(name: str, used: set[str], index: int) -> str:
    cleaned = re.sub(r"[\[\]:*?/\\]", "_", name).strip() or f"Sheet{index}"
    title = cleaned[:31]
    candidate = title
    suffix = 2
    while candidate in used:
        tail = f"_{suffix}"
        candidate = f"{title[: 31 - len(tail)]}{tail}"
        suffix += 1
    used.add(candidate)
    return candidate


class OdsToXlsxConverter:
    """ODS → XLSX：保留多工作表、数值类型与合并单元格。"""

    def convert(self, context: ConversionContext) -> None:
        from openpyxl import Workbook

        sheets = read_ods(context.source_path)
        workbook = Workbook()
        workbook.remove(workbook.active)
        used: set[str] = set()
        for index, sheet in enumerate(sheets, start=1):
            context.abort_if_requested()
            target = workbook.create_sheet(_sheet_title(sheet.name, used, index))
            for row_index, row in enumerate(sheet.rows, start=1):
                for column_index, value in enumerate(row, start=1):
                    target.cell(row=row_index, column=column_index, value=value)
            for start_row, start_col, end_row, end_col in sheet.merges:
                if (start_row, start_col) != (end_row, end_col):
                    target.merge_cells(
                        start_row=start_row + 1,
                        start_column=start_col + 1,
                        end_row=end_row + 1,
                        end_column=end_col + 1,
                    )
        workbook.save(context.target_path)


class OdsToCsvConverter:
    """ODS → CSV（单表格式：只导出第一张有内容的工作表）。"""

    def convert(self, context: ConversionContext) -> None:
        sheets = [sheet for sheet in read_ods(context.source_path) if sheet.rows]
        sheet = sheets[0]
        with context.target_path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            for row in sheet.rows:
                writer.writerow(["" if value is None else value for value in row])


def _length_inches(raw: str | None) -> float | None:
    if not raw:
        return None
    match = _LENGTH_RE.match(raw)
    if not match:
        return None
    value = float(match.group(1))
    unit = match.group(2) or "cm"
    factors = {"cm": 1 / 2.54, "mm": 1 / 25.4, "in": 1.0, "pt": 1 / 72, "px": 1 / 96, "pc": 1 / 6}
    return value * factors.get(unit, 1 / 2.54)


def _frame_paragraphs(frame: ET.Element) -> list[str]:
    paragraphs: list[str] = []
    for child in frame.iter():
        if child.tag in {f"{_TEXT}p", f"{_TEXT}h"}:
            text = _inline_text(child).strip()
            if text:
                paragraphs.append(text)
        elif child.tag == f"{_TABLE}table":
            for row in child.iter(f"{_TABLE}table-row"):
                cells = []
                for cell in row:
                    if cell.tag in {f"{_TABLE}table-cell", f"{_TABLE}covered-table-cell"}:
                        value = _paragraphs_text(cell).strip()
                        if value:
                            cells.append(value)
                if cells:
                    paragraphs.append(" | ".join(cells))
    return paragraphs


def _frame_image_href(frame: ET.Element) -> str:
    image = next(frame.iter(f"{_DRAW}image"), None)
    if image is None:
        return ""
    href = image.get(_XLINK_HREF, "").strip()
    if not href or href.startswith(("http:", "https:", "data:")):
        return ""
    return href


def _page_frames(page: ET.Element) -> list[ET.Element]:
    frames: list[ET.Element] = []

    def visit(node: ET.Element) -> None:
        for child in node:
            if child.tag == f"{_PRESENTATION}notes":
                continue
            if child.tag in {f"{_DRAW}frame", f"{_DRAW}custom-shape", f"{_DRAW}rect"}:
                if _frame_paragraphs(child) or _frame_image_href(child):
                    frames.append(child)
                continue
            visit(child)

    visit(page)
    return frames


def _page_size_inches(root: ET.Element) -> tuple[float, float] | None:
    """读取 ODP 页面尺寸（自动样式中 page-layout-properties 的 fo:page-width/height）。"""
    for layout in root.iter(f"{_STYLE}page-layout-properties"):
        width = _length_inches(layout.get(f"{_FO}page-width"))
        height = _length_inches(layout.get(f"{_FO}page-height"))
        if width and height and width > 0 and height > 0:
            return width, height
    return None


class OdpToPptxConverter:
    """ODP → PPTX：按源页尺寸输出可编辑文本框与内嵌图片（保留近似位置）。"""

    def convert(self, context: ConversionContext) -> None:
        from pptx import Presentation
        from pptx.util import Inches

        root = _read_content(context.source_path, "ODP")
        presentation_body = root.find(f"{_OFFICE}body/{_OFFICE}presentation")
        if presentation_body is None:
            raise ConversionError("ODP 文件没有演示正文（office:presentation）")
        pages = presentation_body.findall(f"{_DRAW}page")
        if not pages:
            raise ConversionError("ODP 文件没有可转换的幻灯片")
        presentation = Presentation()
        page_size = _page_size_inches(root)
        if page_size is not None:
            presentation.slide_width = Inches(page_size[0])
            presentation.slide_height = Inches(page_size[1])
        layout = (
            presentation.slide_layouts[6]
            if len(presentation.slide_layouts) > 6
            else presentation.slide_layouts[-1]
        )
        with zipfile.ZipFile(context.source_path) as archive:
            for page in pages:
                context.abort_if_requested()
                slide = presentation.slides.add_slide(layout)
                for frame in _page_frames(page):
                    left = _length_inches(frame.get(f"{_SVG}x")) or 0.6
                    top = _length_inches(frame.get(f"{_SVG}y"))
                    width = _length_inches(frame.get(f"{_SVG}width")) or 9.0
                    height = _length_inches(frame.get(f"{_SVG}height"))
                    if top is None:
                        top = 0.5 + 0.5 * len(slide.shapes)
                    href = _frame_image_href(frame)
                    if href:
                        try:
                            blob = archive.read(href)
                        except KeyError:
                            logger.debug("ODP 图片缺失: %s", href)
                            blob = None
                        if blob:
                            try:
                                slide.shapes.add_picture(
                                    BytesIO(blob),
                                    Inches(left),
                                    Inches(top),
                                    width=Inches(max(width, 0.1)),
                                    height=(
                                        Inches(max(height, 0.1)) if height is not None else None
                                    ),
                                )
                            except Exception:
                                logger.debug("ODP 图片嵌入失败: %s", href, exc_info=True)
                    paragraphs = _frame_paragraphs(frame)
                    if not paragraphs:
                        continue
                    text_height = height if height is not None else max(0.6, 0.45 * len(paragraphs))
                    text_box = slide.shapes.add_textbox(
                        Inches(left),
                        Inches(top),
                        Inches(max(width, 0.5)),
                        Inches(max(text_height, 0.4)),
                    )
                    text_frame = text_box.text_frame
                    text_frame.word_wrap = True
                    for index, paragraph_text in enumerate(paragraphs):
                        paragraph = (
                            text_frame.paragraphs[0] if index == 0 else text_frame.add_paragraph()
                        )
                        paragraph.text = paragraph_text
        presentation.save(str(context.target_path))
