"""TableFormer（Docling，CDLA-Permissive-2.0 / Apache-2.0）离线结构识别。

为什么在 SLANet+ 之外再上一层：SLANet_plus 官方 PubTabNet TEDS 63.7，SLANeXt 69.65，
而 TableFormer 的 TEDS 是 93.6（简单表 95.4、复杂表 90.1）——复杂表、多层表头、
跨行跨列这些「规则法完全补不上」的形态，差距主要在这里。代价是权重约 177 MB
（encoder 103 MB + decoder 74 MB）。

**全程离线**：权重不进 Git（`tools/fetch_table_models.py` 一次性拉到
`tables/models/tableformer/`，打包时随 `server.spec` 带进绿色版分发包），运行期只读本地
`.onnx`，不联网、不调 API。

实现取舍（两处都是实测踩出来的）：

* **只用结构，不用几何**：TableFormer 的 bbox 头输出 `sigmoid` 后的 (cx,cy,w,h)，坐标系
  被预处理里的 `(C,W,H)` 转置翻过一次，直接换算会整体错位一到两行。而它的强项本来就是
  「哪一行几列、谁跨谁」——这里只取 OTSL 结构，格子几何用文本块在已知行列数上做一维聚类
  （k-means）回推，比换算模型坐标稳。
* **归一化必须 `(p - 255*mean)/std` 再 `/255`**：`data_management.functional.normalize`
  对 numpy 图是 `(img - 255*mean)/std`，漏掉那个 255 会让解码退化成整表 `fcel`、没有 `nl`。
* 自回归解码要**同时**喂完整 tag 前缀和累积 cache，只喂其中一个同样丢 `nl`。
"""

from __future__ import annotations

import io
import logging
import os
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from .learned_table import CROP_PADDING, MIN_COVERAGE, TableStructure, table_band

logger = logging.getLogger(__name__)

MODEL_DIR_NAME = "tableformer"
IMAGE_SIDE = 448
MAX_STEPS = 256
MIN_CELLS = 6
# 448 输入图的归一化参数（tm_config.json: dataset.image_normalization）
_MEAN = np.array([0.94247851, 0.94254675, 0.94292611], dtype="float32")
_STD = np.array([0.17910956, 0.17940403, 0.17931663], dtype="float32")

# OTSL 标签表（tm_config.json: dataset_wordmap.word_map_tag）
TAGS = (
    "<pad>",
    "<unk>",
    "<start>",
    "<end>",
    "ecel",
    "fcel",
    "lcel",
    "ucel",
    "xcel",
    "nl",
    "ched",
    "rhed",
    "srow",
)
START, END = 2, 3
CELL_START = {4, 5, 10, 11, 12}  # ecel/fcel/ched/rhed/srow
NL, LCEL, UCEL, XCEL = 9, 6, 7, 8

_LOCK = threading.Lock()
_SESSIONS: dict[str, Any] | None = None
_SESSIONS_FAILED = False
_DISABLED_LOGGED = False


@dataclass(frozen=True)
class _CellSlot:
    """网格里的一个逻辑格：左上角行列 + 跨度。"""

    row: int
    column: int
    row_span: int = 1
    column_span: int = 1


def model_dir() -> Path | None:
    """权重目录：环境变量 → 包内 `tables/models/tableformer/`。"""
    override = os.environ.get("CONVERT_TABLEFORMER_PATH", "").strip()
    if override:
        candidate = Path(override)
        return candidate if (candidate / "encoder.onnx").is_file() else None
    candidate = Path(__file__).resolve().parent / "models" / MODEL_DIR_NAME
    return candidate if (candidate / "encoder.onnx").is_file() else None


def is_enabled() -> bool:
    """默认关闭：``CONVERT_TABLEFORMER=1`` 才启用。

    实测（26 份公开样本、cell CER 加权）这套 TableFormer 接入比 SLANet+ 差：
    clean-200 由 30.43% 变 38.46%、jpeg-50 31.89% → 38.17%、rotate-0.7 32.56% → 41.25%，
    可信数据空间 28.87% → 42.90%、全国数据资源 4.39% → 18.86%、病历模板 24.30% → 82.24%。
    结构本身是对的（转置还原后行列与真值一致），掉分在「格内文本落位」这一步——
    缺了 bbox 头的正确坐标换算，只能靠文本块一维聚类回推，规则法 + SLANet 的
    逐格 IoU 匹配反而更准。所以默认走 SLANet+，这条留作后续调 bbox 的开关。
    """
    return os.environ.get("CONVERT_TABLEFORMER", "").strip().lower() in {
        "1",
        "on",
        "true",
        "yes",
    }


