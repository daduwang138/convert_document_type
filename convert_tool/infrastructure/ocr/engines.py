from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.ports import OcrEngine
from convert_tool.domain.value_objects import (
    CoordinateSpace,
    Document,
    OcrGeometry,
    OcrLine,
    OcrPage,
    OcrStatus,
)
from convert_tool.infrastructure.document_ir import CharBox, chars_from_ocr_page
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf
from convert_tool.infrastructure.resources import process_resources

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


def recognize_chars(
    engine: OcrEngine,
    document: Document,
    on_page: Callable[[int, int], None] | None = None,
) -> tuple[tuple[CharBox, ...], ...]:
    """调用 OCR 引擎并返回逐页统一字符单元（P1-03 新接口；不改变现有转换流程）。"""
    pages = engine.recognize(document, on_page=on_page)
    return tuple(chars_from_ocr_page(page) for page in pages)


def iter_render_pages(document: Document | Path, storage=None, zoom: float | None = None):
    """逐页渲染 PNG 的生成器：长扫描件不再一次性持有全部页面位图。

    与 :func:`render_pages` 同口径（同一缩放、同一 PNG 编码），但文档只打开一次、
    每页字节在被消费后即可释放；需要总页数时另调 :func:`page_count`。
    """
    zoom = DEFAULT_RENDER_ZOOM if zoom is None else zoom
    pymupdf = _pymupdf()
    path = resolve_source(document, storage)
    opened = pymupdf.open(path)
    try:
        matrix = pymupdf.Matrix(zoom, zoom)
        for index in range(opened.page_count):
            yield opened[index].get_pixmap(matrix=matrix, alpha=False).tobytes("png")
    finally:
        opened.close()


def render_pages(document: Document | Path, storage=None, zoom: float | None = None) -> list[bytes]:
    return list(iter_render_pages(document, storage, zoom))


def page_count(document: Document | Path, storage=None) -> int:
    pymupdf = _pymupdf()
    opened = pymupdf.open(resolve_source(document, storage))
    try:
        return opened.page_count
    finally:
        opened.close()


def render_page(path: Path, index: int, zoom: float) -> bytes:
    """单个页面的位图：每个工作线程各自开文档，避免共享 Document 对象。"""
    pymupdf = _pymupdf()
    opened = pymupdf.open(path)
    try:
        return (
            opened[index].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")
        )
    finally:
        opened.close()


_RAPIDOCR_SLOT = "ocr.rapidocr"
# RapidOCR 实例在推理期会改写内部状态（如检测器按本页宽高比重建 preprocess_op），
# 不是线程安全的：多线程共用同一个单例会互相覆盖，导致串页或异常。
# 推理用独立锁串行化，只保护单次调用，不阻塞加载引擎。
_RAPIDOCR_INFER_LOCK = threading.Lock()


