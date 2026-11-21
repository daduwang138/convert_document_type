"""批量发票台账：多份发票 PDF → 一张汇总 Excel。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .extraction import INVOICE, extract

_pymupdf = load_pymupdf

# 这几列写成数值，便于在 Excel 里直接求和。
_AMOUNT_FIELDS = {"total_amount", "tax_amount", "amount"}
_FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")


def _safe_text(value: str) -> str:
    """防公式注入：以触发字符开头的文本前加单引号，避免被 Excel 当作公式执行。"""
    text = str(value)
    return f"'{text}" if text.startswith(_FORMULA_TRIGGERS) else text


def _to_amount(raw: str) -> float | str:
    cleaned = raw.replace("¥", "").replace("￥", "").replace(",", "").strip()
    if not cleaned:
        return ""
    try:
        return float(cleaned)
    except ValueError:
        return _safe_text(raw)


def _read_text(path: Path) -> str:
    pymupdf = _pymupdf()
    document = pymupdf.open(str(path))
    try:
        return "\n".join(page.get_text("text") for page in document)
    finally:
        document.close()


def build_ledger(sources: Sequence[Path], target: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    rows: list[dict[str, str]] = []
    skipped: list[tuple[str, str]] = []
    for path in sources:
        try:
            text = _read_text(path)
        except Exception as error:  # 第三方库对损坏文件抛的异常类型不可枚举
            skipped.append((path.name, f"无法读取：{type(error).__name__}"))
            continue
        if not text.strip():
            skipped.append((path.name, "无文本层（扫描件请先 OCR）"))
            continue
        values = extract(text, INVOICE)
        if not values:
            skipped.append((path.name, "未识别到发票字段"))
            continue
        rows.append({**values, "_source": path.name})

    if not rows:
        raise InvalidOperationInputError(
            "未从任何文件中提取到发票字段（请确认是电子发票，扫描件需先 OCR）"
        )

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "发票台账"
    headers = ["来源文件", *(rule.label for rule in INVOICE.fields)]
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font = Font(bold=True)

    for values in rows:
        line: list[object] = [_safe_text(values["_source"])]
        for rule in INVOICE.fields:
            raw = values.get(rule.name, "")
            line.append(_to_amount(raw) if rule.name in _AMOUNT_FIELDS else _safe_text(raw))
        sheet.append(line)

    # 金额列底部加 SUM，方便直接看合计。
    total_row = len(rows) + 2
    sheet.cell(row=total_row, column=1, value="合计").font = Font(bold=True)
    for offset, rule in enumerate(INVOICE.fields, start=2):
        if rule.name not in _AMOUNT_FIELDS:
            continue
        column = get_column_letter(offset)
        cell = sheet.cell(
            row=total_row, column=offset, value=f"=SUM({column}2:{column}{len(rows) + 1})"
        )
        cell.font = Font(bold=True)

    for offset, header in enumerate(headers, start=1):
        width = max(len(str(header)) * 2, 14)
        sheet.column_dimensions[get_column_letter(offset)].width = width

    if skipped:
        report = workbook.create_sheet("未识别")
        report.append(["文件", "原因"])
        for cell in report[1]:
            cell.font = Font(bold=True)
        for name, reason in skipped:
            report.append([_safe_text(name), _safe_text(reason)])
        report.column_dimensions["A"].width = 34
        report.column_dimensions["B"].width = 34

    workbook.save(str(target))
