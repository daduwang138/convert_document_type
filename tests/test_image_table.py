"""表格截图 → Excel（P5）：行列重建逻辑用合成文本块验证，不依赖 OCR 召回率。"""

from __future__ import annotations

import openpyxl
import pytest

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import (
    ConversionKey,
    CoordinateSpace,
    FileFormat,
    OcrGeometry,
    OcrLine,
    OcrPage,
    OcrStatus,
)
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.image_table import ImageTableToXlsxConverter
from convert_tool.infrastructure.tables.image_table import (
    CellText,
    _prefer_structure,
    _sparse,
    build_matrix,
    build_matrix_anchored,
    extract_tables,
    normalize_text,
)

# 三行三列的规整表格（坐标单位任意，逻辑只看相对位置）
CELLS = [
    CellText("姓名", (20, 20, 80, 50)),
    CellText("部门", (120, 20, 180, 50)),
    CellText("金额", (220, 20, 280, 50)),
    CellText("张三", (20, 70, 80, 100)),
    CellText("研发部", (120, 70, 180, 100)),
    CellText("1200", (220, 70, 280, 100)),
    CellText("李四", (20, 120, 80, 150)),
    CellText("市场部", (120, 120, 180, 150)),
    CellText("980", (220, 120, 280, 150)),
]


def test_build_matrix_recovers_rows_and_columns():
    matrix = build_matrix(CELLS)

    assert len(matrix) == 3
    assert matrix[0] == ["姓名", "部门", "金额"]
    assert matrix[1] == ["张三", "研发部", "1200"]
    assert matrix[2] == ["李四", "市场部", "980"]


def test_missing_cell_becomes_blank():
    cells = [cell for cell in CELLS if cell.text != "研发部"]

    matrix = build_matrix(cells)

    assert matrix[1] == ["张三", "", "1200"]


def test_rows_are_sorted_top_to_bottom():
    shuffled = list(reversed(CELLS))

    matrix = build_matrix(shuffled)

    assert matrix[0][0] == "姓名"
    assert matrix[-1][0] == "李四"


def test_single_column_is_not_treated_as_table():
    cells = [
        CellText(f"第{index}行", (20, 20 + index * 50, 120, 50 + index * 50)) for index in range(4)
    ]

    assert build_matrix(cells) == []


def test_normalize_joins_cjk_fragments():
    assert normalize_text("研 发 部") == "研发部"
    assert normalize_text("Hello World") == "Hello World"


def _page(lines: list[tuple[str, tuple[float, float, float, float]]]) -> OcrPage:
    return OcrPage(
        page=0,
        lines=tuple(text for text, _ in lines),
        boxes=tuple(OcrLine(text=text, bbox=bbox) for text, bbox in lines),
        geometry=OcrGeometry(render_zoom=2.0, space=CoordinateSpace.IMAGE_PIXEL),
    )


def test_extract_tables_reads_ocr_pages():
    page = _page([(cell.text, cell.bbox) for cell in CELLS])

    tables = extract_tables([page])

    assert len(tables) == 1
    assert tables[0][1] == ["张三", "研发部", "1200"]


class _FakeEngine:
    status = OcrStatus(engine="fake", available=True, reason="")

    def __init__(self, pages) -> None:
        self._pages = pages

    def recognize_image_boxes(self, image: bytes):
        return self._pages[0].boxes


def test_anchor_merges_split_cells() -> None:
    """锚列里被 OCR 切开的同一格（间距远小于行距）要并回一行。"""
    cells = [
        CellText("基于临床数据的创新药智能研", (1720, 1266, 1900, 1297)),
        CellText("发", (1720, 1349, 1760, 1385)),
        CellText("医药流通联合反欺诈与风险管", (1720, 1508, 1900, 1541)),
        CellText("理", (1720, 1596, 1760, 1628)),
        CellText("医保基金联合监管", (1720, 1933, 1900, 1965)),
        CellText("甲", (1640, 1266, 1700, 1297)),
        CellText("乙", (1640, 1508, 1700, 1541)),
        CellText("丙", (1640, 1933, 1700, 1965)),
        CellText("描述一", (1920, 1266, 2100, 1297)),
        CellText("描述二", (1920, 1508, 2100, 1541)),
        CellText("描述三", (1920, 1933, 2100, 1965)),
    ]
    matrix = build_matrix_anchored(cells)
    assert len(matrix) == 3
    assert "发" in matrix[0][1]


