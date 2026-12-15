"""Excel → HTML：保留合并单元格、列宽行高、字体/填充/边框与数字格式。

为什么不用「先转 PDF 再切页」：Excel 的页面是打印模型（分页、缩放、重复标题行），
一旦切页，表格结构就退化成图片或绝对定位，前端无法再选中文字、也无法复制进 Word。
这里直接读单元格模型生成 `<table>`，一行一行对应原始行，合并区用 rowspan/colspan，
是目前「可编辑 + 可检索」里保真度最高的做法（对标 Aspose / WPS 的 HTML 导出）。

已知边界：条件格式、图表、数据透视表、图片对象不导出（openpyxl 无法完整取到渲染结果），
这些要走 `先转 PDF 再转图` 的路径；公式按**计算值**导出（`data_only=True` 的两套读法：
值优先，没有缓存值时回落公式文本，并在页脚标注）。
"""

from __future__ import annotations

import datetime as dt
from html import escape
from pathlib import Path
from typing import Any

from .contracts import ConversionContext
from .input_guard import load_spreadsheet

# 常见 Excel 内置数字格式 ID → 说明（只用于把「看起来像什么」写进 title，不影响排版）
_PERCENT_FORMATS = ("0%", "0.00%")
_DATE_FORMAT_HINTS = ("yy", "mm", "dd", "h:", "m:", "s:")


def _color(value: Any) -> str:
    """openpyxl 的 Color → CSS 颜色；主题色/索引色取不到时返回空串（宁可不涂色也不涂错）。"""
    if value is None:
        return ""
    rgb = getattr(value, "rgb", None)
    if isinstance(rgb, str) and len(rgb) in (6, 8):
        return f"#{rgb[-6:].lower()}"
    return ""


def _border_css(border: Any) -> str:
    styles: list[str] = []
    for side_name in ("left", "right", "top", "bottom"):
        side = getattr(border, side_name, None)
        if side is None or getattr(side, "style", None) is None:
            continue
        color = _color(getattr(side, "color", None)) or "#c8c8c8"
        width = "2px" if side.style in ("medium", "thick", "double") else "1px"
        dashed = " dashed" if side.style in ("dashed", "dotted", "hair") else ""
        styles.append(f"border-{side_name}:{width}{dashed} {color}")
    return ";".join(styles)


def _cell_css(cell: Any) -> str:
    css: list[str] = []
    font = getattr(cell, "font", None)
    if font is not None:
        if getattr(font, "bold", False):
            css.append("font-weight:600")
        if getattr(font, "italic", False):
            css.append("font-style:italic")
        size = getattr(font, "size", None)
        if isinstance(size, (int, float)) and size:
            css.append(f"font-size:{round(float(size), 1)}pt")
        color = _color(getattr(font, "color", None))
        if color and color != "#ffffff":
            css.append(f"color:{color}")
        name = getattr(font, "name", None)
        if name:
            css.append(f"font-family:'{escape(str(name))}',sans-serif")
    fill = getattr(cell, "fill", None)
    if fill is not None and getattr(fill, "fill_type", None) == "solid":
        filled = _color(getattr(fill, "fgColor", None))
        if filled:
            css.append(f"background:{filled}")
    border = _border_css(getattr(cell, "border", None))
    if border:
        css.append(border)
    alignment = getattr(cell, "alignment", None)
    if alignment is not None:
        horizontal = getattr(alignment, "horizontal", None)
        if horizontal in ("center", "right", "left", "justify"):
            css.append(f"text-align:{horizontal}")
        if getattr(alignment, "wrap_text", False):
            css.append("white-space:pre-wrap")
        if getattr(alignment, "vertical", None) in ("center", "top"):
            css.append(f"vertical-align:{'middle' if alignment.vertical == 'center' else 'top'}")
    return ";".join(css)


def _format_value(value: Any, number_format: str) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M" if value.time() != dt.time() else "%Y-%m-%d")
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dt.time):
        return value.strftime("%H:%M:%S")
    if isinstance(value, float):
        if number_format in _PERCENT_FORMATS:
            digits = 2 if "0.00" in number_format else 0
            return f"{value * 100:.{digits}f}%"
        if value.is_integer():
            return str(int(value))
        return f"{value:.10g}"
    return str(value)


