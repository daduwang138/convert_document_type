"""无框线表格结构识别（SLANet+，ONNX 本地推理，不联网）。

为什么需要它：``ruling_grid`` 靠「画出来的线」切分、``build_matrix`` 靠「列间空白」聚类，
两种规则法在**只有排版间距、没有框线的报告表**上都会退化成空表或串列（实测可信数据
空间 p38、全国数据资源 p18 直接出 0 格）。业界做法（Docling TableFormer、PaddleOCR
SLANet、ABBYY ADRT）都是让模型直接回归单元格的几何与跨度，规则法补不上。

实现取舍：

* **不依赖 rapid_table 包**：它在导入期就 ``import cv2``（打进包多 40–90 MB），这里只用一个
  7.4 MB 的 ONNX + numpy + PIL；预处理、结构解码、单元格匹配都在本模块内实现，语义与
  PaddleOCR 官方实现对齐（见 ``_preprocess`` / ``_decode`` 的注释）。
* **离线**：权重随包分发（``tables/models/slanet-plus.onnx``），运行期只读本地文件，
  零网络请求；权重缺失或加载失败时静默降级到规则法。
* **先裁表带再识别**：整页喂模型会把正文段落也算进表格，这里先用 :func:`table_band`
  找连续的「多列短文本」行带并裁图，只让模型看表格。
"""

from __future__ import annotations

import io
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import numpy as np

from convert_tool.infrastructure.resources import process_resources

logger = logging.getLogger(__name__)

# SLANet+ 的固定输入边长；模型内部是动态形状，这里按官方预处理补齐。
IMAGE_SIDE = 488
MODEL_FILENAME = "slanet-plus.onnx"
# 判成「表格行」的最小同排文本块数
MIN_ROW_CELLS = 2
MIN_CELLS = 6
# 裁表带时的留白（像素），避免把首末行的笔画切掉
CROP_PADDING = 6.0
# 行内聚类的容差（行高倍数）与行带断裂阈值（行高倍数）
ROW_TOLERANCE = 0.8
BAND_GAP = 3.0
# 单元格文本中位数长度上限：正文段落的「格子」是整行句子，表格格子通常是短语
MAX_MEDIAN_CHARS = 60
# 单页表格格数上限：真实表格极少一页超过 160 格，超过的多半是网页式多栏正文
MAX_BAND_CELLS = 160
# 表带端行「整行宽块」判据：块宽超过带宽这个比例、且至少这么多字，就按正文段落剥掉
WIDE_ROW_RATIO = 0.5
MIN_PROSE_CHARS = 12
# 表题 / 表注行：排在表带最上方的单块标题（「表 1 ...」「Table 1 ...」）。
_CAPTION_PREFIX = re.compile(
    r"^(?:表|图|Table|Figure)\s*[0-9一二三四五六七八九十]+",
    re.IGNORECASE,
)
# 结构置信度低于此值视为模型没看懂，宁可退回规则法
MIN_SCORE = 0.55
# 带内文本块被模型吸收进格子的比例下限：多栏正文页上模型只吃掉一两成文本，
# 这种「整页散文被当成一张大表」的情况必须拒掉。
MIN_COVERAGE = 0.45

_SESSION_SLOT = "tables.learned_table"


@dataclass(frozen=True)
class TableStructure:
    """模型输出的结构化表格：值矩阵 + 合并区（0 基闭区间 r0,c0,r1,c1）。"""

    values: list[list[str]]
    merges: tuple[tuple[int, int, int, int], ...] = ()
    band: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    score: float = 0.0

    def matrix(self) -> list[list[str]]:
        return [list(row) for row in self.values]


def is_enabled() -> bool:
    """``CONVERT_TABLE_MODEL=off`` 可整体关掉模型路径（用于复现旧基线）。"""
    return os.environ.get("CONVERT_TABLE_MODEL", "auto").strip().lower() not in {
        "0",
        "off",
        "false",
        "no",
    }


