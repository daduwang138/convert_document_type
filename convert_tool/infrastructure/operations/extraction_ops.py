"""数据抽取操作：模板字段抽取、发票台账与分类归档。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .params import _int_param

_pymupdf = load_pymupdf


def extract_fields(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """按领域模板抽取字段，输出结构稳定的 JSON。params: template=invoice|contract|resume。"""
    import json

    from .extraction import extract, parse_template

    try:
        template = parse_template(params.get("template") or "")
    except ValueError as error:
        raise InvalidOperationInputError(str(error)) from error

    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        if document.page_count == 0:
            raise InvalidOperationInputError("PDF 中没有可抽取的页面")
        text = "\n".join(page.get_text("text") for page in document)
    finally:
        document.close()
    if not text.strip():
        raise InvalidOperationInputError(
            "该 PDF 没有文本层（疑似扫描件），请先 OCR 生成文本层后再抽取"
        )

    values = extract(text, template)
    if not values:
        raise InvalidOperationInputError(
            f"未按「{template.label}」模板提取到任何字段，请确认模板与文档类型匹配"
        )
    expected = [rule.name for rule in template.fields]
    payload = {
        "template": template.key,
        "template_label": template.label,
        "source": sources[0].name,
        "fields": values,
        "missing": [name for name in expected if name not in values],
        "coverage": f"{len(values)}/{len(expected)}",
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def invoice_ledger(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """批量发票 → Excel 台账（每行一张发票，金额列带合计公式）。"""
    from .ledger import build_ledger

    build_ledger(sources, target)


def classify_archive(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """按领域模板命中数分类并打包 ZIP。params: min_fields=判定阈值（默认 2）。"""
    from .classify import build_archive

    min_fields = _int_param(params, "min_fields", 2, 1, 10)
    build_archive(sources, target, min_fields)
