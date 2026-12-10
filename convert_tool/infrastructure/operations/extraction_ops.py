"""数据抽取操作：模板字段抽取、发票台账与分类归档。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .params import ClassifyParams

_pymupdf = load_pymupdf


def _lines_by_position(page) -> list[str]:
    """按坐标重建文本行：同一 y 的单词按 x 排序拼接。

    电子发票等 PDF 的标签与值常分属不同文本块，`get_text("text")` 按内容流
    输出会打乱相邻关系（"发票号码:" 与号码分离）。按 y 聚类、行内按 x 排序
    可恢复「标签：值」的同行关系，正则才能命中。
    """
    words = page.get_text("words")
    if not words:
        return []
    rows: list[tuple[float, list[tuple[float, str]]]] = []
    for x0, y0, _x1, y1, text, *_rest in words:
        center = (y0 + y1) / 2
        placed = False
        for row_center, items in rows:
            if abs(center - row_center) <= 4:
                items.append((x0, text))
                placed = True
                break
        if not placed:
            rows.append((center, [(x0, text)]))
    rows.sort(key=lambda item: item[0])
    return [" ".join(text for _, text in sorted(items)) for _, items in rows]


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
        text = "\n".join("\n".join(_lines_by_position(page)) for page in document)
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
    """按领域模板命中数分类并打包 ZIP。min_fields=判定阈值（默认 2）。"""
    from .classify import build_archive

    opts = ClassifyParams.from_mapping(params)
    build_archive(sources, target, opts.min_fields)