def model_path() -> Path | None:
    """权重位置：环境变量 → 包内 models 目录。"""
    override = os.environ.get("CONVERT_TABLE_MODEL_PATH", "").strip()
    if override:
        candidate = Path(override)
        return candidate if candidate.is_file() else None
    candidate = Path(__file__).resolve().parent / "models" / MODEL_FILENAME
    return candidate if candidate.is_file() else None


def _load_session() -> object | None:
    """加载表格结构 ONNX 会话；返回 None 表示不可用（资源槽会记住，不再重复尝试）。"""
    path = model_path()
    if path is None:
        logger.info("未找到表格结构模型 %s，无框线表格继续走规则法", MODEL_FILENAME)
        return None
    try:
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.log_severity_level = 4
        options.graph_optimization_level = onnxruntime.GraphOptimizationLevel.ORT_ENABLE_ALL
        return onnxruntime.InferenceSession(
            str(path), sess_options=options, providers=["CPUExecutionProvider"]
        )
    except Exception:  # 任何加载失败都应降级，而不是打断整次转换
        logger.warning("表格结构模型加载失败，回退规则法", exc_info=True)
        return None


def _session() -> object | None:
    return process_resources().lazy(_SESSION_SLOT, _load_session).get()


def reset_model() -> None:
    """丢弃已加载的会话，下次调用重新加载（测试或切换模型路径用）。"""
    process_resources().lazy(_SESSION_SLOT, _load_session).reset()


def _center_y(cell) -> float:
    return (cell.bbox[1] + cell.bbox[3]) / 2


def _height(cell) -> float:
    return max(cell.bbox[3] - cell.bbox[1], 1.0)


def _row_groups(cells: list) -> list[list]:
    """按纵向中心聚类成行（与 ``image_table._group_rows`` 同口径）。"""
    row_height = median(_height(cell) for cell in cells)
    rows: list[list] = []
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


def _trim_band(band: list[list]) -> list[list]:
    """剥掉表带顶部混进来的正文段落、短句尾和表题。

    裁图边界仍以 :func:`_trim_prose_rows` 的旧口径为准：如果连表题/短句尾一起
    从裁图框里删掉，模型输入尺度会变，多行格的框可能错位到下一行。这里只把
    结构行从文本块列表中拿掉，裁图仍覆盖原来的表带范围，模型输出的首尾空行
    再由 :func:`_trim_boundary_empty_rows` 清理并平移合并区。
    """
    return _strip_caption_rows(_trim_prose_rows(band))


def _trim_prose_rows(band: list[list]) -> list[list]:
    """只剥顶部「近全宽的长正文行」（旧口径，同时作为裁图边界基准）。"""
    if len(band) < 3:
        return band
    left = min(cell.bbox[0] for row in band for cell in row)
    right = max(cell.bbox[2] for row in band for cell in row)
    width = max(right - left, 1.0)

    def prose(row: list) -> bool:
        if len(row) != 1:
            return False
        cell = row[0]
        return (cell.bbox[2] - cell.bbox[0]) > width * WIDE_ROW_RATIO and len(
            cell.text.strip()
        ) >= MIN_PROSE_CHARS

    first = 0
    while first < len(band) - 1 and prose(band[first]):
        first += 1
    if first >= len(band) - 1:
        return band
    return band[first:]


def _strip_caption_rows(band: list[list]) -> list[list]:
    """继续剥掉表题与短句尾等结构行，但不改变裁图边界。"""
    if len(band) < 3:
        return band
    left = min(cell.bbox[0] for row in band for cell in row)
    right = max(cell.bbox[2] for row in band for cell in row)
    width = max(right - left, 1.0)

    def caption(row: list) -> bool:
        if len(row) != 1:
            return False
        text = row[0].text.strip()
        return 0 < len(text) <= 80 and bool(_CAPTION_PREFIX.match(text))

    def prose_tail(row: list) -> bool:
        if len(row) != 1:
            return False
        cell = row[0]
        text = cell.text.strip()
        if not text or not text.endswith(("。", "！", "？", "；")):
            return False
        return len(text) <= 16 or (cell.bbox[2] - cell.bbox[0]) > width * WIDE_ROW_RATIO

    first = 0
    while first < len(band) - 1 and (caption(band[first]) or prose_tail(band[first])):
        first += 1
    if first >= len(band) - 1:
        return band
    return band[first:]