def available() -> bool:
    return is_enabled() and model_dir() is not None


def _sessions() -> dict[str, Any] | None:
    """懒加载 encoder/decoder 两张图；失败只记一次日志。"""
    global _SESSIONS, _SESSIONS_FAILED, _DISABLED_LOGGED
    if _SESSIONS is not None or _SESSIONS_FAILED:
        return _SESSIONS
    with _LOCK:
        if _SESSIONS is not None or _SESSIONS_FAILED:
            return _SESSIONS
        directory = model_dir()
        if directory is None:
            _SESSIONS_FAILED = True
            if not _DISABLED_LOGGED:
                logger.info("未找到 TableFormer 权重，表格结构继续走 SLANet+")
                _DISABLED_LOGGED = True
            return None
        try:
            import onnxruntime

            options = onnxruntime.SessionOptions()
            options.log_severity_level = 4
            options.graph_optimization_level = onnxruntime.GraphOptimizationLevel.ORT_ENABLE_ALL
            options.enable_cpu_mem_arena = False
            _SESSIONS = {
                name: onnxruntime.InferenceSession(
                    str(directory / f"{name}.onnx"),
                    sess_options=options,
                    providers=["CPUExecutionProvider"],
                )
                for name in ("encoder", "decoder")
            }
        except Exception:  # noqa: BLE001 - 加载失败一律降级
            logger.warning("TableFormer 权重加载失败，退回 SLANet+", exc_info=True)
            _SESSIONS_FAILED = True
        return _SESSIONS


@lru_cache(maxsize=8)
def _prepared(image_bytes: bytes) -> np.ndarray:
    """裁好的表图 → 448×448 归一化张量。"""
    from PIL import Image

    image = Image.open(io.BytesIO(image_bytes)).convert("RGB").resize((IMAGE_SIDE, IMAGE_SIDE))
    array = np.asarray(image, dtype="float32")
    array = ((array - 255.0 * _MEAN) / _STD) / 255.0
    return array.transpose(2, 0, 1)[None, ...]


def _encode(sessions: dict[str, Any], image_bytes: bytes) -> dict[str, np.ndarray]:
    session = sessions["encoder"]
    outputs = session.run(None, {"image": _prepared(image_bytes)})
    return {item.name: value for item, value in zip(session.get_outputs(), outputs, strict=False)}


def _decode(sessions: dict[str, Any], encoded: dict[str, np.ndarray]) -> list[int]:
    """贪心解码 OTSL 标签序列。"""
    decoder = sessions["decoder"]
    cross_k = encoded["cross_k"]
    cross_v = encoded["cross_v"]
    cache = np.zeros((6, 0, 1, 512), dtype="float32")
    tags = [START]
    sequence: list[int] = []
    for _ in range(MAX_STEPS):
        feed_tags = np.array(tags, dtype="int64").reshape(-1, 1)
        logits, _state, cache = decoder.run(
            None,
            {"tags": feed_tags, "cross_k": cross_k, "cross_v": cross_v, "cache": cache},
        )
        token = int(logits.argmax(axis=1)[0])
        if token == END:
            break
        sequence.append(token)
        tags.append(token)
    return sequence


def _build_grid(sequence: list[int]) -> tuple[list[_CellSlot], int, int]:
    """OTSL 序列 → 逻辑格列表；跨行/跨列靠占用表还原。"""
    slots: list[_CellSlot] = []
    occupied: set[tuple[int, int]] = set()
    index_of: dict[tuple[int, int], int] = {}
    row = 0
    column = 0

    for token in sequence:
        if token == NL:
            row += 1
            column = 0
            continue
        while (row, column) in occupied:
            column += 1
        if token in CELL_START:
            slots.append(_CellSlot(row=row, column=column))
            index_of[(row, column)] = len(slots) - 1
            occupied.add((row, column))
        elif token == LCEL:  # 并到左边一格
            left = index_of.get((row, column - 1))
            if left is not None:
                slot = slots[left]
                slots[left] = _CellSlot(slot.row, slot.column, slot.row_span, slot.column_span + 1)
            occupied.add((row, column))
        elif token in (UCEL, XCEL):  # 并到上面一格
            above = index_of.get((row - 1, column))
            if above is not None:
                slot = slots[above]
                slots[above] = _CellSlot(slot.row, slot.column, slot.row_span + 1, slot.column_span)
            occupied.add((row, column))
        column += 1

    rows = max((slot.row + slot.row_span for slot in slots), default=0)
    columns = max((slot.column + slot.column_span for slot in slots), default=0)
    # 预处理把图转置成 (C, W, H)，网络的「行」其实是页面的列——这里转回来
    slots = [_CellSlot(slot.column, slot.row, slot.column_span, slot.row_span) for slot in slots]
    return slots, columns, rows


