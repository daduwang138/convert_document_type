"""从表格截图重建行列：OCR 行框 → 行聚类 + 列投影切分。

不依赖框线检测：把 OCR 得到的每个文本块当作一个"格子内容"，用纵向投影找出
列与列之间的空白带，再用横向中心把块归到对应列。规整的截图/扫描件效果好，
倾斜、跨列合并、手写表格仍会出错——所以能力标签是「尽力还原」。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median

# 同一行内文本块的纵向中心差不超过行高的这个比例，视为同一行。
ROW_TOLERANCE = 0.8
# 列间空白至少要有这么宽（按行高倍数）才切开，避免把同一格内的字拆开。
COLUMN_GAP_FACTOR = 0.55
# 行锚列里，相邻两块间距小于「行距中位数」这个比例时并成同一行（OCR 把一格切成两块的缝）。
ANCHOR_MERGE_RATIO = 0.6
MIN_ROWS = 2
MIN_COLUMNS = 2

# 中文字符之间，以及中文与数字/字母相邻处的空格都是 OCR 拆字噪音：
# 「研 发 部」→「研发部」、「100 页」→「100页」。纯英文短语的空格保留。
_CJK_GAP = re.compile(
    r"(?<=[\u4e00-\u9fff0-9A-Za-z])[ \t]+(?=[\u4e00-\u9fff])"
    r"|(?<=[\u4e00-\u9fff])[ \t]+(?=[0-9A-Za-z])"
)


@dataclass(frozen=True)
class CellText:
    text: str
    bbox: tuple[float, float, float, float]


@dataclass(frozen=True)
class TableLayout:
    """表格矩阵 + 合并区 + 源图像素几何（列宽 / 行高）。

    框线网格路径会保留真实列宽/行高，供扫描件 Word 落版保持源表比例；
    投影聚类/结构模型路径没有几何，``column_widths`` / ``row_heights`` 为空。
    """

    matrix: list[list[str]]
    merges: tuple[tuple[int, int, int, int], ...] = ()
    column_widths: tuple[float, ...] = ()
    row_heights: tuple[float, ...] = ()


def normalize_text(text: str) -> str:
    """Windows OCR 会把中文按字拆开并用空格连接，这里还原成正常文本。"""
    return _CJK_GAP.sub("", text).strip()


def _center_y(cell: CellText) -> float:
    return (cell.bbox[1] + cell.bbox[3]) / 2


def _height(cell: CellText) -> float:
    return max(cell.bbox[3] - cell.bbox[1], 1.0)


def _edit_distance(first: str, second: str) -> int:
    """两串的编辑距离（够用就好，不做位并行优化）。"""
    if first == second:
        return 0
    if not first or not second:
        return len(first) or len(second)
    previous = list(range(len(second) + 1))
    for row_index, first_char in enumerate(first, start=1):
        current = [row_index] + [0] * len(second)
        for column_index, second_char in enumerate(second, start=1):
            current[column_index] = min(
                previous[column_index] + 1,
                current[column_index - 1] + 1,
                previous[column_index - 1] + (0 if first_char == second_char else 1),
            )
        previous = current
    return previous[-1]


def _group_rows(cells: list[CellText], row_height: float) -> list[list[CellText]]:
    rows: list[list[CellText]] = []
    for cell in sorted(cells, key=_center_y):
        if rows:
            anchor = sum(_center_y(item) for item in rows[-1]) / len(rows[-1])
            if abs(_center_y(cell) - anchor) <= row_height * ROW_TOLERANCE:
                rows[-1].append(cell)
                continue
        rows.append([cell])
    for row in rows:
        row.sort(key=lambda item: item.bbox[0])
    return rows


def _column_bounds(cells: list[CellText], gap: float) -> list[tuple[float, float]]:
    """把所有文本块的 x 区间合并，被 gap 以上空白隔开的就是不同列。"""
    spans = sorted((cell.bbox[0], cell.bbox[2]) for cell in cells)
    merged: list[list[float]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1] + gap:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(item[0], item[1]) for item in merged]


def _column_index(bounds: list[tuple[float, float]], center: float) -> int:
    best = 0
    best_distance = float("inf")
    for index, (start, end) in enumerate(bounds):
        if start <= center <= end:
            return index
        distance = min(abs(center - start), abs(center - end))
        if distance < best_distance:
            best_distance = distance
            best = index
    return best


def _density(matrix: list[list[str]]) -> float:
    if not matrix:
        return 0.0
    filled = sum(1 for row in matrix for cell in row if cell)
    return filled / (len(matrix) * len(matrix[0]))


def _sparse(matrix: list[list[str]]) -> bool:
    """投影聚类出来的表是不是「格子里大半是空的」。

    报告表里的长格会被 OCR 切成三四行，投影法就当成三四个独立行：可信数据空间
    p38 的 10 行表被拆成 34 行（73 个非空格铺在 136 格里），cell CER 从 0.35%
    掉到 69%。正常表格的非空率在 0.8 以上，掉到 0.7 以下基本就是行被拆过头了，
    这时该请结构模型再给一份，两份按「覆盖率」取更像表格的那份。
    """
    return bool(matrix) and _density(matrix) < 0.7


def _grid_cells(cells: list[CellText], rows: list[list[CellText]]) -> list[CellText]:
    """参与「列边界」估计的文本块：剔掉横跨整幅的整行标题。

    列边界是拿所有块的 x 区间做并集：标题「附件2：可信数据空间试点项目典型应用
    场景描述」横跨表格的中列和右列，一并进来就把两列缝掉了——可信数据空间 p54
    的三列因此退化成两列，cell CER 0.58。所以剔掉「独占一行、宽度超过整幅 40%」
    的块再试一次列边界（只作候选，见 :func:`build_matrix` 的采用条件）。
    """
    span = max(cell.bbox[2] for cell in cells) - min(cell.bbox[0] for cell in cells)
    wide = {
        id(row[0])
        for row in rows
        if len(row) == 1 and (row[0].bbox[2] - row[0].bbox[0]) > span * 0.4
    }
    kept = [cell for cell in cells if id(cell) not in wide]
    return kept if len(kept) >= MIN_COLUMNS * MIN_ROWS else cells


def _bounds(
    usable: list[CellText], rows: list[list[CellText]], gap: float
) -> list[tuple[float, float]]:
    bounds = _column_bounds(usable, gap)
    trimmed = _column_bounds(_grid_cells(usable, rows), gap)
    if len(trimmed) > len(bounds) and len(trimmed) >= MIN_COLUMNS + 1:
        return trimmed
    return bounds


def build_matrix(
    cells: list[CellText], column_gap_factor: float = COLUMN_GAP_FACTOR
) -> list[list[str]]:
    """文本块 → 二维表格；识别不出规整行列时返回空列表。

    ``column_gap_factor`` 默认按 ``COLUMN_GAP_FACTOR``；文本层表格在紧密
    数值列间距落于阈值边界时，可由调用方用更紧系数重试列投影。
    """
    usable = [cell for cell in cells if cell.text.strip()]
    if len(usable) < 4:
        return []
    row_height = median(_height(cell) for cell in usable)
    rows = _group_rows(usable, row_height)
    bounds = _bounds(usable, rows, row_height * column_gap_factor)
    if len(rows) < MIN_ROWS or len(bounds) < MIN_COLUMNS:
        return []

    matrix: list[list[str]] = []
    for row in rows:
        line = ["" for _ in bounds]
        for cell in row:
            center = (cell.bbox[0] + cell.bbox[2]) / 2
            index = _column_index(bounds, center)
            text = normalize_text(cell.text)
            line[index] = f"{line[index]} {text}".strip() if line[index] else text
        if any(item for item in line):
            matrix.append(line)
    return matrix if len(matrix) >= MIN_ROWS else []


def build_matrix_anchored(cells: list[CellText]) -> list[list[str]]:
    """以「块数接近各列中位数」的那列为行锚重建表格。

    投影聚类的行来自 y 中心聚类，段落型长格被 OCR 切成三四块就变成三四行——可信
    数据空间 p54 的 9 行表因此被拆成 28 行。换成：挑一列块数接近各列中位数
    （真实表格里每行恰好一块，所以锚列的块数≈行数，中位数能避开被拆碎的长文本列），
    用它切行边界，其余列的块按纵向中心落到对应行。

    锚列自己也会被拆：「基于临床数据的创新药智能研 / 发」是两块，间距 52 px，而正常
    行距 132 px。所以先把间距不到**行距中位数 0.6 倍**的相邻锚块并成一行——p54 因此
    从 12 行回到真值的 9 行，cell CER 0.21 → 0.07。
    """
    usable = [cell for cell in cells if cell.text.strip()]
    if len(usable) < MIN_ROWS * MIN_COLUMNS:
        return []
    row_height = median(_height(cell) for cell in usable)
    rows = _group_rows(usable, row_height)
    bounds = _bounds(usable, rows, row_height * COLUMN_GAP_FACTOR)
    if len(bounds) < MIN_COLUMNS:
        return []

    columns: dict[int, list[CellText]] = {}
    for cell in usable:
        index = _column_index(bounds, (cell.bbox[0] + cell.bbox[2]) / 2)
        columns.setdefault(index, []).append(cell)
    counts = sorted(len(items) for items in columns.values())
    target = counts[len(counts) // 2]
    anchor = min(columns, key=lambda key: abs(len(columns[key]) - target))
    slots = sorted(columns[anchor], key=lambda cell: cell.bbox[1])
    if len(slots) < MIN_ROWS:
        return []

    gaps = [
        current.bbox[1] - previous.bbox[3]
        for previous, current in zip(slots, slots[1:], strict=False)
    ]
    pitch = median(gaps) if gaps else 0.0
    # 「同一格换行」的缝永远小于一行字高（1.5–1.8 倍行高），「真行距」在样本里
    # 是 3 倍行高以上。只按行距中位数取 0.6 会在 JPEG q50 下判错：p54 的
    # 「医药流通联合反欺诈与风险管 / 理」缝 57 px，阈值 55.2 px，差 2 px 就散成两格。
    # 取「行高 2 倍」与「行距 0.85 倍」的较小值兜底，保证永不越过真行距。
    merge_limit = pitch * ANCHOR_MERGE_RATIO
    if pitch > 0:
        merge_limit = max(merge_limit, min(row_height * 2.0, pitch * 0.85))
    groups: list[list[CellText]] = [[slots[0]]]
    for gap, current in zip(gaps, slots[1:], strict=False):
        if pitch > 0 and gap < merge_limit:
            groups[-1].append(current)
        else:
            groups.append([current])

    # 行边界：相邻两行的分界取上一行末块与下一行首块的纵向中点
    edges = [groups[0][0].bbox[1] - 1.0]
    for upper, lower in zip(groups, groups[1:], strict=False):
        edges.append((_center_y(upper[-1]) + _center_y(lower[0])) / 2)
    edges.append(groups[-1][-1].bbox[3] + 1.0)

    matrix = [["" for _ in bounds] for _ in groups]
    # 表标题（「附件2：……」）在锚列第一块之上，页码在最后一块很远的下方。原先两者都落进
    # 「找不到行就用最后一行」的兜底分支，末格被拼成「标题 + 正文 + 页码」的怪物
    # （可信数据空间 p54 一格吃掉 38 字）。标题一律丢；末行以下只在「离得够近」时并入。
    tail_limit = pitch * 1.5 if pitch > 0 else row_height * 2.0
    for index, items in columns.items():
        for cell in items:
            center = _center_y(cell)
            if center < edges[0]:
                continue
            row = -1
            for candidate in range(len(groups)):
                if edges[candidate] <= center < edges[candidate + 1]:
                    row = candidate
                    break
            if row < 0:
                if center >= edges[-1] + tail_limit:
                    continue
                row = len(groups) - 1
            text = normalize_text(cell.text)
            matrix[row][index] = (
                f"{matrix[row][index]} {text}".strip() if matrix[row][index] else text
            )
    return matrix


def build_matrix_with_image(
    image_bytes: bytes, cells: list[CellText], ocr=None, rerender=None, page_image=None
) -> list[list[str]]:
    """优先按框线重建（跨行单元格不会被拆散），无框线时依次回退结构与投影聚类。

    无框线的报告表（只有排版间距）先后试过「全宽空白带切行」与「按列聚类」的规则法，
    对可信数据空间发展报告 / 云计算白皮书一分未提（cell CER 0.6398 / 0.8395 不变），
    这类表格必须靠结构识别模型——见 :func:`build_table_with_image`。
    """
    return build_table_with_image(image_bytes, cells, ocr, rerender, page_image)[0]


_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10}


def _to_roman(number: int) -> str:
    table = (
        (10, "X"),
        (9, "IX"),
        (5, "V"),
        (4, "IV"),
        (1, "I"),
    )
    pieces: list[str] = []
    for value, symbol in table:
        while number >= value:
            pieces.append(symbol)
            number -= value
    return "".join(pieces)


def _parse_roman(text: str) -> int | None:
    """把 OCR 常见误读（I/1/l/|）归一并换算成罗马数字值。"""
    cleaned = re.sub(r"\s+", "", text).replace("1", "I").replace("l", "I").replace("|", "I")
    if not cleaned or len(cleaned) > 5 or any(char not in _ROMAN_VALUES for char in cleaned):
        return None
    total = 0
    previous = 0
    for char in reversed(cleaned):
        value = _ROMAN_VALUES[char]
        total += -value if value < previous else value
        previous = max(previous, value)
    return total if _to_roman(total) == cleaned else None


def _complete_roman_rows(
    matrix: list[list[str]],
    cells: list[CellText],
    merges: tuple[tuple[int, int, int, int], ...],
) -> tuple[list[list[str]], tuple[tuple[int, int, int, int], ...]]:
    """补回 OCR 漏掉的中间罗马数字行（如体检表肋间 II/III/IV/V 漏成 II/IV/V）。

    只在 OCR 文本块能证明两行之间确实隔了一行时插入：同列相邻罗马数字恰好跳号，
    且对应文本框的纵向间距接近正常行距的两倍；否则原样返回，避免给真实跳号表补假行。
    """
    if not matrix or len(matrix[0]) < 2:
        return matrix, merges
    columns = max(len(row) for row in matrix)
    for column in range(columns):
        entries: list[tuple[int, int]] = []
        for row_index, row in enumerate(matrix):
            if column >= len(row):
                continue
            text = row[column].strip()
            if not text:
                continue
            value = _parse_roman(text)
            if value is not None:
                entries.append((row_index, value))
        if len(entries) < 2:
            continue
        values = [value for _, value in entries]
        gaps = [
            (entries[index][0], entries[index + 1][0], values[index], values[index + 1])
            for index in range(len(entries) - 1)
        ]
        missing = [gap for gap in gaps if gap[3] == gap[2] + 2 and gap[1] == gap[0] + 1]
        if len(missing) != 1 or any(gap[3] != gap[2] + 1 for gap in gaps if gap not in missing):
            continue
        row_a, _row_b, value_a, value_b = missing[0]
        expected = {_to_roman(value) for _, value in entries}
        matched = [
            cell
            for cell in cells
            if cell.text.strip()
            and (parsed := _parse_roman(cell.text)) is not None
            and _to_roman(parsed) in expected
        ]
        if len(matched) != len(entries):
            continue
        matched.sort(key=_center_y)
        centers = [_center_y(cell) for cell in matched]
        distances = [centers[index + 1] - centers[index] for index in range(len(centers) - 1)]
        gap_index = next(index for index, item in enumerate(entries) if item[0] == row_a)
        if any(distance <= 0 for distance in distances):
            continue
        others = [distance for index, distance in enumerate(distances) if index != gap_index]
        if not others or distances[gap_index] < 1.6 * min(others):
            continue
        insert_at = row_a + 1
        width = len(matrix[row_a])
        new_row = [""] * width
        if column < width:
            new_row[column] = _to_roman(value_a + 1)
        updated = [list(row) for row in matrix]
        updated.insert(insert_at, new_row)
        shifted = tuple(
            (
                r0 + (1 if r0 >= insert_at else 0),
                c0,
                r1 + (1 if r1 >= insert_at else 0),
                c1,
            )
            for r0, c0, r1, c1 in merges
        )
        return updated, shifted
    return matrix, merges


def _complete_roman_rows_layout(layout: TableLayout, cells: list[CellText]) -> TableLayout:
    """罗马数字补行后同步版面矩阵与行高，避免行高和矩阵行错位。"""
    matrix, merges = _complete_roman_rows(layout.matrix, cells, layout.merges)
    if matrix == layout.matrix and merges == layout.merges:
        return layout
    heights = list(layout.row_heights)
    if len(matrix) == len(layout.matrix) + 1 and len(heights) == len(layout.matrix):
        insert_at = next(
            (
                index
                for index, (old, new) in enumerate(zip(layout.matrix, matrix, strict=False))
                if old != new
            ),
            len(layout.matrix),
        )
        if insert_at < len(layout.matrix):
            neighbours = [
                heights[index] for index in (insert_at - 1, insert_at) if 0 <= index < len(heights)
            ]
            heights.insert(insert_at, sum(neighbours) / len(neighbours) if neighbours else 0.0)
        else:
            heights.append(heights[-1] if heights else 0.0)
    elif len(matrix) != len(layout.matrix):
        heights = []
    return TableLayout(matrix, merges, layout.column_widths, tuple(heights))


def build_table_layout_with_image(
    image_bytes: bytes, cells: list[CellText], ocr=None, rerender=None, page_image=None
) -> TableLayout:
    """同 :func:`build_table_with_image`，额外返回框线网格检出的列宽/行高。

    规则/模型回退路径与 :func:`build_table_with_image` 完全一致，只在框线网格路径
    多带版面几何（保留被合并区吸收的交错空列与真实列宽/行高），供 Word 按源比例落版。
    """
    from .ruling_grid import table_layout_from_image_bytes

    layout = table_layout_from_image_bytes(image_bytes, cells, ocr, rerender, page_image)
    if layout.matrix:
        return _complete_roman_rows_layout(layout, cells)
    fallback_matrix, fallback_merges = _fallback_table_with_image(image_bytes, cells)
    return TableLayout(fallback_matrix, fallback_merges)


def _fallback_table_with_image(
    image_bytes: bytes, cells: list[CellText]
) -> tuple[list[list[str]], tuple[tuple[int, int, int, int], ...]]:
    """框线网格没出表时的回退：投影聚类 → 结构模型。"""
    matrix = build_matrix(cells)
    if matrix and not _sparse(matrix):
        return _complete_roman_rows(matrix, cells, ())
    if matrix:
        # 行被拆过头：先试试按「行锚列」重建行，行数降下来才有资格和结构模型对照。
        # 要求同时不比原来更空——否则行是合并了，格子却空出来一片（全国数据资源 p17
        # 的 22 行 2 列本来排得满满的，换成行锚会掉到 35%）。
        anchored = build_matrix_anchored(cells)
        if anchored and len(anchored) < len(matrix) and _density(anchored) >= _density(matrix):
            matrix = anchored

    from . import tableformer
    from .learned_table import structure_from_image_bytes

    if tableformer.available():
        structure = tableformer.structure_from_image_bytes(image_bytes, cells)
        if structure is not None:
            return _complete_roman_rows(structure.values, cells, structure.merges)
    structure = structure_from_image_bytes(image_bytes, cells)
    if structure is None:
        return _complete_roman_rows(matrix, cells, ())
    if matrix and not _prefer_structure(matrix, structure.values, len(cells)):
        return _complete_roman_rows(matrix, cells, ())
    return _complete_roman_rows(structure.values, cells, structure.merges)


def build_table_with_image(
    image_bytes: bytes, cells: list[CellText], ocr=None, rerender=None, page_image=None
) -> tuple[list[list[str]], tuple[tuple[int, int, int, int], ...]]:
    """同 :func:`build_matrix_with_image`，但同时返回合并区（供 Word/XLSX 真合并）。

    三条路径的优先级有实测依据（26 份公开样本、cell CER 加权）：

    1. 画了框线的表：``ruling_grid`` 的几何最准，跨行合并也不会拆散；
    2. 没框线但列间空白规整：投影聚类（``build_matrix``）比模型更稳，
       带表格.pdf / 申报评审信息 p5 这类样本上规则法 CER 低于模型；
    3. 以上都出不来表（真实报告里大量「只有排版间距」的表）：交给 SLANet+ 结构模型，
       可信数据空间 p38 从「0 格」变 cell CER 2.45%、全国数据资源 p18 从 0 格变 11.63%。
       TableFormer（TEDS 93.6，177 MB）默认关闭——见 :mod:`tableformer` 里的实测记录。
    """
    from .ruling_grid import matrix_and_merges_from_image_bytes

    matrix, grid_merges = matrix_and_merges_from_image_bytes(
        image_bytes, cells, ocr, rerender, page_image
    )
    if matrix:
        return _complete_roman_rows(matrix, cells, grid_merges)
    return _fallback_table_with_image(image_bytes, cells)


def _prefer_structure(projection: list[list[str]], model: list[list[str]], blocks: int) -> bool:
    """两份结果都像表时选哪一份。

    投影聚类擅长「列整齐」，但会把段落型单元格拆成多个单格行；结构模型擅长
    「行列跨度」，但在彩色底纹表上容易把整列并列、丢字。判据是**覆盖率**：
    模型填出的非空格不到文本块的四成，说明它只认出了表头和零星几格（可信数据
    空间 p54 是 7/37），这时投影聚类的 28 行 3 列反而更完整；覆盖率够（p38 是
    42/40、p56 是 19/33）才用模型的网格，因为它给出的行列才是对的。
    """
    if not model:
        return False
    filled = sum(1 for row in model for cell in row if cell)
    return filled >= blocks * 0.4


def extract_tables(pages) -> list[list[list[str]]]:
    """逐页重建表格；每页最多返回一张表。"""
    tables: list[list[list[str]]] = []
    for page in pages:
        cells = [
            CellText(text=box.text, bbox=box.bbox)
            for box in page.boxes
            if box.bbox is not None and box.text.strip()
        ]
        matrix = build_matrix(cells)
        if matrix:
            tables.append(matrix)
    return tables