def _is_scale_legend_row(row: list[str]) -> bool:
    """图下色标/刻度行：首格以「高/低」开头，其余只含数字与刻度符号。"""
    cells = [informative_text(value) for value in row if informative_text(value)]
    if len(cells) < 2 or not cells[0].startswith(("高", "低")):
        return False
    rest = cells[0][1:] + "".join(cells[1:])
    return bool(rest) and all(char.isdigit() or char in ".,，、;；:：-—–/~% " for char in rest)


def _is_scale_number_row(row: list[str]) -> bool:
    """色标下的纯刻度数字行（如 ``35001000 | 500 | 400300``）。"""
    cells = [informative_text(value) for value in row if informative_text(value)]
    if len(cells) < 2:
        return False
    joined = "".join(cells)
    return bool(joined) and all(char.isdigit() or char in ".,，、;；:：-—–/~% " for char in joined)


def _is_scale_marker_row(row: list[str]) -> bool:
    """色标高/低端点被单独认成一格（常见于压缩/旋转后）。"""
    cells = [informative_text(value) for value in row if informative_text(value)]
    return cells in (["高"], ["低"])


def informative_text(value: str) -> str:
    return "".join(char for char in str(value) if not char.isspace())


def _trim_scale_legend_rows(
    values: list[list[str]],
    merges: tuple[tuple[int, int, int, int], ...],
) -> tuple[list[list[str]], tuple[tuple[int, int, int, int], ...]]:
    """去掉贴在图下色标上的伪表行，避免把刻度数字当成表格数据。"""
    bottom = len(values)
    while bottom > 2:
        if _is_scale_legend_row(values[bottom - 1]):
            bottom -= 1
            continue
        if (
            bottom >= 2
            and _is_scale_number_row(values[bottom - 1])
            and _is_scale_marker_row(values[bottom - 2])
        ):
            bottom -= 2
            continue
        break
    if bottom == len(values):
        return values, merges
    kept = values[:bottom]
    adjusted = [merge for merge in merges if merge[2] < bottom]
    return kept, tuple(adjusted)


def _trim_boundary_empty_rows(
    values: list[list[str]],
    merges: tuple[tuple[int, int, int, int], ...],
) -> tuple[list[list[str]], tuple[tuple[int, int, int, int], ...]]:
    """去掉模型因表带端部结构行仍回归出的首尾全空行，并同步平移合并区。"""
    top = 0
    while top < len(values) - 2 and not any(values[top]):
        top += 1
    bottom = len(values)
    while bottom - top > 2 and not any(values[bottom - 1]):
        bottom -= 1
    if top == 0 and bottom == len(values):
        return values, merges
    trimmed = values[top:bottom]
    adjusted: list[tuple[int, int, int, int]] = []
    for r0, c0, r1, c1 in merges:
        if r1 < top or r0 >= bottom:
            continue
        adjusted.append((max(r0, top) - top, c0, min(r1, bottom - 1) - top, c1))
    return trimmed, tuple(adjusted)