def _rapidocr_provider_kwargs() -> dict[str, bool]:
    """Windows 上检测到 DirectML 时启用 GPU 推理；不可用则保持纯 CPU。"""
    if os.name != "nt":
        return {}
    if os.environ.get("CONVERT_OCR_DISABLE_DML", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return {}
    try:
        import onnxruntime

        if "DmlExecutionProvider" in onnxruntime.get_available_providers():
            return {"det_use_dml": True, "cls_use_dml": True, "rec_use_dml": True}
    except Exception:  # 探测失败按无 GPU 处理
        pass
    return {}


def _load_rapidocr() -> Any:
    """进程级复用 RapidOCR 实例：模型只加载一次，跨任务保持会话热度。

    构造本身约 0.2 秒，但首次推理要额外约 1 秒建 onnxruntime 会话；
    每次转换都新建，等于把这段开销重复付给每个任务。

    有大尺寸整页 OCR 时 CPU 推理是主要耗时；Windows 且 onnxruntime 提供
    DirectML 时优先用 GPU（输出与 CPU 逐行核对一致，229 页扫描件整页耗时约减半）。
    无 DirectML、非 Windows 或会话创建失败自动回退 CPU。
    """
    from rapidocr_onnxruntime import RapidOCR

    kwargs = _rapidocr_provider_kwargs()
    if kwargs:
        try:
            return RapidOCR(**kwargs)
        except Exception:  # 驱动/设备初始化失败不阻断，回退 CPU
            pass
    return RapidOCR()


def rapidocr_engine() -> Any:
    """取进程级共享的 RapidOCR 实例（懒加载槽归属见 `infrastructure.resources`）。"""
    return process_resources().required(_RAPIDOCR_SLOT, _load_rapidocr)


def reset_rapidocr_engine() -> None:
    """释放已加载的 RapidOCR 实例，下次调用重新加载（测试用）。"""
    process_resources().lazy(_RAPIDOCR_SLOT, _load_rapidocr).reset()


def default_ocr_workers() -> int:
    """逐页并行度，默认 1（串行）。

    实测：onnxruntime 默认已把单页推理压到吃满多核，再叠 4 路并行只会互相抢核，
    4 页总耗时从 10.5 秒涨到 16.3 秒。因此默认串行，只在核数充足、页数很多时
    由 CONVERT_OCR_WORKERS 手动开启。
    """
    raw = os.getenv("CONVERT_OCR_WORKERS")
    if raw:
        try:
            return max(1, min(8, int(raw)))
        except ValueError:
            pass
    return 1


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


def _from_lines(
    lines: tuple[OcrLine, ...],
    page: int,
    zoom: float,
    notices: tuple[str, ...] = (),
) -> OcrPage:
    positioned = tuple(line for line in lines if line.bbox is not None)
    return OcrPage(
        page=page,
        lines=tuple(line.text for line in lines if line.text),
        boxes=positioned,
        geometry=OcrGeometry(render_zoom=zoom, space=CoordinateSpace.IMAGE_PIXEL),
        notices=notices,
    )


def _rapidocr_lines(engine, array) -> tuple[OcrLine, ...]:
    """对单张 RGB 数组跑一次 RapidOCR，转成 OcrLine（带 bbox 与置信度）。"""
    with _RAPIDOCR_INFER_LOCK:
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
        workers: int | None = None,
    ) -> None:
        self._storage = storage
        self._zoom = DEFAULT_RENDER_ZOOM if render_zoom is None else render_zoom
        self._workers = max(1, workers if workers is not None else default_ocr_workers())
        note = f"RapidOCR 使用内置模型，语言配置 {'+'.join(languages)} 不生效" if languages else ""
        if self._workers > 1:
            note = (
                f"{note}；逐页并行 {self._workers} 路" if note else f"逐页并行 {self._workers} 路"
            )
        self._status = OcrStatus(engine="rapidocr-onnxruntime", available=True, reason=note)

    @property
    def status(self) -> OcrStatus:
        return self._status

    def _recognize_page(self, path: Path, index: int, engine) -> OcrPage:
        from .curvature import CURVATURE_NOTICE, correct_curvature
        from .enhance import (
            RED_STAMP_NOTICE,
            choose_better,
            safe_red_stamp,
            to_array,
            to_red_channel,
        )
        from .perspective import PERSPECTIVE_NOTICE, correct_perspective

        image = render_page(path, index, self._zoom)
        original = image
        straight_image, perspective = correct_perspective(image)
        image, curvature = correct_curvature(straight_image)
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
        if perspective or curvature:
            # 斜拍/弯曲页矫正后与原图择优：矫正没变好就保留原图结果。
            lines = choose_better(lines, _rapidocr_lines(engine, original))
        notices = tuple(
            item
            for item in (
                RED_STAMP_NOTICE if stamped else "",
                PERSPECTIVE_NOTICE if perspective else "",
                CURVATURE_NOTICE if curvature else "",
            )
            if item
        )
        return _from_lines(_postprocess(lines), index, self._zoom, notices)

    def recognize(
        self,
        document: Document,
        on_page: Callable[[int, int], None] | None = None,
    ) -> tuple[OcrPage, ...]:
        engine = rapidocr_engine()
        path = resolve_source(document, self._storage)
        total = page_count(document, self._storage)
        if total == 0:
            return ()

        if self._workers <= 1 or total == 1:
            pages: list[OcrPage] = []
            for index in range(total):
                pages.append(self._recognize_page(path, index, engine))
                if on_page is not None:
                    on_page(index + 1, total)
            return tuple(pages)

        results: dict[int, OcrPage] = {}
        finished = 0
        pool = ThreadPoolExecutor(max_workers=min(self._workers, total))
        futures = {
            pool.submit(self._recognize_page, path, index, engine): index for index in range(total)
        }
        try:
            for future in as_completed(futures):
                index = futures[future]
                results[index] = future.result()
                finished += 1
                if on_page is not None:
                    on_page(finished, total)
        except BaseException:
            # 进度回调抛出取消异常时不再等待剩余排队页；运行中的页最多再完成当前一页。
            for pending in futures:
                pending.cancel()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        pool.shutdown(wait=True)
        return tuple(results[index] for index in range(total))

    def recognize_image_boxes(self, image: bytes) -> tuple[OcrLine, ...]:
        from .enhance import (
            choose_better,
            needs_detail_retry,
            prepare_small_image,
            retry_upscale_factor,
            safe_red_stamp,
            scale_line_boxes,
            to_array,
            to_red_channel,
            upscale_image,
        )

        prepared, scale = prepare_small_image(image)
        array, stamped = safe_red_stamp(prepared)
        engine = rapidocr_engine()
        lines = scale_line_boxes(
            _rapidocr_lines(engine, array if array is not None else prepared),
            scale,
        )
        if stamped:
            alt = scale_line_boxes(
                _rapidocr_lines(engine, to_array(to_red_channel(prepared))),
                scale,
            )
            lines = choose_better(lines, alt)
        if needs_detail_retry(lines):
            retry_factor = retry_upscale_factor(prepared, scale)
            if retry_factor > 1:
                retry_image = upscale_image(prepared, retry_factor)
                retry_array, _ = safe_red_stamp(retry_image)
                alt = scale_line_boxes(
                    _rapidocr_lines(
                        engine,
                        retry_array if retry_array is not None else retry_image,
                    ),
                    scale * retry_factor,
                )
                lines = choose_better(lines, alt)
        return lines