def _cluster_1d(values: list[float], count: int) -> list[float]:
    """一维 k-means（分位数初始化、20 轮足够收敛），返回升序中心。"""
    if count <= 1 or len(values) <= count:
        return sorted(values)
    ordered = sorted(values)
    centers = [ordered[int((index + 0.5) * len(ordered) / count)] for index in range(count)]
    for _ in range(20):
        buckets: list[list[float]] = [[] for _ in centers]
        for value in values:
            nearest = min(range(len(centers)), key=lambda index: abs(value - centers[index]))
            buckets[nearest].append(value)
        updated = [
            (sum(bucket) / len(bucket)) if bucket else centers[index]
            for index, bucket in enumerate(buckets)
        ]
        if all(abs(a - b) < 0.01 for a, b in zip(centers, updated, strict=False)):
            centers = updated
            break
        centers = updated
    return sorted(centers)


def _boundaries(centers: list[float]) -> list[float]:
    return [(centers[index] + centers[index + 1]) / 2 for index in range(len(centers) - 1)]


def _index_of(value: float, boundaries: list[float]) -> int:
    index = 0
    while index < len(boundaries) and value > boundaries[index]:
        index += 1
    return index


def structure_from_image_bytes(image_bytes: bytes, cells: list) -> TableStructure | None:
    """页面图 + OCR 文本块 → 结构化表格；不像表/权重缺失/解码异常时返回 None。"""
    if not available():
        return None
    sessions = _sessions()
    if sessions is None:
        return None
    band = table_band(cells)
    if band is None:
        return None
    band_box, band_cells = band

    try:
        from PIL import Image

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
        buffer = io.BytesIO()
        crop.save(buffer, format="PNG")
        sequence = _decode(sessions, _encode(sessions, buffer.getvalue()))
    except Exception:  # noqa: BLE001 - 推理异常降级，不打断整份转换
        logger.warning("TableFormer 推理失败，退回 SLANet+", exc_info=True)
        return None

    if not sequence or NL not in sequence:
        return None
    slots, rows, columns = _build_grid(sequence)
    if rows < 2 or columns < 2 or len(slots) < MIN_CELLS:
        return None

    row_centers = _cluster_1d([(cell.bbox[1] + cell.bbox[3]) / 2 for cell in band_cells], rows)
    column_centers = _cluster_1d(
        [(cell.bbox[0] + cell.bbox[2]) / 2 for cell in band_cells], columns
    )
    row_bounds = _boundaries(row_centers)
    column_bounds = _boundaries(column_centers)

    values = [["" for _ in range(columns)] for _ in range(rows)]
    merges: list[tuple[int, int, int, int]] = []
    for slot in slots:
        if slot.row + slot.row_span > rows or slot.column + slot.column_span > columns:
            continue
        if slot.row_span > 1 or slot.column_span > 1:
            merges.append(
                (
                    slot.row,
                    slot.column,
                    slot.row + slot.row_span - 1,
                    slot.column + slot.column_span - 1,
                )
            )

    absorbed = 0
    for cell in band_cells:
        center_x = (cell.bbox[0] + cell.bbox[2]) / 2
        center_y = (cell.bbox[1] + cell.bbox[3]) / 2
        row_index = _index_of(center_y, row_bounds)
        column_index = _index_of(center_x, column_bounds)
        target = None
        for slot in slots:
            if (
                slot.row <= row_index < slot.row + slot.row_span
                and slot.column <= column_index < slot.column + slot.column_span
            ):
                target = slot
                break
        if target is None:
            continue
        text = cell.text.strip()
        if not text:
            continue
        absorbed += 1
        existing = values[target.row][target.column]
        values[target.row][target.column] = f"{existing} {text}".strip() if existing else text

    coverage = absorbed / len(band_cells) if band_cells else 0.0
    if coverage < MIN_COVERAGE:
        logger.debug("TableFormer 只吸收了 %.0f%% 的文本块，判为非表格页", coverage * 100)
        return None

    filled = sum(1 for row in values for cell in row if cell)
    if filled < MIN_CELLS:
        return None
    return TableStructure(
        values=values,
        merges=tuple(merges),
        band=(offset_x, offset_y, offset_x + crop.width, offset_y + crop.height),
        score=coverage,
    )


def matrix_from_image_bytes(image_bytes: bytes, cells: list) -> list[list[str]]:
    structure = structure_from_image_bytes(image_bytes, cells)
    return structure.matrix() if structure is not None else []
