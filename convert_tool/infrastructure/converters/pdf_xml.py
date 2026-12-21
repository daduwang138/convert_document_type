"""PDF → 通用结构 XML（决策点 1：不做 Tagged PDF 合规标签，只做结构树）。

结构刻意保持"薄而稳"，方便下游 XSLT/脚本直接消费：

```xml
<pdf source="x.pdf" pages="3" producer="convert_tool/1">
  <page number="1" width="595.28" height="841.89">
    <heading level="1" x="60.1" y="71.5">主要统计指标解释</heading>
    <paragraph x="67.2" y="146.2" w="219.8" h="10">人口数  指…</paragraph>
    <list x=…><item>…</item></list>
    <table x=…><row><cell>姓名</cell><cell>成绩</cell></row></table>
    <image x=… y=… w=… h=… width="…" height="…" src="data:image/png;base64,…"/>
  </page>
</pdf>
```

坐标单位是 PDF 点（1 pt = 1/72 inch），原点在左上角；页面宽高按页给出，便于跨页对齐。
与 `pdf → html` 共用同一套块判定（`page_semantic_blocks`），两种输出结构一致。
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as _escape  # noqa: F401  （保留给将来的属性转义）

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext
from .input_guard import guard_pdf
from .pdf_html import page_semantic_blocks


def _pymupdf():
    import pymupdf

    return pymupdf


def _bbox_attrs(element: ET.Element, bbox) -> None:
    if not bbox:
        return
    x0, y0, x1, y1 = bbox
    element.set("x", f"{x0:.2f}")
    element.set("y", f"{y0:.2f}")
    element.set("w", f"{max(0.0, x1 - x0):.2f}")
    element.set("h", f"{max(0.0, y1 - y0):.2f}")


def pdf_to_structure_xml(path: Path, context: ConversionContext) -> str:
    pymupdf = _pymupdf()
    from .pdf import _ensure_decryptable
    from .pdf_markdown import _body_font_size

    document = pymupdf.open(path)
    try:
        _ensure_decryptable(document)
        if document.page_count == 0:
            raise ConversionError("PDF 中没有可导出的页面")
        body = _body_font_size(document)
        root = ET.Element(
            "pdf",
            {
                "source": path.name,
                "pages": str(document.page_count),
                "producer": "convert_tool",
            },
        )
        block_total = 0
        text_block_total = 0
        total = document.page_count
        for index, page in enumerate(document):
            context.abort_if_requested()
            page_element = ET.SubElement(
                root,
                "page",
                {
                    "number": str(index + 1),
                    "width": f"{page.rect.width:.2f}",
                    "height": f"{page.rect.height:.2f}",
                },
            )
            for block in page_semantic_blocks(page, body):
                block_total += 1
                kind = block["kind"]
                if kind != "image":
                    text_block_total += 1
                if kind == "heading":
                    element = ET.SubElement(
                        page_element,
                        "heading",
                        {"level": str(block["level"]), "size": f"{block['size']:.1f}"},
                    )
                    element.text = block["text"]
                    _bbox_attrs(element, block.get("bbox"))
                elif kind == "paragraph":
                    element = ET.SubElement(
                        page_element, "paragraph", {"size": f"{block['size']:.1f}"}
                    )
                    element.text = block["text"]
                    _bbox_attrs(element, block.get("bbox"))
                elif kind == "list":
                    element = ET.SubElement(page_element, "list")
                    _bbox_attrs(element, block.get("bbox"))
                    for item in block["items"]:
                        ET.SubElement(element, "item").text = item
                elif kind == "table":
                    element = ET.SubElement(page_element, "table")
                    _bbox_attrs(element, block.get("bbox"))
                    for row in block["rows"]:
                        row_element = ET.SubElement(element, "row")
                        for cell in row:
                            ET.SubElement(row_element, "cell").text = cell
                elif kind == "image":
                    element = ET.SubElement(
                        page_element,
                        "image",
                        {
                            "width": str(block.get("width", 0)),
                            "height": str(block.get("height", 0)),
                            "src": str(block.get("src", "")),
                        },
                    )
                    _bbox_attrs(element, block.get("bbox"))
            context.progress((index + 1) * 100 / total if total else 100)
        root.set("blocks", str(block_total))
    finally:
        document.close()

    if text_block_total == 0:
        raise ConversionError(
            "该 PDF 没有文本层（疑似扫描件）；请先做 OCR，或改用「PDF → 图片」导出"
        )
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


class PdfToXmlConverter:
    @guard_pdf
    def convert(self, context: ConversionContext) -> None:
        context.abort_if_requested()
        xml = pdf_to_structure_xml(context.source_path, context)
        context.target_path.write_text(xml, encoding="utf-8")