def table_band(cells: list) -> tuple[tuple[float, float, float, float], list] | None:
    """找「像表格」的连续行带，返回 (外接框, 带内文本块)。

    判据刻意保守：至少 2 排、每排至少 2 格、总格 ≥6、格子文本是短语而不是整行句子。
    正文页（每排只有一块长文本）和双栏论文（每排两块长句）都会被挡在门外，
    避免把整页正文误当表格喂给模型。
    """
    usable = [cell for cell in cells if cell.text.strip()]
    if len(usable) < MIN_CELLS or len(usable) > MAX_BAND_CELLS:
        return None
    rows = _row_groups(usable)
    row_height = median(_height(cell) for cell in usable)

    bands: list[list[list]] = []
    for row in rows:
        if bands and _center_y(row[0]) - _center_y(bands[-1][-1][-1]) <= row_height * BAND_GAP:
            bands[-1].append(row)
        else:
            bands.append([row])

    best_score = (-1, -1)
    best_cells: list = []
    best_crop_cells: list = []
    for band in bands:
        crop_band = _trim_prose_rows(band)
        cell_band = _strip_caption_rows(crop_band)
        flat = [cell for row in cell_band for cell in row]
        crop_flat = [cell for row in crop_band for cell in row]
        multi_rows = sum(1 for row in cell_band if len(row) >= MIN_ROW_CELLS)
        if len(flat) < MIN_CELLS or multi_rows < 2:
            continue
        if median([len(cell.text.strip()) for cell in flat]) > MAX_MEDIAN_CHARS:
            continue
        score = (multi_rows, len(flat))
        if score > best_score:
            best_score = score
            best_cells = flat
            best_crop_cells = crop_flat

    if not best_cells:
        return None
    left = min(cell.bbox[0] for cell in best_crop_cells)
    top = min(cell.bbox[1] for cell in best_crop_cells)
    right = max(cell.bbox[2] for cell in best_crop_cells)
    bottom = max(cell.bbox[3] for cell in best_crop_cells)
    return (left, top, right, bottom), best_cells


def _preprocess(image) -> np.ndarray:
    """PaddleOCR 官方预处理：等比缩放到长边 488 → ImageNet 归一化 → 补零成 488² → CHW。

    ``cv2.resize`` 的默认线性插值用 PIL 的 BILINEAR（``resample=1``）等价替代，
    避免为了十几行预处理引入 40 MB 的 OpenCV。
    """
    width, height = image.size
    ratio = IMAGE_SIDE / float(max(height, width))
    resized = image.resize(
        (
            max(int(width * ratio), 1),
            max(int(height * ratio), 1),
        ),
        1,
    )
    array = np.asarray(resized, dtype="float32") / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype="float32")
    std = np.array([0.229, 0.224, 0.225], dtype="float32")
    array = (array - mean) / std
    canvas = np.zeros((IMAGE_SIDE, IMAGE_SIDE, 3), dtype="float32")
    part_h, part_w = array.shape[:2]
    canvas[:part_h, :part_w, :] = array
    return canvas.transpose(2, 0, 1)[None, ...]


def _charset(session) -> list[str]:
    """结构词表藏在 ONNX 元数据里（模型自带，无需额外 txt）。"""
    meta = session.get_modelmeta().custom_metadata_map
    return meta["character"].splitlines()


_TD_TOKENS = ("<td>", "<td", "<td></td>")


def _logic_points(structure: list[str]) -> list[tuple[int, int, int, int]]:
    """结构 token → (r0, c0, r1, c1)：先取跨度，再找第一个没被占用的列。"""
    points: list[tuple[int, int, int, int]] = []
    row = 0
    column = 0
    occupied: set[tuple[int, int]] = set()
    index = 0
    while index < len(structure):
        token = structure[index]
        if token == "<tr>":
            column = 0
        elif token == "</tr>":
            row += 1
        elif token.startswith("<td"):
            row_span = 1
            column_span = 1
            # 只有「还没闭合的 <td」后面才跟着 colspan/rowspan 属性；
            # 已经带 ``>`` 的 ``<td>`` / ``<td></td>`` 不能往后扫，否则会把下一行的
            # rowspan 读成自己的跨度（曾有真实样本因此整表错位）。
            if token == "<td":
                cursor = index + 1
                while cursor < len(structure) and not structure[cursor].startswith(">"):
                    attribute = structure[cursor]
                    if "colspan=" in attribute:
                        column_span = _span(attribute)
                    elif "rowspan=" in attribute:
                        row_span = _span(attribute)
                    cursor += 1
                index = cursor
            while (row, column) in occupied:
                column += 1
            points.append((row, column, row + row_span - 1, column + column_span - 1))
            for extra_row in range(row, row + row_span):
                for extra_column in range(column, column + column_span):
                    occupied.add((extra_row, extra_column))
            column += column_span
        index += 1
    return points


