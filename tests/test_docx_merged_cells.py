"""电子发票类 PDF → Word 的两个真实缺陷回归。

1. 矢量碎片：电子发票是矢量绘制的（二维码模块、章文笔画各是独立小图形），
   pdf2docx 的轮廓检测把它们切成 20+ 个区域并逐块渲染成图片，插入 Word 后
   散成大量碎片（用户看到「一堆乱码」）。
2. 合并单元格展开：pdf2docx 不写 gridSpan，横向合并的单元格被展开成多个
   并列格并**复制内容**，用户在 Word 里看到整行内容重复。
"""

from __future__ import annotations

from pathlib import Path

import pytest

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _make_table_docx(path: Path, rows: list[list[str]]) -> None:
    from docx import Document

    document = Document()
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    for row_index, values in enumerate(rows):
        for column_index, value in enumerate(values):
            table.cell(row_index, column_index).text = value
    document.save(str(path))


def _physical_cells(row) -> list[str]:
    return [
        "".join(node.text or "" for node in cell.iter(f"{W}t")).strip()
        for cell in row._tr.findall(f"{W}tc")
    ]


def test_restore_merged_columns_marks_repeated_cells_as_merged(tmp_path):
    """相邻且内容相同的单元格应还原为 gridSpan 合并，而不是保留重复内容。"""
    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_merged_columns,
    )

    path = tmp_path / "a.docx"
    _make_table_docx(path, [["名称：甲公司", "名称：甲公司", "销售方"], ["备注", "备注", "备注"]])
    before = _physical_cells(Document_rows(path)[0])

    merged = restore_merged_columns(path)

    from docx import Document

    rows = Document(str(path)).tables[0].rows
    assert merged == 2
    assert _physical_cells(rows[0]) == ["名称：甲公司", "销售方"]
    assert _physical_cells(rows[1]) == ["备注"]
    # gridSpan 已写入
    spans = rows[0]._tr.findall(f"{W}tc")[0].find(f"{W}tcPr").find(f"{W}gridSpan")
    assert spans is not None and spans.get(f"{W}val") == "2"
    assert before  # 转换前确实存在重复


def Document_rows(path: Path):
    from docx import Document

    return list(Document(str(path)).tables[0].rows)


def test_restore_merged_columns_keeps_distinct_cells(tmp_path):
    """内容不同的相邻单元格不得被合并。"""
    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_merged_columns,
    )

    path = tmp_path / "b.docx"
    _make_table_docx(path, [["甲", "乙", "丙"], ["1", "2", "3"]])
    merged = restore_merged_columns(path)

    from docx import Document

    rows = Document(str(path)).tables[0].rows
    assert merged == 0
    assert _physical_cells(rows[0]) == ["甲", "乙", "丙"]


@pytest.mark.skipif(
    not Path("tests/测试文件/电子发票 (6).pdf").is_file(),
    reason="缺少电子发票样本",
)
def test_invoice_conversion_has_no_vector_fragments(tmp_path):
    """矢量碎片必须消失：碎片图数量应大幅减少且内容不丢。"""
    import io
    import zipfile

    from PIL import Image

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    source = Path("tests/测试文件/电子发票 (6).pdf")
    target = tmp_path / "invoice.docx"
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, target))

    archive = zipfile.ZipFile(target)
    images = [name for name in archive.namelist() if name.startswith("word/media/")]
    sizes = []
    for name in images:
        with Image.open(io.BytesIO(archive.read(name))) as image:
            sizes.append(image.size)
    archive.close()
    # 基线是 25 张碎片（12×12~56×56 的矢量碎片），修复后只剩少数几张
    assert len(images) <= 6, f"仍存在矢量碎片：{len(images)} 张"
    # 碎片特征是小尺寸；椭圆监制章整体栅格化后是大图，必须仍然存在
    assert any(width >= 150 and height >= 100 for width, height in sizes), (
        f"监制章未保留：图片尺寸 {sizes}"
    )


@pytest.mark.skipif(
    not Path("tests/测试文件/电子发票 (6).pdf").is_file(),
    reason="缺少电子发票样本",
)
def test_invoice_text_is_not_lost_after_rasterizing(tmp_path):
    """栅格化监制章不得吃掉文字层内容。"""
    import re
    import sys
    import zipfile

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import pymupdf

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry
    from tools.eval_conversion import char_recall

    source = Path("tests/测试文件/电子发票 (6).pdf")
    document = pymupdf.open(str(source))
    reference = "\n".join(page.get_text("text") for page in document)
    document.close()

    target = tmp_path / "invoice.docx"
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, target))

    archive = zipfile.ZipFile(target)
    xml = archive.read("word/document.xml").decode("utf-8")
    archive.close()
    produced = "\n".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))
    assert char_recall(reference, produced) >= 0.98


@pytest.mark.skipif(
    not Path("tests/测试文件/电子发票 (6).pdf").is_file(),
    reason="缺少电子发票样本",
)
def test_invoice_table_has_no_duplicated_columns(tmp_path):
    """合并单元格还原后，表格里不应再有整列重复内容。"""
    from docx import Document

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    source = Path("tests/测试文件/电子发票 (6).pdf")
    target = tmp_path / "invoice.docx"
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, target))

    document = Document(str(target))
    for table in document.tables:
        for row in table.rows:
            cells = _physical_cells(row)
            assert len(cells) == len(set(cells)) or all(
                cells[index] != cells[index - 1] for index in range(1, len(cells))
            ), f"仍有相邻重复单元格：{cells}"
