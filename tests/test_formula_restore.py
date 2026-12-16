"""公式 OMML 还原的结构覆盖测试。"""

import zipfile

from docx import Document

from convert_tool.infrastructure.converters.docx_layout_fidelity import restore_formulas


def test_restore_formulas_inside_table_cells(tmp_path) -> None:
    path = tmp_path / "table-formula.docx"
    document = Document()
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "α² + β² = γ²"
    document.save(path)

    changed = restore_formulas(path)

    assert changed == 1
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" in xml or "oMath>" in xml