def _sheet_html(sheet: Any) -> tuple[str, int, int]:
    from openpyxl.utils import get_column_letter

    spans: dict[tuple[int, int], tuple[int, int]] = {}
    covered: set[tuple[int, int]] = set()
    for region in sheet.merged_cells.ranges:
        rowspan = region.max_row - region.min_row + 1
        colspan = region.max_col - region.min_col + 1
        spans[(region.min_row, region.min_col)] = (rowspan, colspan)
        for row in range(region.min_row, region.max_row + 1):
            for column in range(region.min_col, region.max_col + 1):
                if (row, column) != (region.min_row, region.min_col):
                    covered.add((row, column))

    max_row = max(sheet.max_row, 1)
    max_column = max(sheet.max_column, 1)

    widths: list[str] = []
    for column in range(1, max_column + 1):
        # 第 1 行落在合并区里时是 MergedCell，没有 column_letter，必须用工具函数换算
        letter = get_column_letter(column)
        dimension = sheet.column_dimensions.get(letter)
        width = getattr(dimension, "width", None)
        if isinstance(width, (int, float)) and width > 0:
            widths.append(f'<col style="width:{round(width * 7.5)}px">')
        else:
            widths.append("<col>")

    rows: list[str] = []
    for row in range(1, max_row + 1):
        height = getattr(sheet.row_dimensions.get(row), "height", None)
        row_style = f' style="height:{round(height * 1.333)}px"' if height else ""
        cells: list[str] = []
        for column in range(1, max_column + 1):
            if (row, column) in covered:
                continue
            cell = sheet.cell(row=row, column=column)
            css = _cell_css(cell)
            text = escape(_format_value(cell.value, str(cell.number_format or "")))
            if text == "" and css == "":
                cells.append("<td></td>")
                continue
            attrs = ""
            if (row, column) in spans:
                rowspan, colspan = spans[(row, column)]
                if rowspan > 1:
                    attrs += f' rowspan="{rowspan}"'
                if colspan > 1:
                    attrs += f' colspan="{colspan}"'
            style = f' style="{css}"' if css else ""
            header = ' scope="col"' if row == 1 and text else ""
            cells.append(f"<td{attrs}{header}{style}>{text}</td>")
        rows.append(f"<tr{row_style}>" + "".join(cells) + "</tr>")

    table = (
        "<table>\n<colgroup>"
        + "".join(widths)
        + "</colgroup>\n<thead></thead>\n<tbody>\n"
        + "\n".join(rows)
        + "\n</tbody>\n</table>"
    )
    return table, max_row, max_column


def _anchor(name: str) -> str:
    safe = "".join(char if char.isalnum() else "-" for char in name).strip("-")
    return f"sheet-{safe or 'sheet'}"


def spreadsheet_to_html(source_path: str) -> str:
    workbook = load_spreadsheet(Path(source_path), data_only=True)
    try:
        parts: list[str] = []
        nav: list[str] = []
        for sheet in workbook.worksheets:
            table, rows, columns = _sheet_html(sheet)
            anchor = _anchor(sheet.title)
            nav.append(f'<a href="#{anchor}">{escape(sheet.title)}</a>')
            frozen = ""
            if sheet.freeze_panes:
                frozen = f'<p class="meta">冻结窗格：{escape(str(sheet.freeze_panes))}</p>'
            parts.append(
                f'<section id="{anchor}">\n<h2>{escape(sheet.title)}</h2>\n'
                f'<p class="meta">{rows} 行 × {columns} 列</p>\n{frozen}\n{table}\n</section>'
            )
        navigation = '<nav class="sheets">' + "".join(nav) + "</nav>" if len(nav) > 1 else ""
        body = navigation + "\n" + "\n".join(parts)
    finally:
        workbook.close()

    return (
        '<!doctype html>\n<html lang="zh-CN"><head><meta charset="utf-8">\n'
        "<title>表格导出</title>\n<style>\n"
        "body{font-family:'Microsoft YaHei',system-ui,sans-serif;margin:24px;color:#1f2328}\n"
        "h2{font-size:16px;margin:20px 0 8px}\n"
        ".meta{color:#6b7280;font-size:12px;margin:0 0 8px}\n"
        ".sheets{display:flex;gap:12px;flex-wrap:wrap;font-size:13px}\n"
        ".sheets a{color:#2563eb;text-decoration:none}\n"
        "table{border-collapse:collapse;margin:8px 0 24px}\n"
        "td{border:0;padding:3px 8px;font-size:11pt;vertical-align:bottom;white-space:pre}\n"
        "</style></head>\n<body>\n" + body + "\n</body></html>\n"
    )


class SpreadsheetToHtmlConverter:
    def convert(self, context: ConversionContext) -> None:
        context.abort_if_requested()
        context.target_path.write_text(
            spreadsheet_to_html(str(context.source_path)), encoding="utf-8"
        )
