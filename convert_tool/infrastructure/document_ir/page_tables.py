"""数字 PDF 页面的无框线/三线表发现与结构模型重建（P2-03）。

`assemble_document_model` 原先只处理版面已判为 TABLE 的区域：纯文本层的三线表
（booktabs）和只有排版间距的报告表常被版面拆成一行一个 BODY/FOOTER 区域，
`find_tables()` 也没有竖线可找，最终输出 0 张表。这里按页面原始 words 几何
重新分块、聚合表格行带，再交给 ``learned_table`` 的 SLANet+ 结构模型还原
行列与合并区；只替换完全落在表带内的版面区域，避免重复输出文字。
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from ..pymupdf_compat import load_pymupdf
from ..tables.image_table import CellText, build_matrix
from ..tables.learned_table import is_enabled, structure_from_image_bytes
from .model import Box, Cell, Evidence, Line, Provenance, Region, RegionType, Source, Table

# 与扫描表格链路相同的 200 dpi（2.777... 倍），保证模型看到与训练接近的字号。
PAGE_RENDER_ZOOM = 2.7777777777777777
# 行内两个词横向间隔超过该倍数（中位字高）就拆成两个候选单元格。
CELL_GAP_RATIO = 1.15
MIN_CELL_GAP = 5.0
# 已判定为表格的区域内重新切分文本块：表格列间留白常小于正文字高倍数，
# 紧密数字列会被整页口径并成一块；按词间距拆分后由结构模型把同格碎片拼回。
TABLE_CELL_GAP_RATIO = 0.45
MIN_TABLE_CELL_GAP = 3.5
# 行聚类：垂直重叠至少占较矮块高度的该比例，或中心差不超过中位行高的该比例。
ROW_OVERLAP_RATIO = 0.35
ROW_CENTER_RATIO = 0.55
# 相邻表格行之间最大允许的基线距离（中位行高倍数），超过就断成两个表带。
BAND_GAP_RATIO = 3.2
# 表格行判定：一行的文本块数量与非空文本中位长度上限（排除双栏正文长句）。
MIN_ROW_CHUNKS = 2
MAX_CELL_MEDIAN_CHARS = 16
# 单个文本块长度上限：正文/公式碎片即使中位数短，混入长句也不当作表格。
MAX_CELL_CHARS = 32
# 单元格字母/汉字量上限：与原始长度上限一致放宽到 1.5×，容纳事件名等较长表内标签。
MAX_CELL_WEIGHT = 48
# 两列表格（病历表单/键值表）要求单元格更短，避免把双栏正文当表。
TWO_COLUMN_MEDIAN_CHARS = 12
# 表带内文本块对“行×估算列”的填充率下限；图形标签/公式碎片通常很稀疏。
MIN_BAND_FILL_RATIO = 0.35
# 长文本细胞占比上限：表格以短标签/数值为主，正文灌入的假表带长句占比高。
LONG_CELL_CHARS = 14
MAX_LONG_CELL_FRACTION = 0.2
# 大表（≥12 行、≥4 列、填充率 ≥60%）常有整列长标签（事件名等），
# 仅对这类密集多列表放宽单格权重与长格占比；小表/正文碎片继续用原阈值。
LARGE_BAND_MIN_ROWS = 12
LARGE_BAND_MIN_COLUMNS = 4
LARGE_BAND_MIN_FILL = 0.6
LARGE_BAND_MAX_LONG_FRACTION = 0.35
LARGE_BAND_MIN_LONG_FRACTION = 0.25
# 页面级表带至少 3 行、6 格。
MIN_BAND_ROWS = 3
MIN_BAND_CELLS = 6
# 矢量柱状图/条形图里大量窄条是“填充+描边+多色”矩形；表格很少同时满足。
# 超过 80 个文字单元的大网格默认保守放行，只有高色阶（连续色阶热力图，≥64 色）才拒绝。
CHART_SHAPE_MIN = 8
CHART_SHAPE_RATIO = 0.45
CHART_COLOR_MIN = 4
CHART_DENSE_COLOR_MIN = 64
CHART_MAX_TEXT_UNITS = 80
# 公式排版碎片（=、∑、∫、括号部件）与普通表格数值/± 误差列的区别：
# 只有含字母/希腊字母的 ±、×、− 等才算公式单元，避免误伤数值误差表。
_FORMULA_LAYOUT_CHARS = frozenset("⎡⎢⎣⎤⎥⎦⎧⎨⎩⎪⎛⎜⎝⎞⎟⎠︁︂︃︄︅︆︇︈︉︊︋︌︍")
_FORMULA_STRONG_CHARS = frozenset("=∑∫∇∂√∞^′∥")
_FORMULA_SIGN_CHARS = frozenset("±∓×÷−+|<>≤≥≈→←")
GEOMETRY_TIGHT_COLUMN_GAP_FACTOR = 0.45
FORMULA_CELL_MIN = 3
FORMULA_CELL_FRACTION = 0.35


@dataclass(frozen=True)
class _Chunk:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return max(self.y1 - self.y0, 1.0)

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2


def is_chart_like_table(page_obj: Any, box: Box, *, text_units: int) -> bool:
    """表格包围盒内是否塞满多色窄条（矢量柱状图的柱体）。

    PyMuPDF ``find_tables`` 和页面级表带都可能把柱状图/条形图连同坐标轴标签
    当成表格；柱体是窄矩形且颜色多样，有些图表导出只填充不带描边（``color``
    为 ``None``），因此按 ``fill`` 是否存在筛选、不强制同时有描边。表格的底纹/
    框线通常是整行整列宽矩形或单色，不会满足窄条占比/多色条件。
    """
    if text_units <= 0 or box.width <= 0:
        return False
    try:
        drawings = page_obj.get_drawings()
    except Exception:
        return False
    shapes: list[Any] = []
    for drawing in drawings or ():
        rect = drawing.get("rect")
        if rect is None:
            continue
        if rect.x1 <= box.x0 or rect.x0 >= box.x1 or rect.y1 <= box.y0 or rect.y0 >= box.y1:
            continue
        fill = drawing.get("fill")
        if fill is None:
            continue
        if rect.width >= box.width * 0.15:
            continue
        shapes.append(drawing)
    if len(shapes) < CHART_SHAPE_MIN:
        return False
    if len(shapes) / text_units < CHART_SHAPE_RATIO:
        return False
    colors = {tuple(round(float(c), 2) for c in drawing["fill"]) for drawing in shapes}
    if text_units > CHART_MAX_TEXT_UNITS:
        # 大文字密度矩阵通常是真实数据表/结果矩阵，默认保守保留；只有连续色阶
        # 热力图（大量不同填充色 + 高矩形密度）才判为图内假表。
        return len(colors) >= CHART_DENSE_COLOR_MIN
    if len(colors) >= CHART_COLOR_MIN:
        return True
    if len(colors) != 2:
        return False
    # 双色堆叠/分组条形图（浅色+深色两系列）颜色数不到 4，但柱体长边
    # 随数据变化；表格单元格底纹则按固定列宽/行高成网格重复。
    # 排除灰度斑马纹/隔行底纹（颜色近中性且饱和度极低）。
    if max(max(color) - min(color) for color in colors) < 0.15:
        return False
    long_sides = {
        round(max(drawing["rect"].width, drawing["rect"].height), 1) for drawing in shapes
    }
    return len(long_sides) >= 4 and len(long_sides) / len(shapes) >= 0.25


@dataclass(frozen=True)
class PageTable:
    table: Table
    box: Box
    score: float


def _join_words(parts: Sequence[str]) -> str:
    text = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if text and text[-1].isascii() and part[0].isascii():
            text += " "
        text += part
    return text


def _page_chunks(
    page_obj: Any,
    *,
    gap_ratio: float = CELL_GAP_RATIO,
    min_gap: float = MIN_CELL_GAP,
    box: Box | None = None,
) -> list[_Chunk]:
    try:
        words = page_obj.get_text("words", sort=False)
    except Exception:
        return []
    if not words:
        return []
    heights = [float(w[3]) - float(w[1]) for w in words if w[4].strip()]
    if not heights:
        return []
    median_height = statistics.median(heights)
    threshold = max(min_gap, median_height * gap_ratio)
    by_line: dict[tuple[Any, Any], list[tuple[float, float, float, float, str]]] = {}
    for word in words:
        try:
            x0, y0, x1, y1, text, block_no, line_no = (
                float(word[0]),
                float(word[1]),
                float(word[2]),
                float(word[3]),
                str(word[4]),
                word[5],
                word[6],
            )
        except (IndexError, TypeError, ValueError):
            continue
        if not text.strip():
            continue
        if box is not None and not (
            box.x0 - 1.0 <= (x0 + x1) / 2 <= box.x1 + 1.0
            and box.y0 - 1.0 <= (y0 + y1) / 2 <= box.y1 + 1.0
        ):
            continue
        by_line.setdefault((block_no, line_no), []).append((x0, y0, x1, y1, text))
    chunks: list[_Chunk] = []
    for line_words in by_line.values():
        ordered = sorted(line_words, key=lambda item: item[0])
        group = [ordered[0]]
        for word in ordered[1:]:
            gap = word[0] - max(item[2] for item in group)
            if gap > threshold:
                chunks.append(_make_chunk(group))
                group = [word]
            else:
                group.append(word)
        chunks.append(_make_chunk(group))
    return chunks


def _make_chunk(words: Sequence[tuple[float, float, float, float, str]]) -> _Chunk:
    return _Chunk(
        text=_join_words([item[4] for item in words]),
        x0=min(item[0] for item in words),
        y0=min(item[1] for item in words),
        x1=max(item[2] for item in words),
        y1=max(item[3] for item in words),
    )


def _cluster_rows(chunks: Sequence[_Chunk]) -> list[list[_Chunk]]:
    ordered = sorted(chunks, key=lambda c: (c.center_y, c.x0))
    rows: list[list[_Chunk]] = []
    spans: list[tuple[float, float]] = []
    for chunk in ordered:
        if rows:
            y0, y1 = spans[-1]
            overlap = min(chunk.y1, y1) - max(chunk.y0, y0)
            shorter = max(1e-6, min(chunk.height, y1 - y0))
            if overlap / shorter >= ROW_OVERLAP_RATIO:
                rows[-1].append(chunk)
                spans[-1] = (min(y0, chunk.y0), max(y1, chunk.y1))
                continue
        rows.append([chunk])
        spans.append((chunk.y0, chunk.y1))
    return rows


def _estimated_columns(chunks: Sequence[_Chunk]) -> int:
    if not chunks:
        return 0
    width = max(c.x1 for c in chunks) - min(c.x0 for c in chunks)
    tolerance = max(4.0, width * 0.025)
    centers = sorted(c.center_x for c in chunks)
    columns = 1
    last = centers[0]
    for value in centers[1:]:
        if value - last > tolerance:
            columns += 1
        last = value
    return columns


def _cell_text_weight(text: str) -> int:
    """衡量单元格的正文体量：只计字母/汉字，数字与标点不计。

    紧密数字列被并成一个块（如 ``460 (31.20) 38 (2) 13,278``）时仍是
    数值单元格，不应按长句正文拒绝整条表带。
    """
    return sum(1 for char in text if char.isalpha())


def _is_section_label(text: str) -> bool:
    """表内跨列小节标题（如 General Setup），排除表题/图题与普通正文句子。"""
    stripped = text.strip()
    if not stripped or len(stripped) > MAX_CELL_CHARS * 2 or len(stripped.split()) > 8:
        return False
    if len(stripped.split()) < 2 and stripped.isascii():
        # 单个英文单词常是上一单元格的折行续词（如 generation），不是小节标题。
        return False
    if stripped.endswith((".", "。", ";", "；", ":", "：", ",", "，", "?", "？", "!")):
        return False
    return not re.match(
        r"^(?:table|figure|fig\.?|tab\.?|表|图)\s*[A-Za-z]?\d",
        stripped,
        re.IGNORECASE,
    )


def _table_row_like(row: Sequence[_Chunk]) -> bool:
    if len(row) < MIN_ROW_CHUNKS:
        return False
    lengths = [len(c.text.strip()) for c in row if c.text.strip()]
    if not lengths:
        return False
    if max(lengths) > MAX_CELL_CHARS * 2:
        return False
    if statistics.median(lengths) <= MAX_CELL_MEDIAN_CHARS:
        return True
    # 三个人名列/标签列 + 一列短数值（如 p-value）的文本表：两列人名
    # 长度都超过 16 字但不超过单格上限，不能按普通长句行拒掉；要求恰有
    # 一列 ≤8 字且含数字，避免把正文行碎片当成表格行。
    if len(lengths) == 3 and max(lengths) <= MAX_CELL_CHARS:
        short_cells = [c.text.strip() for c in row if len(c.text.strip()) <= 8]
        return any(any(ch.isdigit() for ch in text) for text in short_cells)
    return False


def _sectioned_label_value_row(row: Sequence[_Chunk]) -> bool:
    """带跨列小节标题的两列 label/value 表中较长的一行。"""
    if len(row) != 2:
        return False
    lengths = [len(c.text.strip()) for c in row if c.text.strip()]
    if len(lengths) != 2 or max(lengths) > MAX_CELL_CHARS * 2:
        return False
    row_texts = [c.text.strip() for c in row if c.text.strip()]
    if any(
        text.endswith((".", "。", ";", "；", ":", "：", "?", "？", "!", "！"))
        or "。" in text
        for text in row_texts
    ):
        return False
    ordered = sorted(lengths)
    long_text = max(row_texts, key=len)
    value_shaped = any(
        not any(char.isspace() for char in text)
        or any(char.isdigit() or (not char.isalnum() and not char.isspace()) for char in text)
        for text in row_texts
    )
    return (
        ordered[0] <= MAX_CELL_MEDIAN_CHARS
        and value_shaped
        and (
            ordered[1] <= MAX_CELL_CHARS
            or (
                ordered[1] <= MAX_CELL_CHARS * 2
                and not any(char.isspace() for char in long_text)
            )
        )
    )


def _numeric_continuation_row(row: Sequence[_Chunk]) -> bool:
    """表带内被紧密数字列合并拉长、但字母/汉字量仍为数值行的续行。"""
    if len(row) < MIN_ROW_CHUNKS:
        return False
    weights = [_cell_text_weight(c.text.strip()) for c in row if c.text.strip()]
    if not weights:
        return False
    return statistics.median(weights) <= MAX_CELL_MEDIAN_CHARS and statistics.median(weights) == 0


def _is_formula_cell(text: str) -> bool:
    """判断单元格文本是否属于公式排版碎片（而非数值/标签）。

    常见表格符号 ±、×、÷ 及普通加减号不算公式；只有搭配希腊字母
    （``α + β``、``θ − φ``、``αk > 0``）才视为公式片段，避免误伤
    数值误差列、加速比表等正常表格。
    """
    stripped = text.strip()
    if not stripped:
        return False
    if ":=" in stripped or "≔" in stripped:
        return True
    if any(char in _FORMULA_LAYOUT_CHARS for char in stripped):
        return True
    if any(char in _FORMULA_STRONG_CHARS for char in stripped):
        return True
    has_greek = any("\u0370" <= char <= "\u03ff" for char in stripped)
    if not has_greek:
        return False
    return any(
        char in _FORMULA_SIGN_CHARS or char.isdigit() or char in "()[]{}" for char in stripped
    )


def _is_formula_heavy(texts: Sequence[str]) -> bool:
    if not texts:
        return False
    formula_cells = sum(1 for text in texts if _is_formula_cell(text))
    threshold = max(FORMULA_CELL_MIN, round(len(texts) * FORMULA_CELL_FRACTION))
    if formula_cells >= threshold:
        return True
    layout_cells = sum(1 for text in texts if any(char in _FORMULA_LAYOUT_CHARS for char in text))
    return layout_cells >= 1 and formula_cells >= 2


def is_formula_like_table(table: Table) -> bool:
    """整张表主要由公式碎片组成时返回 True（供 layer 端回退为公式段落）。"""
    return _is_formula_heavy([cell.text for cell in table.cells if cell.text.strip()])


PROSE_CELL_MIN_CHARS = 12
PROSE_CELL_MIN_CELLS = 4
PROSE_CELL_MIN_COLUMNS = 3
PROSE_CELL_MIN_TABLE_COLS = 5
PROSE_CELL_MIN_FRACTION = 0.5


def is_prose_like_table(table: Table) -> bool:
    """检测多栏正文/报纸段落被错当成宽表的情况（而非表内少量长描述列）。"""
    if table.cols < PROSE_CELL_MIN_TABLE_COLS or table.rows < 3:
        return False
    cells = [cell for cell in table.cells if cell.text.strip()]
    if not cells:
        return False
    prose_cells = [
        cell
        for cell in cells
        if len(cell.text.strip()) >= PROSE_CELL_MIN_CHARS
        and any(mark in cell.text for mark in "。；")
    ]
    if len(prose_cells) < PROSE_CELL_MIN_CELLS:
        return False
    if len(prose_cells) / len(cells) < PROSE_CELL_MIN_FRACTION:
        return False
    return len({cell.col for cell in prose_cells}) >= PROSE_CELL_MIN_COLUMNS


SPARSE_TABLE_MIN_COLS = 12
SPARSE_TABLE_MAX_CELLS = 8
SPARSE_TABLE_MAX_FILL = 0.1


def is_diagram_like_table(table: Table) -> bool:
    """流程图/协议图标签被压成表格时的识别。

    图中多个虚线框标签会被几何投影成多行列伪表，同时把一串标签拼进
    单个超长格；其余多数短标签文本都作为子串出现在这个超长格里。
    真实表格的描述列不会恰好重复收纳其余短标签。
    """
    cells = [cell.text.strip() for cell in table.cells if cell.text.strip()]
    if len(cells) < 8 or table.rows < 4 or table.cols < 3:
        return False
    longest = max(cells, key=len)
    if len(longest) < 60:
        return False
    if any(mark in longest for mark in "。！？；.!?"):
        return False
    compact_long = "".join(ch for ch in longest if not ch.isspace())
    if not compact_long:
        return False
    contained = 0
    for text in cells:
        if text is longest or len(text) > 16:
            continue
        compact = "".join(ch for ch in text if not ch.isspace())
        if compact and compact in compact_long:
            contained += 1
    return contained >= 4


def is_sparse_layout_table(table: Table) -> bool:
    """检测被几何投影撑成几十列、实际仅少量标签格的残片假表。"""
    if table.cols < SPARSE_TABLE_MIN_COLS or table.rows < 2:
        return False
    nonempty = [cell for cell in table.cells if cell.text.strip()]
    if not nonempty or len(nonempty) > SPARSE_TABLE_MAX_CELLS:
        return False
    total = table.rows * table.cols
    return total > 0 and len(nonempty) / total <= SPARSE_TABLE_MAX_FILL


TICK_LABEL_MIN_ASPECT = 6.0
TICK_LABEL_MAX_ROWS = 5
TICK_LABEL_MIN_CELLS = 4
TICK_LABEL_MAX_CELLS = 24
TICK_LABEL_MIN_NUMERIC_FRACTION = 0.55
TICK_LABEL_MAX_TEXT_LEN = 20
TICK_LABEL_MIN_DIAGONAL_SEGMENTS = 40
_TICK_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\s+[+-]?\d+)*\s*%?$")


def _chart_diagonal_segments_near(page_obj: Any, box: Box) -> int:
    try:
        drawings = page_obj.get_drawings()
    except Exception:
        return 0
    count = 0
    for drawing in drawings or ():
        rect = drawing.get("rect")
        if rect is None:
            continue
        if (
            rect.x1 < box.x0 - 20.0
            or rect.x0 > box.x1 + 20.0
            or rect.y1 < box.y0 - 160.0
            or rect.y0 > box.y1 + 20.0
        ):
            continue
        for item in drawing.get("items", ()):
            if item[0] == "c":
                count += 1
            elif item[0] == "l":
                p1, p2 = item[1], item[2]
                if abs(p2.x - p1.x) > 0.5 and abs(p2.y - p1.y) > 0.5:
                    count += 1
    return count


def is_tick_label_band(page_obj: Any, box: Box, texts: Sequence[str], *, row_count: int) -> bool:
    """检测图表坐标轴刻度/轴标签被误当成横向条带表格的情况。"""
    if row_count > TICK_LABEL_MAX_ROWS or box.height <= 0:
        return False
    if box.width / box.height < TICK_LABEL_MIN_ASPECT:
        return False
    values = [text.strip() for text in texts if text.strip()]
    if not TICK_LABEL_MIN_CELLS <= len(values) <= TICK_LABEL_MAX_CELLS:
        return False
    if any(len(value) > TICK_LABEL_MAX_TEXT_LEN for value in values):
        return False
    numeric = sum(1 for value in values if _TICK_NUMBER_RE.match(value))
    if numeric / len(values) < TICK_LABEL_MIN_NUMERIC_FRACTION:
        return False
    return _chart_diagonal_segments_near(page_obj, box) >= TICK_LABEL_MIN_DIAGONAL_SEGMENTS


def _is_textual_numeric_band(band: Sequence[Sequence[_Chunk]]) -> bool:
    """人名/标签 + 短数值列的小型文本表（每个数据行均有 ≤8 字数字格）。"""
    if len(band) < 3:
        return False
    texts = [c.text.strip() for row in band for c in row if c.text.strip()]
    if not texts or max(len(text) for text in texts) > 22:
        return False
    numeric_rows = sum(
        1
        for row in band
        if len(row) >= 2
        and any(
            len(c.text.strip()) <= 8 and any(ch.isdigit() for ch in c.text)
            for c in row
            if c.text.strip()
        )
    )
    three_column_rows = sum(1 for row in band if len(row) == 3)
    return numeric_rows * 2 >= len(band) and three_column_rows * 2 >= len(band)


def _looks_like_bibliography_tokens(texts: Sequence[str]) -> bool:
    """参考文献被拆成逐词块时形似短表：大量“姓,”“X.,”以及 URL。"""
    initials = sum(
        1 for text in texts if re.fullmatch(r"[A-Za-z]\.,?", text.strip())
    )
    commas = sum(1 for text in texts if text.strip().endswith(","))
    urls = sum(
        1
        for text in texts
        if "http://" in text or "https://" in text
    )
    return (initials >= 3 and commas >= 4) or (initials >= 2 and commas >= 3 and urls >= 1)


def _band_is_table(band: Sequence[Sequence[_Chunk]]) -> bool:
    if len(band) < MIN_BAND_ROWS:
        return False
    chunks = [chunk for row in band for chunk in row]
    if len(chunks) < MIN_BAND_CELLS:
        return False
    texts = [c.text.strip() for c in chunks if c.text.strip()]
    if _looks_like_bibliography_tokens(texts):
        return False
    lengths = [_cell_text_weight(text) for text in texts]
    if not lengths or max(lengths) > MAX_CELL_WEIGHT:
        return False
    columns = _estimated_columns(chunks)
    max_row_chunks = max((len(row) for row in band if row), default=0)
    has_section_header = any(
        len(row) == 1 and _is_section_label(row[0].text) for row in band if row
    )
    two_column_sectioned = max_row_chunks == 2 and has_section_header
    if two_column_sectioned:
        # 右对齐标签列的中心位置逐行移动，按中心聚类会高估两列 label/value
        # 表的列数并压低填充率；仅对带跨列小节标题的两列表兜底，普通两列表、
        # 参考条目和病历表单行保持原有中心列聚类，避免放宽成伪表。
        columns = min(columns, max_row_chunks)
    if columns < 2:
        return False
    fill_ratio = len(chunks) / max(len(band) * columns, 1)
    if fill_ratio < MIN_BAND_FILL_RATIO:
        return False
    long_fraction = sum(1 for value in lengths if value > LONG_CELL_CHARS) / len(lengths)
    textual_numeric_table = _is_textual_numeric_band(band)
    # 只有确实存在整列长标签（单格超 32 或长格至少占 1/4）的大表才放宽；
    # 仅在 20% 边界轻微越线的表保持原判，避免改变既有边界样本。
    long_label_column = (
        max(lengths) > MAX_CELL_CHARS or long_fraction >= LARGE_BAND_MIN_LONG_FRACTION
    )
    relax = (
        len(band) >= LARGE_BAND_MIN_ROWS
        and columns >= LARGE_BAND_MIN_COLUMNS
        and fill_ratio >= LARGE_BAND_MIN_FILL
        and long_label_column
    )
    # 数字块可以因紧密列距超过长度上限；含字母长串仍拦截，但放宽到
    # 1.5 倍以容纳较长表内行标签（如 "Time, other national roads"）。
    # 大表表头紧排时多个列名可能被整页阈值并成一块（如 #ro_06 的 51 字表头），
    # 仅在放宽档允许到 2×MAX_CELL_CHARS（64 字），仍以字母/汉字权重 ≤48 兜底。
    raw_length_limit = MAX_CELL_CHARS * (2 if relax else 1.5)
    if any(
        len(text) > raw_length_limit and weight > 0
        for text, weight in zip(texts, lengths, strict=True)
    ):
        return False
    # 公式阵列（等号/不等号/求和/梯度/赋值箭头等）不是表格；±、×、÷
    # 是数值表常见数据符号，不计入公式密度。
    math_symbols = sum(1 for text in texts for char in text if char in "=≤≥∑∫∇⟨⟩→←≈^′|")
    if math_symbols >= 0.25 * len(texts):
        return False
    weight_limit = MAX_CELL_WEIGHT if relax else MAX_CELL_CHARS
    if max(lengths) > weight_limit:
        return False
    two_column_label_value = two_column_sectioned and columns == 2
    if long_fraction > (LARGE_BAND_MAX_LONG_FRACTION if relax else MAX_LONG_CELL_FRACTION):
        if not textual_numeric_table and not two_column_label_value:
            return False
    if columns < 3 and statistics.median(lengths) > TWO_COLUMN_MEDIAN_CHARS:
        return False
    if _is_formula_heavy(texts):
        return False
    return True


def _is_prose_column(chunks: Sequence[_Chunk]) -> bool:
    """判断一个水平分区是否只是正文栏（长句占比过半）。"""
    texts = [c.text.strip() for c in chunks if c.text.strip()]
    lengths = [len(text) for text in texts]
    if len(lengths) < 3:
        return False
    if len(lengths) == 3:
        if all(value > LONG_CELL_CHARS for value in lengths):
            return True
        # 左栏正文被表格行切成“两条句子 + 一个短尾词/段落标题”时，短块会
        # 拉低整列长句占比；仅当确有句子特征且长块足够长时仍判正文栏，
        # 避免把 “Model + 两行长模型名” 这类真实标签列当正文删掉。
        long_count = sum(1 for value in lengths if value > LONG_CELL_CHARS)
        sentence_like = any(
            text[:1].islower() or text.endswith((".", "!", "?", "。", "；", ";"))
            for text in texts
        )
        return (
            long_count >= 2
            and max(lengths) > LONG_CELL_CHARS * 1.5
            and sentence_like
        )
    return sum(1 for value in lengths if value > LONG_CELL_CHARS) / len(lengths) > 0.5


def _row_outside_horizontal_span(row: Sequence[_Chunk], other: Sequence[_Chunk]) -> bool:
    """该行文本块与另一行在水平方向完全不相交（双栏侧栏/并排独立栏）。"""
    if not row or not other:
        return False
    return max(c.x1 for c in row) < min(c.x0 for c in other) or min(c.x0 for c in row) > max(
        c.x1 for c in other
    )


def _strip_prose_columns(band: list[list[_Chunk]]) -> list[list[_Chunk]]:
    """去掉与右侧表格处于同一水平行的双栏正文碎片。

    双栏论文里表格常只占右栏，左栏正文的长句和表格行同高，会被行聚类混进
    同一表带；按表带内的纵向空白把它们分侧，若某侧是长句正文栏就整侧剔除。
    """
    chunks = [chunk for row in band for chunk in row]
    if not chunks:
        return band
    if _is_textual_numeric_band(band):
        return band
    intervals = sorted((chunk.x0, chunk.x1) for chunk in chunks)
    merged: list[list[float]] = [[intervals[0][0], intervals[0][1]]]
    for start, end in intervals[1:]:
        if start <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    band_width = max(c.x1 for c in chunks) - min(c.x0 for c in chunks)
    if band_width <= 0:
        return band
    # 默认按双栏带宽 3% 找栏缝，避免把普通表格内较宽的列缝误拆成两栏。
    min_gap = max(8.0, band_width * 0.03)
    edges = [
        (left, right)
        for left, right in zip(merged, merged[1:], strict=False)
        if right[0] - left[1] >= min_gap
    ]
    if not edges:
        # 紧排双栏论文的栏缝可窄至约 10–12pt，低于 3% 阈值。仅当兜底栏缝
        # 切出一侧是 2–3 条长句的正文栏、另一侧是至少 6 个块的表格时才
        # 剔除正文；普通紧密表格列缝不会仅因放宽阈值被拆走。
        relaxed_gap = max(6.0, band_width * 0.02)
        relaxed_edges = [
            (left, right)
            for left, right in zip(merged, merged[1:], strict=False)
            if right[0] - left[1] >= relaxed_gap
        ]
        if not relaxed_edges:
            return band
        left_edge, right_edge = max(
            relaxed_edges, key=lambda pair: pair[1][0] - pair[0][1]
        )
        gap_start, gap_end = left_edge[1], right_edge[0]
        left = [c for c in chunks if c.x1 <= gap_start + 1e-6]
        right = [c for c in chunks if c.x0 >= gap_end - 1e-6]
        small, large = (left, right) if len(left) <= len(right) else (right, left)
        if not small or len(small) > 3 or len(large) < 6 or not _is_prose_column(small):
            return band
        if _estimated_columns(large) < 2:
            return band
        rebuilt = _cluster_rows(large)
        return [row for row in rebuilt if _table_row_like(row)]
    left_edge, right_edge = max(edges, key=lambda pair: pair[1][0] - pair[0][1])
    gap_start, gap_end = left_edge[1], right_edge[0]
    left = [c for c in chunks if c.x1 <= gap_start + 1e-6]
    right = [c for c in chunks if c.x0 >= gap_end - 1e-6]
    if not left or not right:
        return band
    kept: list[_Chunk] = []
    dropped: list[_Chunk] = []
    for side in (left, right):
        if _is_prose_column(side):
            dropped.extend(side)
        else:
            kept.extend(side)
    if not dropped or not kept:
        return band
    # 文本型表格的姓名/标签列也会由多个 >14 字短词组成；若另一侧不足
    # 三列（如仅剩姓名 + p-value 两列），只有被删侧确有句末标点或小写
    # 句首时才确认是正文栏，避免把多列文本表拆残。
    if _estimated_columns(kept) < 3:
        sentence_like = any(
            c.text.strip()[:1].islower()
            or c.text.strip().endswith((".", "!", "?", "。", "；", ";"))
            for c in dropped
            if c.text.strip()
        )
        if not sentence_like:
            return band
    rebuilt = _cluster_rows(kept)
    return [row for row in rebuilt if _table_row_like(row)]


def _candidate_bands(rows: Sequence[Sequence[_Chunk]]) -> list[list[list[_Chunk]]]:
    bands: list[list[list[_Chunk]]] = []
    current: list[list[_Chunk]] = []
    centers: list[float] = []
    row_list = list(rows)

    def contextual_row_like(candidate: Sequence[_Chunk], band: Sequence[Sequence[_Chunk]]) -> bool:
        if _table_row_like(candidate):
            return True
        has_section = any(
            len(existing) == 1 and _is_section_label(existing[0].text) for existing in band
        )
        return has_section and _sectioned_label_value_row(candidate)

    for row_index, row in enumerate(row_list):
        table_like = contextual_row_like(row, current)
        if not table_like and current and _numeric_continuation_row(row):
            table_like = True
        if (
            not table_like
            and current
            and len(row) == 1
            and len(row[0].text.strip()) >= 20
            and row_index + 1 < len(row_list)
            and (
                _table_row_like(row_list[row_index + 1])
                or _numeric_continuation_row(row_list[row_index + 1])
            )
            and _row_outside_horizontal_span(row, row_list[row_index + 1])
            and min(c.x0 for c in row_list[row_index + 1]) - row[0].x1 >= 12.0
        ):
            # 双栏页中本栏表带跨过另一栏的整行正文：该正文行水平方向与
            # 下一行表格完全不相交，跳过它但不打断当前表带。
            next_center = statistics.median(c.center_y for c in row_list[row_index + 1])
            height = max(statistics.median(c.height for c in row_list[row_index + 1]), 6.0)
            if next_center - centers[-1] <= BAND_GAP_RATIO * height:
                continue
        if (
            not table_like
            and not current
            and len(row) == 1
            and len(row[0].text.strip()) <= MAX_CELL_CHARS * 2
            and _is_section_label(row[0].text)
            and row_index + 1 < len(row_list)
            and len(row_list[row_index + 1]) == 2
            and not any(
                c.text.strip().endswith(("。", "；", "：", ":", ";", "？", "！"))
                for c in row_list[row_index + 1]
            )
            and (_table_row_like(row_list[row_index + 1]) or _sectioned_label_value_row(row_list[row_index + 1]))
        ):
            # 两列分节参数表以跨列小节标题开头（如 General Setup）；仅当
            # 标题是短标签、下一行恰为两列 label/value 行且后续仍有表格行时
            # 纳入，避免把表题/图题吸进表带导致整表被题注排除框丢弃。
            next_row = row_list[row_index + 1]
            header = row[0]
            next_x0 = min(c.x0 for c in next_row)
            next_x1 = max(c.x1 for c in next_row)
            next_center = statistics.median(c.center_y for c in next_row)
            height = max(statistics.median(c.height for c in next_row), 6.0)
            following = row_list[row_index + 2 : row_index + 4]
            if (
                next_x0 - 4.0 <= header.x0
                and header.x1 <= next_x1 + 4.0
                and next_center - statistics.median(c.center_y for c in row) <= BAND_GAP_RATIO * height
                and sum(
                    1
                    for probe in following
                    if _table_row_like(probe) or _sectioned_label_value_row(probe)
                )
                >= 1
            ):
                table_like = True
        if (
            not table_like
            and current
            and len(row) == 1
            and len(row[0].text.strip()) <= MAX_CELL_CHARS * 2
            and row_index + 1 < len(row_list)
            and (
                _table_row_like(row_list[row_index + 1])
                or _numeric_continuation_row(row_list[row_index + 1])
                or (
                    max(len(existing) for existing in current) <= 2
                    and _sectioned_label_value_row(row_list[row_index + 1])
                )
            )
        ):
            # 同一张表内部的行分组标签（如 Same position / Different
            # positions）是单块短文本，夹在表头和数据行之间不应把表拆成
            # 两段；下一行仍是合法表格行时才吸收。
            next_center = statistics.median(c.center_y for c in row_list[row_index + 1])
            row_center = statistics.median(c.center_y for c in row)
            height = max(statistics.median(c.height for c in row_list[row_index + 1]), 6.0)
            probe_rows = (
                list(current) + [list(row)] + [list(r) for r in row_list[row_index + 1 : row_index + 4]]
            )
            header_text = row[0].text.strip()
            narrow_band = (
                max(len(existing) for existing in current) <= 2
                and max(len(probe) for probe in probe_rows) <= 2
            )
            section_label = narrow_band and _is_section_label(header_text)
            if section_label:
                gap_ok = (
                    row_center - centers[-1] <= BAND_GAP_RATIO * height
                    and next_center - row_center <= BAND_GAP_RATIO * height
                )
            else:
                gap_ok = (
                    next_center - centers[-1] <= BAND_GAP_RATIO * height
                    and len(header_text) <= MAX_CELL_CHARS
                    and _is_textual_numeric_band(probe_rows)
                )
            if gap_ok:
                table_like = True
        if (
            not table_like
            and current
            and len(row) >= MIN_ROW_CHUNKS
            and row_index + 1 < len(row_list)
            and max((len(c.text.strip()) for c in row if c.text.strip()), default=0)
            <= MAX_CELL_CHARS
            and (
                _table_row_like(row_list[row_index + 1])
                or _numeric_continuation_row(row_list[row_index + 1])
            )
        ):
            # 多级表头（例如 α=1/α=1.5 下的 Full/Fold mean/Fold sd）可位于
            # 已开始的表带内，且下一行仍是合法表格行；仅吸收这一行。
            table_like = True
        if table_like:
            center = statistics.median(c.center_y for c in row)
            if current and center - centers[-1] > BAND_GAP_RATIO * max(
                statistics.median(c.height for c in row), 6.0
            ):
                bands.append(current)
                current, centers = [], []
            current.append(list(row))
            centers.append(center)
        else:
            if current:
                bands.append(current)
                current, centers = [], []
    if current:
        bands.append(current)
    accepted: list[list[list[_Chunk]]] = []
    for band in bands:
        stripped = _strip_prose_columns(band)
        if stripped is not band and stripped and _band_is_table(stripped):
            accepted.append(stripped)
        elif _band_is_table(band):
            accepted.append(band)
    return accepted


def _table_from_structure(structure: Any, box: Box, page_index: int) -> Table | None:
    values = structure.values
    if not values:
        return None
    n_rows = len(values)
    n_cols = max((len(row) for row in values), default=0)
    if n_rows < 2 or n_cols < 2:
        return None
    spans: dict[tuple[int, int], tuple[int, int, int, int]] = {}
    for r0, c0, r1, c1 in structure.merges:
        if 0 <= r0 <= r1 < n_rows and 0 <= c0 <= c1 < n_cols:
            spans[(r0, c0)] = (r0, c0, r1, c1)
    cells: list[Cell] = []
    for r, row in enumerate(values):
        for c in range(min(len(row), n_cols)):
            text = str(row[c] or "").strip()
            if not text:
                continue
            _r0, _c0, r1, c1 = spans.get((r, c), (r, c, r, c))
            cells.append(
                Cell(
                    text=text,
                    row=r,
                    col=c,
                    row_span=r1 - r + 1,
                    col_span=c1 - c + 1,
                    is_header=r == 0,
                )
            )
    if not cells:
        return None
    return Table(
        rows=n_rows,
        cols=n_cols,
        cells=tuple(cells),
        provenance=Provenance(
            page=page_index,
            box=box,
            source=Source.TEXT_LAYER,
            evidence=Evidence.MODEL,
            confidence=float(getattr(structure, "score", 0.0)),
        ),
        header_rows=1,
        column_widths=tuple(max(box.width, 1.0) / n_cols for _ in range(n_cols)),
        row_heights=tuple(max(box.height, 1.0) / n_rows for _ in range(n_rows)),
    )


def _geometry_matrix(chunks: Sequence[_Chunk]) -> list[list[str]]:
    """按文本块投影聚类重建矩阵（无框线表格的几何候选）。

    结构模型在紧密多列数值表上偶尔只切出左半边列数，把右侧多个数值列压进
    一个大格；几何投影用全部文本块的 x 区间找列边界，能给出更细的列划分。
    去掉表带尾部的章节标题/后续正文行（块数少且含跨多列长块），避免标题把
    多个列边界缝在一起。
    """
    rows = _cluster_rows(chunks)
    if not rows:
        return []
    span = max(c.x1 for row in rows for c in row) - min(c.x0 for row in rows for c in row)
    while len(rows) > 2:
        tail = rows[-1]
        if len(tail) <= 2 and any(
            (c.x1 - c.x0) >= span * 0.3 and len(c.text.strip()) >= 12 for c in tail
        ):
            rows.pop()
            continue
        break
    cells = [
        CellText(
            chunk.text,
            (
                chunk.x0 * PAGE_RENDER_ZOOM,
                chunk.y0 * PAGE_RENDER_ZOOM,
                chunk.x1 * PAGE_RENDER_ZOOM,
                chunk.y1 * PAGE_RENDER_ZOOM,
            ),
        )
        for row in rows
        for chunk in row
    ]
    matrix = build_matrix(cells)
    median_chunks = statistics.median(len(row) for row in rows)
    default_cols = max((len(row) for row in matrix), default=0)
    if default_cols >= median_chunks:
        return matrix
    tighter = build_matrix(cells, column_gap_factor=GEOMETRY_TIGHT_COLUMN_GAP_FACTOR)
    if not tighter:
        return matrix
    tight_cols = max(len(row) for row in tighter)
    if tight_cols <= default_cols:
        return matrix
    filled = sum(1 for row in tighter for value in row if value.strip())
    if filled / max(len(tighter) * tight_cols, 1) < 0.75:
        return matrix
    return tighter


def refine_with_geometry(page_obj: Any, table: Table, box: Box) -> Table:
    """结构模型/线框表列数明显偏少时，改用几何列投影矩阵。

    典型场景是紧密多列数值表：``find_tables`` 把整行压成 2 行 5 列，或
    SLANet+ 只切出左半边 5 列，右侧多列数值被合并进大格；几何投影按全部文本块
    的 x 区间切列，能恢复 9 列等正确列数。仅当几何矩阵列数至少多 2（或原表
    ≥4 列且多 1 列）、行数与原表行数完全一致且填充率 ≥75% 时才替换，避免
    行数变化被拆列。
    """
    chunks = _page_chunks(
        page_obj,
        gap_ratio=TABLE_CELL_GAP_RATIO,
        min_gap=MIN_TABLE_CELL_GAP,
        box=box,
    )
    matrix = _geometry_matrix(chunks)
    if len(matrix) < 2:
        return table
    geo_rows = len(matrix)
    geo_cols = max((len(row) for row in matrix), default=0)
    if geo_cols < 2:
        return table
    filled = sum(1 for row in matrix for value in row if value.strip())
    density = filled / max(geo_rows * geo_cols, 1)
    full_width_cells = sum(
        1 for cell in table.cells if cell.text.strip() and cell.col_span >= table.cols
    )
    row_inflated = (
        geo_rows < table.rows
        and table.rows * 2 >= geo_rows * 3
        and table.cols >= 3
        and geo_cols >= table.cols - 1
        and full_width_cells >= 3
    )
    # 结构模型偶发漏掉表尾一行（比几何矩阵少 1 行），且相邻方法列/数值列被并成
    # 6 列；宽表列数仅多 1 时允许在几何矩阵恰多 1 行的情况下采用完整网格。
    row_extended = geo_rows == table.rows + 1 and table.cols >= 4 and geo_cols == table.cols + 1
    if not (
        density >= 0.75
        and (
            (geo_cols >= table.cols + 2 or (table.cols >= 4 and geo_cols == table.cols + 1))
            and (geo_rows == table.rows or row_extended)
            or row_inflated
        )
    ):
        return table
    cells: list[Cell] = []
    for row_index, row in enumerate(matrix):
        for col_index, value in enumerate(row):
            text = value.strip()
            if text:
                cells.append(
                    Cell(
                        text=text,
                        row=row_index,
                        col=col_index,
                        row_span=1,
                        col_span=1,
                        is_header=row_index < table.header_rows,
                    )
                )
    if not cells:
        return table
    return replace(
        table,
        rows=geo_rows,
        cols=geo_cols,
        cells=tuple(cells),
        column_widths=tuple(max(box.width, 1.0) / geo_cols for _ in range(geo_cols)),
        row_heights=tuple(max(box.height, 1.0) / geo_rows for _ in range(geo_rows)),
    )


def _column_bands(
    chunks: Sequence[_Chunk], page_width: float, page_height: float
) -> list[list[list[_Chunk]]]:
    """整页表带检测为空时，按双栏竖直空白分栏重试（左右并排独立表）。"""
    body = [c for c in chunks if page_height * 0.08 <= c.center_y <= page_height * 0.92]
    if len(body) < MIN_BAND_CELLS * 2:
        return []
    intervals = sorted((c.x0, c.x1) for c in body)
    merged: list[list[float]] = [[intervals[0][0], intervals[0][1]]]
    for start, end in intervals[1:]:
        if start <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    min_gap = max(12.0, page_width * 0.03)
    gaps = [
        (right[0] - left[1], left[1], right[0])
        for left, right in zip(merged, merged[1:], strict=False)
        if right[0] - left[1] >= min_gap
    ]
    if not gaps:
        return []
    _, gap_start, gap_end = max(gaps, key=lambda item: item[0])
    left = [c for c in chunks if c.x1 <= gap_start + 1e-6]
    right = [c for c in chunks if c.x0 >= gap_end - 1e-6]
    if (
        len(left) < MIN_BAND_CELLS
        or len(right) < MIN_BAND_CELLS
        or max(c.x1 for c in left) - min(c.x0 for c in left) < page_width * 0.2
        or max(c.x1 for c in right) - min(c.x0 for c in right) < page_width * 0.2
    ):
        return []
    left_bands = _candidate_bands(_cluster_rows(left))
    right_bands = _candidate_bands(_cluster_rows(right))

    def span_4rows(band: list[list[_Chunk]]) -> tuple[float, float] | None:
        if len(band) < 4:
            return None
        chunks = [c for row in band for c in row]
        return min(c.y0 for c in chunks), max(c.y1 for c in chunks)

    def overlaps(band: list[list[_Chunk]], other: list[list[_Chunk]]) -> bool:
        a, b = span_4rows(band), span_4rows(other)
        if a is None or b is None:
            return False
        return min(a[1], b[1]) - max(a[0], b[0]) > 0.0

    if not any(overlaps(lband, rband) for lband in left_bands for rband in right_bands):
        return []
    return left_bands + right_bands


def _margin_table_bands(
    chunks: Sequence[_Chunk], page_width: float, page_height: float
) -> list[list[list[_Chunk]]]:
    """正文栏旁窄边栏小表的兜底检测（如占一栏宽度的参数/配置表）。

    主文本栏与小表在竖直方向同高，整页聚行会把正文长句混进表格行；
    仅在整页/分栏检测均为空时，按页面左/右半区分别聚行找窄表带，并
    要求另一侧在相同纵向范围内存在长正文行，避免把无表正文当表。
    """
    if not chunks:
        return []
    accepted: list[list[list[_Chunk]]] = []
    for side_left in (False, True):
        if side_left:
            side = [c for c in chunks if c.text.strip() and c.center_x <= page_width * 0.45]
            opposite = [c for c in chunks if c.text.strip() and c.center_x >= page_width * 0.55]
        else:
            side = [c for c in chunks if c.text.strip() and c.center_x >= page_width * 0.55]
            opposite = [c for c in chunks if c.text.strip() and c.center_x <= page_width * 0.45]
        if len(side) < MIN_BAND_CELLS:
            continue
        bands = _candidate_bands(_cluster_rows(side))
        for band in bands:
            if len(band) < 4:
                continue
            band_chunks = [c for row in band for c in row]
            bx0 = min(c.x0 for c in band_chunks)
            bx1 = max(c.x1 for c in band_chunks)
            by0 = min(c.y0 for c in band_chunks)
            by1 = max(c.y1 for c in band_chunks)
            width = bx1 - bx0
            if width < max(40.0, page_width * 0.08) or width > page_width * 0.35:
                continue
            prose_lines = sum(
                1
                for c in opposite
                if len(c.text.strip()) >= 24
                and c.x1 - c.x0 >= page_width * 0.15
                and min(c.y1, by1) - max(c.y0, by0) > 0.0
            )
            if prose_lines >= 3:
                accepted.append(band)
    return accepted


def _strict_two_column_bands(
    chunks: Sequence[_Chunk], page_width: float, page_height: float
) -> list[list[list[_Chunk]]]:
    """通页存在明确栏缝时，左右栏各自成带，避免同高正文混进表格行。

    仅在整页正文区被一条居中竖直空白完全贯通时启用；跨栏标题、通栏图表
    会占据栏缝从而自然回退整页路径。左右栏都需有足够文本与高度覆盖。
    """
    body = [
        c
        for c in chunks
        if page_height * 0.08 <= c.center_y <= page_height * 0.92 and c.text.strip()
    ]
    if len(body) < MIN_BAND_CELLS * 2:
        return []
    intervals = sorted((c.x0, c.x1) for c in body)
    merged: list[list[float]] = [[intervals[0][0], intervals[0][1]]]
    for start, end in intervals[1:]:
        if start <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    min_gap = max(10.0, page_width * 0.015)
    gaps = [
        (right[0] - left[1], left[1], right[0])
        for left, right in zip(merged, merged[1:], strict=False)
        if right[0] - left[1] >= min_gap
        and page_width * 0.3 <= (left[1] + right[0]) / 2 <= page_width * 0.7
    ]
    if not gaps:
        return []
    _, gap_start, gap_end = max(gaps, key=lambda item: item[0])
    left = [c for c in chunks if c.text.strip() and c.x1 <= gap_start + 1e-6]
    right = [c for c in chunks if c.text.strip() and c.x0 >= gap_end - 1e-6]
    for side in (left, right):
        prose_lines = sum(
            1
            for c in side
            if len(c.text.strip()) >= 24 and c.x1 - c.x0 >= page_width * 0.2
        )
        if (
            len(side) < MIN_BAND_CELLS * 2
            or prose_lines < 5
            or max(c.x1 for c in side) - min(c.x0 for c in side) < page_width * 0.2
            or max(c.y1 for c in side) - min(c.y0 for c in side) < page_height * 0.25
        ):
            return []
    left_bands = _candidate_bands(_cluster_rows(left))
    right_bands = _candidate_bands(_cluster_rows(right))
    if not left_bands and not right_bands:
        return []
    return left_bands + right_bands


def detect_page_tables(
    page_obj: Any,
    page_width: float,
    page_height: float,
    page_index: int,
    *,
    exclude_boxes: Sequence[Box] = (),
    table_boxes: Sequence[Box] = (),
) -> list[PageTable]:
    """在文本层页面上发现版面未判为 TABLE 的无框线/三线表并重建结构。"""
    if not is_enabled() or page_obj is None:
        return []
    chunks = _page_chunks(page_obj)
    if len(chunks) < MIN_BAND_CELLS:
        return []
    rows = _cluster_rows(chunks)
    base_bands = _candidate_bands(rows)
    # 分栏重试只用于纠正整页检测已有候选但被邻栏正文污染的情况；
    # 整页完全无候选时不在分栏流里凭空产生新表，避免把双栏正文拆成假表。
    bands = _strict_two_column_bands(chunks, page_width, page_height) if base_bands else []
    if not bands:
        bands = base_bands
    if not bands:
        bands = _column_bands(chunks, page_width, page_height)
    if not bands:
        bands = _margin_table_bands(chunks, page_width, page_height)
    if not bands:
        return []
    pymupdf = load_pymupdf()
    discoveries: list[PageTable] = []
    rendered: bytes | None = None
    for band in bands:
        band_chunks = [chunk for row in band for chunk in row]
        x0 = min(c.x0 for c in band_chunks)
        y0 = min(c.y0 for c in band_chunks)
        x1 = max(c.x1 for c in band_chunks)
        y1 = max(c.y1 for c in band_chunks)
        box = Box(max(x0, 0.0), max(y0, 0.0), min(x1, page_width), min(y1, page_height))
        if box.width < max(40.0, page_width * 0.12) or box.height < 12.0:
            continue
        if any(_overlaps_existing(box, other) for other in exclude_boxes):
            continue
        if any(
            _overlaps_existing(box, other) and not _candidate_can_replace_table(box, other)
            for other in table_boxes
        ):
            continue
        if len(band) <= TICK_LABEL_MAX_ROWS and is_tick_label_band(
            page_obj, box, [chunk.text for chunk in band_chunks], row_count=len(band)
        ):
            continue
        # 跨越整页宽度的表带常把左右两栏的图+表拼在一起，整带丢弃会误伤真表。
        if box.width <= page_width * 0.75 and is_chart_like_table(
            page_obj, box, text_units=len(band_chunks)
        ):
            continue
        if rendered is None:
            try:
                pixmap = page_obj.get_pixmap(
                    matrix=pymupdf.Matrix(PAGE_RENDER_ZOOM, PAGE_RENDER_ZOOM), alpha=False
                )
                rendered = pixmap.tobytes("png")
            except Exception:
                return []
        # 表格专用紧间距切分：把整页口径合并的紧密列拆开，模型会按几何把同格碎片拼回。
        refined = _page_chunks(
            page_obj,
            gap_ratio=TABLE_CELL_GAP_RATIO,
            min_gap=MIN_TABLE_CELL_GAP,
            box=Box(x0, y0, x1, y1),
        )
        table_chunks = refined if len(refined) > len(band_chunks) else band_chunks
        cells = [
            CellText(
                chunk.text,
                (
                    chunk.x0 * PAGE_RENDER_ZOOM,
                    chunk.y0 * PAGE_RENDER_ZOOM,
                    chunk.x1 * PAGE_RENDER_ZOOM,
                    chunk.y1 * PAGE_RENDER_ZOOM,
                ),
            )
            for chunk in table_chunks
        ]
        pixel_band = (
            box.x0 * PAGE_RENDER_ZOOM,
            box.y0 * PAGE_RENDER_ZOOM,
            box.x1 * PAGE_RENDER_ZOOM,
            box.y1 * PAGE_RENDER_ZOOM,
        )
        try:
            structure = structure_from_image_bytes(rendered, cells, band_box=pixel_band)
        except Exception:
            structure = None
        if structure is None:
            continue
        table = _table_from_structure(structure, box, page_index)
        if table is not None:
            table = refine_with_geometry(page_obj, table, box)
            discoveries.append(PageTable(table=table, box=box, score=float(structure.score)))
    return discoveries


def _overlaps_existing(box: Box, other: Box) -> bool:
    intersection_w = max(0.0, min(box.x1, other.x1) - max(box.x0, other.x0))
    intersection_h = max(0.0, min(box.y1, other.y1) - max(box.y0, other.y0))
    intersection = intersection_w * intersection_h
    smaller = max(min(box.width * box.height, other.width * other.height), 1e-6)
    return intersection / smaller >= 0.3


def _box_contains(outer: Box, inner: Box, *, slack_ratio: float = 0.04, min_slack: float = 3.0) -> bool:
    slack_x = max(min_slack, outer.width * slack_ratio)
    slack_y = max(min_slack, outer.height * slack_ratio)
    return (
        inner.x0 >= outer.x0 - slack_x
        and inner.x1 <= outer.x1 + slack_x
        and inner.y0 >= outer.y0 - slack_y
        and inner.y1 <= outer.y1 + slack_y
    )


def _candidate_can_replace_table(candidate: Box, existing: Box) -> bool:
    """候选表带能否替换/拆分已有表格区域。

    - 候选完整包住更大的旧表：旧表可能是被 PyMuPDF 合并的稀疏大表，允许整体替换；
    - 旧表完整包住候选：允许返回给 replace 阶段统一判断是否多候选拆分，单候选会被丢弃。
    """
    area_candidate = max(candidate.width * candidate.height, 1.0)
    area_existing = max(existing.width * existing.height, 1.0)
    if (
        _box_contains(candidate, existing)
        and area_candidate >= 1.5 * area_existing
        and candidate.width <= 1.5 * max(existing.width, 1.0)
    ):
        return True
    # 候选只是旧表的一小块：仅当旧表显著更大（可能吞并了多张表）时才返回，
    # 交给 replace 阶段按多候选覆盖率决定是否拆分；等价/轻微重叠直接拒绝。
    return _box_contains(existing, candidate) and area_existing >= 1.25 * area_candidate


def _line_box(line: Line) -> Box | None:
    if line.box is None:
        return None
    return Box(
        min(line.box.x0, line.box.x1),
        min(line.box.y0, line.box.y1),
        max(line.box.x0, line.box.x1),
        max(line.box.y0, line.box.y1),
    )


def _inside(box: Box, outer: Box, tolerance: float = 1.5) -> bool:
    center_x = (box.x0 + box.x1) / 2
    center_y = (box.y0 + box.y1) / 2
    return (
        outer.x0 - tolerance <= center_x <= outer.x1 + tolerance
        and outer.y0 - tolerance <= center_y <= outer.y1 + tolerance
    )


def replace_with_page_tables(
    regions: Sequence[Region], discoveries: Sequence[PageTable]
) -> list[Region]:
    """把完全落在模型表带内的版面区域替换为单个 TABLE 区域。

    若旧 TABLE 区域是被 PyMuPDF 拼在一起的纵向多表，可由多个候选拆分替换；
    拆分后未落入任何新表带的原区域行（通常是被误吞进表的题注正文）会保留为
    BODY 区域，避免替换表格时丢字。
    """
    if not discoveries:
        return list(regions)
    result = list(regions)
    accepted = set(range(len(discoveries)))
    rejected: set[int] = set()
    superseded: list[tuple[int, list[int]]] = []
    for index, region in enumerate(result):
        if region.type is not RegionType.TABLE or not isinstance(region.block, Table):
            continue
        region_area = max(region.box.width * region.box.height, 1.0)
        old_total = max(region.block.rows * region.block.cols, 1)
        old_filled = sum(1 for cell in region.block.cells if cell.text.strip())
        old_cells = Counter(cell.text.strip() for cell in region.block.cells if cell.text.strip())
        inside = [
            pos
            for pos, discovery in enumerate(discoveries)
            if pos not in rejected and _box_contains(region.box, discovery.box, slack_ratio=0.06)
        ]
        raw_container = [
            pos
            for pos, discovery in enumerate(discoveries)
            if pos not in rejected
            and _box_contains(discovery.box, region.box, slack_ratio=0.05)
            and max(discovery.box.width * discovery.box.height, 1.0) >= 1.15 * region_area
        ]
        # 稀疏旧表（可能只是 PyMuPDF 切出的局部碎片）保持旧版 dominated
        # 替换路径；这里仅对密集旧表做“候选覆盖旧表”升级，且要求候选
        # 宽度不显著超过旧表、表格显著更大、旧表文本几乎全部被候选包含，
        # 避免把真实小表扩成误检大表（如把 3×7 表并进 16×7）。
        if old_filled / old_total <= 0.85:
            raw_container = []
        if raw_container:
            container = [
                pos
                for pos in raw_container
                if discoveries[pos].box.width <= region.box.width * 1.35
            ]
            if container:
                new_cells: Counter[str] = Counter()
                for pos in container:
                    new_cells.update(
                        cell.text.strip()
                        for cell in discoveries[pos].table.cells
                        if cell.text.strip()
                    )
                new_filled = sum(new_cells.values())
                coverage = sum((old_cells & new_cells).values()) / max(old_filled, 1)
                if (
                    new_filled >= old_filled * 1.5
                    and coverage >= 0.9
                    and new_filled >= old_filled * 0.95
                ):
                    superseded.append((index, container))
                    continue
            # 密集旧表未被可靠覆盖时保留旧表，丢弃重叠候选，避免新旧表并存。
            rejected.update(raw_container)
            continue
        if len(inside) >= 2:
            clipped = 0.0
            boxes = [discoveries[pos].box for pos in inside]
            for box in boxes:
                clipped += max(
                    0.0,
                    min(box.x1, region.box.x1) - max(box.x0, region.box.x0),
                ) * max(0.0, min(box.y1, region.box.y1) - max(box.y0, region.box.y0))
            y_span = max(box.y1 for box in boxes) - min(box.y0 for box in boxes)
            new_filled = sum(
                sum(1 for cell in discoveries[pos].table.cells if cell.text.strip())
                for pos in inside
            )
            old_filled = sum(1 for cell in region.block.cells if cell.text.strip())
            if (
                clipped / region_area >= 0.45
                and y_span >= region.box.height * 0.55
                and new_filled >= old_filled * 0.95
            ):
                superseded.append((index, inside))
                continue
        # 单个落入旧表内部的候选通常是重复发现；保留原表，丢弃候选。
        rejected.update(inside)
    accepted -= rejected
    # 先替换/移除被拆分或整体覆盖的旧表，未覆盖的行保留为正文。
    from .paragraphs import lines_to_paragraph

    for index, discovery_ids in sorted(superseded, reverse=True):
        region = result[index]
        boxes = [discoveries[pos].box for pos in discovery_ids]
        leftovers = []
        for line in region.lines:
            box = _line_box(line)
            if box is None or not line.text.strip():
                continue
            if not any(_inside(box, candidate, tolerance=1.0) for candidate in boxes):
                leftovers.append(line)
        replacement: list[Region] = []
        if leftovers:
            page_index = 0
            for pos in discovery_ids:
                provenance = discoveries[pos].table.provenance
                if provenance is not None:
                    page_index = provenance.page
                    break
            leftover_box = Box(
                min(line.box.x0 for line in leftovers if line.box is not None),
                min(line.box.y0 for line in leftovers if line.box is not None),
                max(line.box.x1 for line in leftovers if line.box is not None),
                max(line.box.y1 for line in leftovers if line.box is not None),
            )
            replacement.append(
                Region(
                    type=RegionType.BODY,
                    box=leftover_box,
                    evidence=region.evidence,
                    confidence=region.confidence,
                    block=lines_to_paragraph(leftovers, page=page_index),
                    reasons=("page_table_split_prose",),
                    lines=tuple(leftovers),
                )
            )
        result[index : index + 1] = replacement
    for discovery_index in sorted(accepted, key=lambda pos: discoveries[pos].box.y0, reverse=True):
        discovery = discoveries[discovery_index]
        box = discovery.box
        candidate_area = max(box.width * box.height, 1.0)
        affected: list[int] = []
        lines: list[Line] = []
        dominated: set[int] = set()
        for index, region in enumerate(result):
            if region.type is RegionType.TABLE and isinstance(region.block, Table):
                block = region.block
                total = max(block.rows * block.cols, 1)
                filled = sum(1 for cell in block.cells if cell.text.strip())
                if (
                    filled / total <= 0.85
                    and region.box.width <= 1.5 * max(box.width, 1.0)
                    and max(region.box.width * region.box.height, 1.0) <= 0.5 * candidate_area
                    and _inside(region.box, box, tolerance=2.0)
                ):
                    dominated.add(index)
                continue
            region_lines = [line for line in region.lines if line.text.strip()]
            if not region_lines:
                continue
            boxes = [entry for line in region_lines if (entry := _line_box(line)) is not None]
            if len(boxes) != len(region_lines):
                continue
            if all(_inside(entry, box) for entry in boxes):
                affected.append(index)
                lines.extend(region_lines)
        remove = affected + list(dominated)
        if remove:
            result = [region for index, region in enumerate(result) if index not in set(remove)]
        center_y = (box.y0 + box.y1) / 2
        insert_at = len(result)
        for index, region in enumerate(result):
            center = (region.box.y0 + region.box.y1) / 2
            if center > center_y:
                insert_at = index
                break
        table_region = Region(
            type=RegionType.TABLE,
            box=box,
            evidence=Evidence.MODEL,
            confidence=discovery.score,
            block=discovery.table,
            reasons=("page_table_model",),
            lines=tuple(lines),
        )
        result.insert(insert_at, table_region)
    return result
