"""ODT（OpenDocument Text）→ PDF：解析 content.xml 后走内置排版，不依赖 WPS COM。

实测本机只有 WPS 时，COM 的 `Documents.Open` 打开 `.odt` 会一直挂起（等一个隐藏
对话框，180 秒超时才返回），而 `.doc` / `.rtf` 只要 1.5–4 秒。所以 ODT 的引擎顺序是：

1. 有 LibreOffice → 交给它（版式完整）；
2. 有 Microsoft Word（ProgID 为 `Word.Application`）→ 交给 Word COM；
3. 否则 → 把标题 / 段落 / 列表 / 表格转成同构 DOCX，再复用 `DocxToPdfConverter`
   的内置排版渲染（与 docx→pdf 没有 Office 时的兜底行为一致）。

不猜、不静默：内核排版只保证「文字齐全、可复制、有分页」，能力标签如实写「内置排版」。
"""

from __future__ import annotations

import logging
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat

from .contracts import ConversionContext
from .docx_pdf import DocxToPdfConverter

logger = logging.getLogger(__name__)

_OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"

_MAX_REPEAT = 64  # 行尾空单元格常用 number-columns-repeated="1024"，截断防爆内存
_MAX_COLUMNS = 64


def _inline_text(element: ET.Element) -> str:
    """取 text:p / text:h 的可见文字，展开 text:s、text:tab、text:line-break 与嵌套 span。"""
    parts: list[str] = []
    if element.text:
        parts.append(element.text)
    for child in element:
        if child.tag == f"{_TEXT}s":
            raw = child.get(f"{_TEXT}c", "1")
            try:
                count = max(1, min(int(raw), _MAX_REPEAT))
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
    return "".join(parts).strip()


def _cell_text(cell: ET.Element) -> str:
    """单元格文本：按段落拼接，嵌套列表里的段落一并算进来。"""
    chunks: list[str] = []
    for node in cell.iter():
        if node.tag in {f"{_TEXT}p", f"{_TEXT}h"}:
            # 嵌套在子列表里的段落会被这里重复计数一次？iter 是扁平的，每个 p 只到一次。
            text = _inline_text(node)
            if text:
                chunks.append(text)
    return "\n".join(chunks)


def _row_cells(row: ET.Element) -> list[str]:
    cells: list[str] = []
    for child in row:
        if child.tag not in {f"{_TABLE}table-cell", f"{_TABLE}covered-table-cell"}:
            continue
        raw = child.get(f"{_TABLE}number-columns-repeated", "1")
        try:
            repeat = max(1, min(int(raw), _MAX_REPEAT))
        except ValueError:
            repeat = 1
        text = _cell_text(child) if child.tag.endswith("table-cell") else ""
        cells.extend([text] * repeat)
    while cells and not cells[-1]:
        cells.pop()
    return cells[:_MAX_COLUMNS]


def _table_rows(table: ET.Element) -> list[list[str]]:
    rows: list[list[str]] = []

    def visit(node: ET.Element) -> None:
        for child in node:
            if child.tag == f"{_TABLE}table-row":
                rows.append(_row_cells(child))
            elif child.tag in {
                f"{_TABLE}table-header-rows",
                f"{_TABLE}table-rows",
                f"{_TABLE}table-row-group",
            }:
                visit(child)

    visit(table)
    return rows


def _outline_level(element: ET.Element) -> int:
    raw = element.get(f"{_TEXT}outline-level", "1")
    try:
        return max(1, min(int(raw), 9))
    except ValueError:
        return 1


def _append_images(paragraph, element: ET.Element, archive: zipfile.ZipFile | None) -> None:
    """把段落内 draw:frame 引用的包内图片嵌入 DOCX（失败记日志跳过）。"""
    if archive is None:
        return
    from docx.shared import Inches

    for frame in element.iter(f"{_DRAW}frame"):
        image = next(frame.iter(f"{_DRAW}image"), None)
        if image is None:
            continue
        href = image.get(_XLINK_HREF, "").strip()
        if not href or href.startswith(("http:", "https:", "data:")):
            continue
        try:
            blob = archive.read(href)
        except (KeyError, OSError):
            logger.debug("ODT 图片缺失: %s", href)
            continue
        if not blob:
            continue
        try:
            from PIL import Image

            with Image.open(BytesIO(blob)) as picture:
                width_px, _ = picture.size
            width_inches = min(max(width_px / 96.0, 0.5), 6.0)
            paragraph.add_run().add_picture(BytesIO(blob), width=Inches(width_inches))
        except Exception:
            logger.debug("ODT 图片嵌入失败: %s", href, exc_info=True)