def _span(attribute: str) -> int:
    try:
        return max(int(attribute.split("=")[1].strip("\"'")), 1)
    except (IndexError, ValueError):
        return 1


def _overlap(first, second) -> float:
    """两个矩形框的 IoU。"""
    left = max(first[0], second[0])
    top = max(first[1], second[1])
    right = min(first[2], second[2])
    bottom = min(first[3], second[3])
    if left >= right or top >= bottom:
        return 0.0
    intersect = (right - left) * (bottom - top)
    area_first = (first[2] - first[0]) * (first[3] - first[1])
    area_second = (second[2] - second[0]) * (second[3] - second[1])
    union = area_first + area_second - intersect
    return intersect / union if union > 0 else 0.0


def _l1(first, second) -> float:
    return (
        abs(first[0] - second[0])
        + abs(first[1] - second[1])
        + abs(second[2] - first[2])
        + abs(second[3] - first[3])
    )


def _match(text_boxes, cell_boxes) -> dict[int, list[int]]:
    """文本块 → 单元格：按 (1-IoU, L1 距离) 取最贴合的一个格子。

    退化框（``<td></td>`` 空格在模型里回归成零面积的框）不参与竞争，
    否则空格的零坐标会把附近的文本吞掉。
    """
    matched: dict[int, list[int]] = {}
    for text_index, text_box in enumerate(text_boxes):
        ranked: list[tuple[tuple[float, float], int]] = []
        for cell_index, cell_box in enumerate(cell_boxes):
            if cell_box[0] == cell_box[2] and cell_box[1] == cell_box[3]:
                continue
            ranked.append(
                ((1.0 - _overlap(text_box, cell_box), _l1(text_box, cell_box)), cell_index)
            )
        if not ranked:
            continue
        ranked.sort(key=lambda item: item[0])
        best = ranked[0]
        if best[0][0] >= 1.0 - 0.1**8:
            continue
        matched.setdefault(best[1], []).append(text_index)
    return matched


def _decode(session, inputs: np.ndarray, size: tuple[int, int]):
    """结构序列 → 逻辑坐标 + 每格的裁图坐标框（x1,y1,x2,y2）。"""
    input_name = session.get_inputs()[0].name
    bbox_preds, structure_probs = session.run(None, {input_name: inputs})
    charset = _charset(session)
    # 官方解码把 sos/eos 拼在词表两端：索引 0 是 sos，末位是 eos。
    tokens = ["sos", *charset, "eos"]
    best = structure_probs[0].argmax(axis=-1)
    score = float(np.mean(structure_probs[0].max(axis=-1)))

    width, height = size
    ratio = min(IMAGE_SIDE / float(height), IMAGE_SIDE / float(width))
    x_ratio = IMAGE_SIDE / (width * ratio)
    y_ratio = IMAGE_SIDE / (height * ratio)

    boxes: list[tuple[float, float, float, float]] = []
    structure: list[str] = []
    for index, token_index in enumerate(best):
        token = tokens[int(token_index)]
        if index > 0 and token == "eos":
            break
        if token in {"sos", "eos"}:
            continue
        structure.append(token)
        if token not in _TD_TOKENS:
            continue
        raw = bbox_preds[0, index].astype("float64").copy()
        raw[0::2] *= width * x_ratio
        raw[1::2] *= height * y_ratio
        xs = raw[0::2]
        ys = raw[1::2]
        boxes.append((float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())))

    spans = _logic_points(structure)
    if len(boxes) != len(spans):
        logger.debug("结构格数 %s 与框数 %s 不一致，按最小长度截断", len(spans), len(boxes))
        limit = min(len(boxes), len(spans))
        spans, boxes = spans[:limit], boxes[:limit]
    return spans, boxes, score