class TesseractOcrEngine:
    def __init__(
        self,
        executable: str,
        languages: tuple[str, ...] = (),
        storage=None,
        render_zoom: float | None = None,
        *,
        available_languages: tuple[str, ...] = (),
        language_note: str = "",
    ) -> None:
        self._executable = executable
        self._languages = languages
        self._storage = storage
        self._zoom = DEFAULT_RENDER_ZOOM if render_zoom is None else render_zoom
        selected = "+".join(languages) if languages else "默认"
        reason = f"语言包: {selected}"
        if available_languages:
            reason += f"（已安装: {'+'.join(available_languages)}）"
        if language_note:
            reason += f"；{language_note}"
        self._status = OcrStatus(engine="tesseract", available=True, reason=reason)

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
        from .enhance import (
            RED_STAMP_NOTICE,
            choose_better,
            safe_red_stamp,
            to_red_channel,
        )

        pages: list[OcrPage] = []
        total = page_count(document, self._storage)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            # 逐页渲染、逐页落临时文件并在页末清理：229 页扫描件的内存与临时盘峰值
            # 都只与单页大小相关，而不是整本文档。
            for index, image in enumerate(iter_render_pages(document, self._storage, self._zoom)):
                try:
                    from .curvature import CURVATURE_NOTICE, correct_curvature
                    from .perspective import PERSPECTIVE_NOTICE, correct_perspective

                    original = image
                    straight_image, perspective = correct_perspective(image)
                    image, curvature = correct_curvature(straight_image)
                    image_path = root / f"page_{index:03d}.png"
                    image_path.write_bytes(image)
                    lines = parse_tesseract_output(self._run_tsv(image_path))
                    if perspective or curvature:
                        original_path = root / f"page_{index:03d}_orig.png"
                        original_path.write_bytes(original)
                        lines = choose_better(
                            lines, parse_tesseract_output(self._run_tsv(original_path))
                        )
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
                    notices = tuple(
                        item
                        for item in (
                            RED_STAMP_NOTICE if stamped else "",
                            PERSPECTIVE_NOTICE if perspective else "",
                            CURVATURE_NOTICE if curvature else "",
                        )
                        if item
                    )
                    pages.append(_from_lines(_postprocess(lines), index, self._zoom, notices))
                    if on_page is not None:
                        on_page(index + 1, total)
                finally:
                    # 本页派生的临时图（page/id 前缀）立即删除，避免长文档临时目录堆积。
                    for pattern in (f"page_{index:03d}*.png", "id_*.png"):
                        for leftover in root.glob(pattern):
                            try:
                                leftover.unlink()
                            except OSError:
                                pass
        return tuple(pages)

    def recognize_image_boxes(self, image: bytes) -> tuple[OcrLine, ...]:
        from .enhance import (
            choose_better,
            needs_detail_retry,
            prepare_small_image,
            retry_upscale_factor,
            scale_line_boxes,
            upscale_image,
        )

        prepared, scale = prepare_small_image(image)
        with tempfile.TemporaryDirectory() as folder:
            image_path = Path(folder) / "table.png"
            image_path.write_bytes(prepared)
            lines = scale_line_boxes(parse_tesseract_output(self._run_tsv(image_path)), scale)
            if needs_detail_retry(lines):
                retry_factor = retry_upscale_factor(prepared, scale)
                if retry_factor > 1:
                    retry_path = Path(folder) / "table_2x.png"
                    retry_path.write_bytes(upscale_image(prepared, retry_factor))
                    alt = scale_line_boxes(
                        parse_tesseract_output(self._run_tsv(retry_path)),
                        scale * retry_factor,
                    )
                    lines = choose_better(lines, alt)
            return lines