def _emit_list(
    element: ET.Element, document, depth: int, ordered: bool, archive: zipfile.ZipFile | None
) -> None:
    ordinal = 0
    for item in element.findall(f"{_TEXT}list-item"):
        ordinal += 1
        prefix = f"{ordinal}. " if ordered else "• "
        indent = "    " * depth
        for child in item:
            if child.tag == f"{_TEXT}p":
                text = _inline_text(child)
                if text:
                    paragraph = document.add_paragraph(f"{indent}{prefix}{text}")
                    _append_images(paragraph, child, archive)
                else:
                    _append_images(document.add_paragraph(), child, archive)
            elif child.tag in {f"{_TEXT}list", f"{_TEXT}list-header"}:
                _emit_list(child, document, depth + 1, ordered=False, archive=archive)


def _emit_table(element: ET.Element, document) -> None:
    rows = _table_rows(element)
    if not rows:
        return
    columns = max(len(row) for row in rows)
    if columns == 0:
        return
    table = document.add_table(rows=len(rows), cols=columns)
    try:
        table.style = "Table Grid"
    except (KeyError, ValueError):  # pragma: no cover - 默认模板一定带 Table Grid
        pass
    for row_index, row in enumerate(rows):
        for column_index, text in enumerate(row):
            table.cell(row_index, column_index).text = text


def _emit(container: ET.Element, document, archive: zipfile.ZipFile | None = None) -> None:
    for child in container:
        tag = child.tag
        if tag == f"{_TEXT}h":
            text = _inline_text(child)
            if text:
                paragraph = document.add_heading(text, level=_outline_level(child))
                _append_images(paragraph, child, archive)
        elif tag == f"{_TEXT}p":
            paragraph = document.add_paragraph(_inline_text(child))
            _append_images(paragraph, child, archive)
        elif tag == f"{_TEXT}list":
            style = child.get(f"{_TEXT}style-name", "")
            _emit_list(
                child,
                document,
                0,
                ordered=style.lower().startswith("number"),
                archive=archive,
            )
        elif tag == f"{_TABLE}table":
            _emit_table(child, document)
        elif tag in {f"{_TEXT}section", f"{_TABLE}table-header-rows", f"{_TABLE}index-body"}:
            _emit(child, document, archive)


def odt_to_docx(source: Path):
    """把 ODT 的 content.xml 转成 python-docx 的 Document（内存对象）。"""
    import docx

    try:
        archive = zipfile.ZipFile(source)
    except zipfile.BadZipFile as error:
        raise ConversionError("ODT 文件不是合法的 ZIP 包，可能已损坏") from error
    with archive:
        try:
            payload = archive.read("content.xml")
        except KeyError as error:
            raise ConversionError("ODT 文件缺少 content.xml，可能已损坏") from error
        try:
            root = ET.fromstring(payload)  # noqa: S314 - 本地文件
        except ET.ParseError as error:
            raise ConversionError(f"ODT 的 content.xml 解析失败：{error}") from error
        body = root.find(f"{_OFFICE}body/{_OFFICE}text")
        if body is None:
            raise ConversionError("ODT 文件没有正文（office:text）")
        document = docx.Document()
        _emit(body, document, archive)
        return document


class OdtToPdfConverter:
    """odt → pdf：LibreOffice → Microsoft Word COM → 内置排版（跳过 WPS COM）。"""

    def __init__(self, engine) -> None:
        self._engine = engine

    def convert(self, context: ConversionContext) -> None:
        libreoffice = getattr(self._engine, "libreoffice", None)
        if libreoffice is not None and libreoffice.available:
            try:
                libreoffice.convert_to(context.source_path, context.target_path, context.key.target)
                return
            except ConversionError:
                pass
        com = getattr(self._engine, "com", None)
        odt_format = FileFormat("odt")
        # 实测 WPS 的 COM 打开 .odt 会卡在 Documents.Open（一直等到 180 秒超时），
        # 且 WPS 还占用了 `Word.Application` 这个 ProgID —— 必须看 COM 服务器路径，
        # 只有真正的 Microsoft Word 才走 COM，否则直接内置排版。
        if com is not None and com.progid_for(odt_format) and not com.is_wps(odt_format):
            try:
                com.convert_to(context.source_path, context.target_path, context.key.target)
                return
            except ConversionError:
                pass
        self._render(context)

    def _render(self, context: ConversionContext) -> None:
        document = odt_to_docx(context.source_path)
        with tempfile.TemporaryDirectory(prefix="odt_pdf_") as folder:
            docx_path = Path(folder) / "odt_source.docx"
            document.save(str(docx_path))
            inner = ConversionContext(
                key=ConversionKey(FileFormat("docx"), FileFormat("pdf")),
                source_path=docx_path,
                target_path=context.target_path,
                should_abort=context.should_abort,
                report_progress=context.report_progress,
            )
            DocxToPdfConverter(None).convert(inner)


__all__ = ("OdtToPdfConverter", "odt_to_docx")
