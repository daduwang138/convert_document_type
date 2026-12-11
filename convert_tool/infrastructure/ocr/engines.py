from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import (
    CoordinateSpace,
    Document,
    OcrGeometry,
    OcrLine,
    OcrPage,
    OcrStatus,
)
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

# 引擎内部兜底倍率：配置的唯一权威来源是 Settings.ocr_render_zoom，
# 仅在调用方未显式指定时（如离线脚本）使用。
DEFAULT_RENDER_ZOOM = 2.0

_pymupdf = load_pymupdf

_TSV_FIELDS = (
    "level",
    "block_num",
    "par_num",
    "line_num",
    "left",
    "top",
    "width",
    "height",
    "conf",
    "text",
)


def resolve_source(document: Document | Path, storage=None) -> Path:
    """Document 或 Path → 磁盘路径；Document 需要存储解析器。"""
    if isinstance(document, Path):
        return document
    if storage is None:
        raise ConversionError("OCR 引擎缺少存储解析器")
    return storage.path_of(document)


def render_pages(document: Document | Path, storage=None, zoom: float | None = None) -> list[bytes]:
    zoom = DEFAULT_RENDER_ZOOM if zoom is None else zoom
    pymupdf = _pymupdf()
    path = resolve_source(document, storage)
    opened = pymupdf.open(path)
    try:
        matrix = pymupdf.Matrix(zoom, zoom)
        return [
            opened[index].get_pixmap(matrix=matrix, alpha=False).tobytes("png")
            for index in range(opened.page_count)
        ]
    finally:
        opened.close()


def _is_cjk(char: str) -> bool:
    return "\u4e00" <= char <= "\u9fff" or "\u3000" <= char <= "\u303f"


def _join_words(words: list[tuple[float, float, float, float, str, float]]) -> str:
    parts: list[str] = []
    for index, word in enumerate(words):
        if index and not _is_cjk(parts[-1][-1]) and not _is_cjk(word[4][0]):
            parts.append(" ")
        parts.append(word[4])
    return "".join(parts)


def parse_tesseract_output(stdout: str) -> tuple[OcrLine, ...]:
    rows = stdout.splitlines()
    if not rows:
        return ()
    if rows[0].startswith("level\t"):
        header = rows[0].split("\t")
        index = {name: position for position, name in enumerate(header)}
        if all(field in index for field in _TSV_FIELDS):
            groups: dict[tuple[str, str, str], list] = {}
            for row in rows[1:]:
                columns = row.split("\t")
                if len(columns) <= index["text"] or columns[index["level"]] != "5":
                    continue
                text = columns[index["text"]].strip()
                if not text:
                    continue
                try:
                    confidence = float(columns[index["conf"]])
                    left = float(columns[index["left"]])
                    top = float(columns[index["top"]])
                    width = float(columns[index["width"]])
                    height = float(columns[index["height"]])
                except ValueError:
                    continue
                if confidence < 0:
                    continue
                key = (
                    columns[index["block_num"]],
                    columns[index["par_num"]],
                    columns[index["line_num"]],
                )
                groups.setdefault(key, []).append(
                    (left, top, left + width, top + height, text, confidence)
                )
            lines: list[OcrLine] = []
            for words in groups.values():
                bbox = (
                    min(word[0] for word in words),
                    min(word[1] for word in words),
                    max(word[2] for word in words),
                    max(word[3] for word in words),
                )
                score = sum(word[5] for word in words) / len(words) / 100.0
                lines.append(OcrLine(text=_join_words(words), bbox=bbox, confidence=score))
            return tuple(lines)
    return tuple(OcrLine(text=line.strip()) for line in rows if line.strip())


def _from_lines(lines: tuple[OcrLine, ...], page: int, zoom: float) -> OcrPage:
    positioned = tuple(line for line in lines if line.bbox is not None)
    return OcrPage(
        page=page,
        lines=tuple(line.text for line in lines if line.text),
        boxes=positioned,
        geometry=OcrGeometry(render_zoom=zoom, space=CoordinateSpace.IMAGE_PIXEL),
    )


def _rapidocr_lines(engine, array) -> tuple[OcrLine, ...]:
    """对单张 RGB 数组跑一次 RapidOCR，转成 OcrLine（带 bbox 与置信度）。"""
    result, _ = engine(array)
    lines: list[OcrLine] = []
    for item in result or ():
        box, text, score = item[0], str(item[1]), float(item[2])
        xs = [point[0] for point in box]
        ys = [point[1] for point in box]
        lines.append(
            OcrLine(
                text=text,
                bbox=(min(xs), min(ys), max(xs), max(ys)),
                confidence=score,
            )
        )
    return tuple(lines)


def _postprocess(lines):
    """统一后处理：中文标点还原 + 签署行合并。"""
    from .postprocess import apply

    return apply(lines)


def _recover_ids(lines, array, engine) -> tuple[OcrLine, ...]:
    """对校验失败的身份证号行做多版本重识别纠正（仅采纳校验通过的）。"""
    from .digits import recover_lines

    if array is None:
        return tuple(lines)
    return recover_lines(
        lines, array, lambda variant: [line.text for line in _rapidocr_lines(engine, variant)]
    )[0]