def structure_from_image_bytes(
    image_bytes: bytes,
    cells: list,
    *,
    band_box: tuple[float, float, float, float] | None = None,
) -> TableStructure | None:
    """页面图 + 文本块 → 结构化表格；不像表格、模型缺失或置信度低时返回 None。

    传入 ``band_box`` 时跳过内置 ``table_band`` 启发式，直接按调用方给定的表带裁剪与
    匹配（PDF 文本层分块后的表格行数/块数可能超过图片 OCR 的保守上限）。
    """
    if not is_enabled():
        return None
    session = _session()
    if session is None:
        return None
    if band_box is None:
        band = table_band(cells)
        if band is None:
            return None
        band_box, band_cells = band
    else:
        band_cells = list(cells)
        if len(band_cells) < MIN_CELLS:
            return None
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow 是必装依赖
        return None

    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    offset_x = max(int(band_box[0] - CROP_PADDING), 0)
    offset_y = max(int(band_box[1] - CROP_PADDING), 0)
    crop = image.crop(
        (
            offset_x,
            offset_y,
            min(int(band_box[2] + CROP_PADDING) + 1, image.width),
            min(int(band_box[3] + CROP_PADDING) + 1, image.height),
        )
    )
    try:
        spans, boxes, score = _decode(session, _preprocess(crop), crop.size)
    except Exception:  # 推理异常一律降级
        logger.warning("表格结构模型推理失败，回退规则法", exc_info=True)
        return None
    if score < MIN_SCORE or not spans:
        logger.debug("表格结构置信度 %.2f 偏低，回退规则法", score)
        return None

    text_boxes = [
        (
            cell.bbox[0] - offset_x,
            cell.bbox[1] - offset_y,
            cell.bbox[2] - offset_x,
            cell.bbox[3] - offset_y,
        )
        for cell in band_cells
    ]
    texts = [cell.text for cell in band_cells]
    matched = _match(text_boxes, boxes)

    rows = max((span[2] for span in spans), default=-1) + 1
    columns = max((span[3] for span in spans), default=-1) + 1
    if rows < 2 or columns < 2:
        return None

    absorbed = sum(len(indexes) for indexes in matched.values())
    coverage = absorbed / len(band_cells) if band_cells else 0.0
    if coverage < MIN_COVERAGE:
        logger.debug(
            "表格结构只吸收了 %.0f%% 的文本块，判为「整页散文」并回退规则法", coverage * 100
        )
        return None

    values = [["" for _ in range(columns)] for _ in range(rows)]
    merges: list[tuple[int, int, int, int]] = []
    for span_index, (r0, c0, r1, c1) in enumerate(spans):
        if r1 >= rows or c1 >= columns:
            continue
        if r1 > r0 or c1 > c0:
            merges.append((r0, c0, r1, c1))
        indexes = matched.get(span_index, [])
        if not indexes:
            continue
        joined = " ".join(texts[index].strip() for index in sorted(indexes)).strip()
        existing = values[r0][c0]
        # 同一逻辑格被拆成两个 span 时追加而不是覆盖：覆盖会静默吃掉整段文字。
        values[r0][c0] = f"{existing} {joined}".strip() if existing else joined

    filled = sum(1 for row in values for cell in row if cell)
    if filled < MIN_CELLS:
        return None
    merges_tuple = tuple(merges)
    values, trimmed_merges = _trim_scale_legend_rows(values, merges_tuple)
    values, trimmed_merges = _trim_boundary_empty_rows(values, trimmed_merges)
    return TableStructure(
        values=values,
        merges=trimmed_merges,
        band=(offset_x, offset_y, offset_x + crop.width, offset_y + crop.height),
        score=score,
    )


def matrix_from_image_bytes(image_bytes: bytes, cells: list) -> list[list[str]]:
    """``structure_from_image_bytes`` 的值矩阵便捷接口（Word/XLSX 主链路用）。"""
    structure = structure_from_image_bytes(image_bytes, cells)
    return structure.matrix() if structure is not None else []