def test_anchored_rows_merge_paragraph_cells() -> None:
    """长格被切成三块时，行锚重建要把它并回一格，而不是拆成三行。"""
    cells = [
        CellText("交通物流", (1640, 1640, 1700, 1670)),
        CellText("智慧调度", (1720, 1640, 1780, 1670)),
        CellText("整合多主体数据", (1800, 1640, 1960, 1670)),
        CellText("实现协同调度", (1800, 1675, 1960, 1705)),
        CellText("提升效率", (1800, 1710, 1960, 1740)),
        CellText("医疗健康", (1640, 1750, 1700, 1780)),
        CellText("精准研发", (1720, 1750, 1780, 1780)),
        CellText("联合临床数据", (1800, 1750, 1960, 1780)),
    ]
    matrix = build_matrix_anchored(cells)
    assert len(matrix) == 2
    assert matrix[0][0] == "交通物流"
    assert "整合多主体数据" in matrix[0][2]


def test_wide_banner_row_does_not_merge_columns() -> None:
    """横跨两列的标题行不能把列缝糊掉——多拆出的列只有 ≥3 列时才采用。"""
    cells = [
        CellText("附件：典型应用场景", (10, 10, 290, 40)),
        CellText("领域", (10, 50, 50, 80)),
        CellText("名称", (110, 50, 160, 80)),
        CellText("描述", (220, 50, 300, 80)),
        CellText("交通物流", (10, 90, 50, 120)),
        CellText("智慧调度", (110, 90, 160, 120)),
        CellText("整合多主体数据实现协同", (220, 90, 300, 120)),
    ]
    matrix = build_matrix(cells)
    assert len(matrix[0]) == 3


def test_sparse_matrix_asks_structure_model() -> None:
    """长格被拆成多行后，矩阵大半是空格，要判为「可疑」以便和模型结果对照。"""
    fragmented = [
        ["卫星遥感", "129"],
        ["", "植被覆盖变化监测、"],
        ["", "耕地土壤墒情数据"],
        ["", "作物生长"],
    ]
    assert _sparse(fragmented) is True
    dense = [["卫星遥感", "129"], ["交通物流", "128"]]
    assert _sparse(dense) is False


def test_prefer_structure_needs_coverage() -> None:
    """模型只填出零星几格时不能采信——可信数据空间 p54 是 7 格覆盖 19%，比投影差。"""
    projection = [["a", "b", "c"]] * 9
    thin = [["a", "b"], ["", "c"]]
    assert _prefer_structure(projection, thin, 37) is False
    thick = [["a", "b", "c"]] * 9
    assert _prefer_structure(projection, thick, 20) is True


def test_converter_writes_xlsx_with_bold_header(tmp_path):
    engine = _FakeEngine([_page([(cell.text, cell.bbox) for cell in CELLS])])
    target = tmp_path / "table.xlsx"
    source = tmp_path / "table.png"
    from PIL import Image

    Image.new("RGB", (300, 200), "white").save(source)

    ImageTableToXlsxConverter(engine).convert(
        ConversionContext(
            key=ConversionKey(FileFormat("png"), FileFormat("xlsx")),
            source_path=source,
            target_path=target,
        )
    )

    workbook = openpyxl.load_workbook(target)
    sheet = workbook["表格1"]
    assert sheet.max_row == 3
    assert sheet.max_column == 3
    assert sheet["C2"].value == "1200"
    assert sheet["A1"].font.bold is True


def test_converter_reports_when_no_table_found(tmp_path):
    from PIL import Image

    engine = _FakeEngine([_page([("只有一行文字", (10.0, 10.0, 200.0, 40.0))])])
    source = tmp_path / "a.png"
    Image.new("RGB", (300, 200), "white").save(source)

    with pytest.raises(ConversionError, match="未识别到表格结构"):
        ImageTableToXlsxConverter(engine).convert(
            ConversionContext(
                key=ConversionKey(FileFormat("png"), FileFormat("xlsx")),
                source_path=source,
                target_path=tmp_path / "a.xlsx",
            )
        )


def test_capability_registered_when_ocr_available():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry()
    key = ConversionKey(FileFormat("png"), FileFormat("xlsx"))
    capability = next((item for item in registry.capabilities() if item.key == key), None)

    assert capability is not None
    assert "表格截图" in capability.label
    if not capability.available:
        assert capability.reason