class UnavailableOcrEngine:
    def __init__(self, reason: str) -> None:
        self._status = OcrStatus(engine="none", available=False, reason=reason)

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(
        self,
        document: Document,
        on_page: Callable[[int, int], None] | None = None,
    ) -> tuple[OcrPage, ...]:
        raise ConversionError(self._status.reason)

    def recognize_image_boxes(self, image: bytes) -> tuple[OcrLine, ...]:
        raise ConversionError(self._status.reason)


class RapidOcrEngine:
    def __init__(
        self,
        storage=None,
        languages: tuple[str, ...] = (),
        render_zoom: float | None = None,
    ) -> None:
        self._storage = storage
        self._zoom = DEFAULT_RENDER_ZOOM if render_zoom is None else render_zoom
        note = f"RapidOCR 使用内置模型，语言配置 {'+'.join(languages)} 不生效" if languages else ""
        self._status = OcrStatus(engine="rapidocr-onnxruntime", available=True, reason=note)

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(
        self,
        document: Document,
        on_page: Callable[[int, int], None] | None = None,
    ) -> tuple[OcrPage, ...]:
        from rapidocr_onnxruntime import RapidOCR

        from .enhance import choose_better, safe_red_stamp, to_array, to_red_channel

        engine = RapidOCR()
        pages: list[OcrPage] = []
        images = render_pages(document, self._storage, self._zoom)
        for index, image in enumerate(images):
            array, stamped = safe_red_stamp(image)
            if array is None:
                lines = _rapidocr_lines(engine, image)
            else:
                lines = _rapidocr_lines(engine, array)
                if stamped:
                    # 红章遮挡页：再跑一遍 R 通道，择优，避免变差时回归。
                    alt = _rapidocr_lines(engine, to_array(to_red_channel(image)))
                    lines = choose_better(lines, alt)
                lines = _recover_ids(lines, array, engine)
            pages.append(_from_lines(_postprocess(lines), index, self._zoom))
            if on_page is not None:
                on_page(index + 1, len(images))
        return tuple(pages)

    def recognize_image_boxes(self, image: bytes) -> tuple[OcrLine, ...]:
        from rapidocr_onnxruntime import RapidOCR

        from .enhance import choose_better, safe_red_stamp, to_array, to_red_channel

        array, stamped = safe_red_stamp(image)
        engine = RapidOCR()
        lines = _rapidocr_lines(engine, array if array is not None else image)
        if stamped:
            alt = _rapidocr_lines(engine, to_array(to_red_channel(image)))
            lines = choose_better(lines, alt)
        return lines


class TesseractOcrEngine:
    def __init__(
        self,
        executable: str,
        languages: tuple[str, ...] = (),
        storage=None,
        render_zoom: float | None = None,
    ) -> None:
        self._executable = executable
        self._languages = languages
        self._storage = storage
        self._zoom = DEFAULT_RENDER_ZOOM if render_zoom is None else render_zoom
        self._status = OcrStatus(
            engine="tesseract",
            available=True,
            reason=f"语言包: {'+'.join(languages) if languages else '默认'}",
        )

    @property
    def status(self) -> OcrStatus:
        return self._status

    def _run_tsv(self, image_path: Path) -> str:
        command = [self._executable, str(image_path), "stdout", "tsv"]
        if self._languages:
            command.extend(["-l", "+".join(self._languages)])
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ConversionError("Tesseract 识别超时（超过 120 秒）") from error
        except OSError as error:
            raise ConversionError(f"无法启动 Tesseract: {error}") from error
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise ConversionError(f"Tesseract 识别失败: {detail}")
        return completed.stdout

    def recognize(
        self,
        document: Document,
        on_page: Callable[[int, int], None] | None = None,
    ) -> tuple[OcrPage, ...]:
        from .digits import array_to_png, recover_lines
        from .enhance import choose_better, safe_red_stamp, to_red_channel

        pages: list[OcrPage] = []
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            images = render_pages(document, self._storage, self._zoom)
            for index, image in enumerate(images):
                image_path = root / f"page_{index:03d}.png"
                image_path.write_bytes(image)
                lines = parse_tesseract_output(self._run_tsv(image_path))
                array, stamped = safe_red_stamp(image)
                if stamped:
                    alt_path = root / f"page_{index:03d}_r.png"
                    alt_path.write_bytes(to_red_channel(image))
                    alt = parse_tesseract_output(self._run_tsv(alt_path))
                    lines = choose_better(lines, alt)
                if array is not None:
                    from itertools import count

                    seq = count(1)

                    def _texts(variant, _seq=seq, _root=root) -> list[str]:
                        variant_path = _root / f"id_{next(_seq)}.png"
                        variant_path.write_bytes(array_to_png(variant))
                        return [
                            line.text
                            for line in parse_tesseract_output(self._run_tsv(variant_path))
                        ]

                    lines = recover_lines(lines, array, _texts)[0]
                pages.append(_from_lines(_postprocess(lines), index, self._zoom))
                if on_page is not None:
                    on_page(index + 1, len(images))
        return tuple(pages)

    def recognize_image_boxes(self, image: bytes) -> tuple[OcrLine, ...]:
        with tempfile.TemporaryDirectory() as folder:
            image_path = Path(folder) / "table.png"
            image_path.write_bytes(image)
            return parse_tesseract_output(self._run_tsv(image_path))
