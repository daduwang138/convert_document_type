from __future__ import annotations

from collections.abc import Callable

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import (
    CoordinateSpace,
    Document,
    OcrGeometry,
    OcrLine,
    OcrPage,
    OcrStatus,
)

from .engines import DEFAULT_RENDER_ZOOM, iter_render_pages, page_count

INSTALL_HINT = (
    "pip install winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging "
    "winrt-Windows.Storage.Streams winrt-Windows.Globalization"
)


def windows_ocr_runtime() -> tuple[bool, str]:
    """探测 Windows 内置 OCR 是否可用（绑定 + 系统语言包）。"""
    try:
        from winrt.windows.media.ocr import OcrEngine as WinRTOcrEngine
    except ImportError:
        return False, f"未安装 Windows OCR 绑定：{INSTALL_HINT}"
    try:
        engine = WinRTOcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            return False, "系统未提供可用的 Windows OCR 语言包"
        return True, engine.recognizer_language.language_tag
    except Exception as error:  # WinRT 运行时异常不应让能力探测崩溃
        return False, f"Windows OCR 初始化失败：{error}"


class WindowsMediaOcrEngine:
    """Windows 10/11 内置 OCR 引擎，纯 pip 依赖，无需下载模型或系统级安装。

    通过 WinRT `Windows.Media.Ocr` 识别，IAsyncOperation.get() 同步等待，
    不依赖 asyncio 事件循环；识别语言由系统用户语言配置决定。
    """

    def __init__(self, storage=None, render_zoom: float | None = None) -> None:
        self._storage = storage
        self._zoom = DEFAULT_RENDER_ZOOM if render_zoom is None else render_zoom
        available, reason = windows_ocr_runtime()
        self._status = OcrStatus(
            engine="windows-media-ocr",
            available=available,
            reason=reason,
        )

    @property
    def status(self) -> OcrStatus:
        return self._status

    def _recognize_bitmap(self, image: bytes):
        """PNG 字节 → WinRT OcrResult；整页与区域级识别共用同一条链路。"""
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.media.ocr import OcrEngine as WinRTOcrEngine
        from winrt.windows.storage.streams import (
            DataWriter,
            InMemoryRandomAccessStream,
        )

        engine = WinRTOcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise ConversionError("Windows OCR 引擎当前不可用")
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(image)
        writer.store_async().get()
        writer.flush_async().get()
        stream.seek(0)
        decoder = BitmapDecoder.create_async(stream).get()
        bitmap = decoder.get_software_bitmap_async().get()
        return engine.recognize_async(bitmap).get()

    def recognize_image_text(self, image: bytes) -> tuple[str, ...]:
        """识别单张 PNG 图片，返回按行聚合的文本；供公式等区域级识别复用。"""
        if not self._status.available:
            raise ConversionError(self._status.reason)
        result = self._recognize_bitmap(image)
        return tuple(
            " ".join(word.text for word in line.words)
            for line in result.lines
            if len(line.words) > 0
        )

    def _lines_from_result(self, result) -> tuple[OcrLine, ...]:
        """WinRT OcrResult → 行级文本块（bbox 为像素坐标，页面渲染后）。"""
        lines: list[OcrLine] = []
        for recognised_line in result.lines:
            words = list(recognised_line.words)
            if not words:
                continue
            rects = [word.bounding_rect for word in words]
            bbox = (
                min(rect.x for rect in rects),
                min(rect.y for rect in rects),
                max(rect.x + rect.width for rect in rects),
                max(rect.y + rect.height for rect in rects),
            )
            from .text_normalize import normalize_decimal_reads

            lines.append(
                OcrLine(
                    text=normalize_decimal_reads(" ".join(word.text for word in words)),
                    bbox=bbox,
                    confidence=1.0,
                )
            )
        return tuple(lines)

    def recognize_image_boxes(self, image: bytes) -> tuple[OcrLine, ...]:
        """对单张 PNG 图片识别并返回带坐标的行；供表格结构重建使用。"""
        if not self._status.available:
            raise ConversionError(self._status.reason)
        from .enhance import (
            choose_better,
            needs_detail_retry,
            prepare_small_image,
            retry_upscale_factor,
            scale_line_boxes,
            upscale_image,
        )

        prepared, scale = prepare_small_image(image)
        lines = scale_line_boxes(self._lines_from_result(self._recognize_bitmap(prepared)), scale)
        if needs_detail_retry(lines):
            retry_factor = retry_upscale_factor(prepared, scale)
            if retry_factor > 1:
                retry_image = upscale_image(prepared, retry_factor)
                alt = scale_line_boxes(
                    self._lines_from_result(self._recognize_bitmap(retry_image)),
                    scale * retry_factor,
                )
                lines = choose_better(lines, alt)
        return lines

    def recognize(
        self,
        document: Document,
        on_page: Callable[[int, int], None] | None = None,
    ) -> tuple[OcrPage, ...]:
        if not self._status.available:
            raise ConversionError(self._status.reason)
        from .curvature import CURVATURE_NOTICE, correct_curvature
        from .digits import array_to_png, recover_lines
        from .enhance import (
            RED_STAMP_NOTICE,
            choose_better,
            safe_red_stamp,
            to_red_channel,
        )
        from .perspective import PERSPECTIVE_NOTICE, correct_perspective

        pages: list[OcrPage] = []
        total = page_count(document, self._storage)
        # 逐页渲染，避免长扫描件一次性把全部 PNG 读进内存。
        for index, image in enumerate(iter_render_pages(document, self._storage, self._zoom)):
            original = image
            straight_image, perspective = correct_perspective(image)
            image, curvature = correct_curvature(straight_image)
            lines = self._lines_from_result(self._recognize_bitmap(image))
            if perspective or curvature:
                # 斜拍/弯曲页：矫正图与原图各识别一遍，按综合分择优。
                lines = choose_better(
                    lines, self._lines_from_result(self._recognize_bitmap(original))
                )
            array, stamped = safe_red_stamp(image)
            if stamped:
                alt = self._lines_from_result(self._recognize_bitmap(to_red_channel(image)))
                lines = choose_better(lines, alt)
            if array is not None:
                lines = recover_lines(
                    lines,
                    array,
                    lambda variant: [
                        line.text
                        for line in self._lines_from_result(
                            self._recognize_bitmap(array_to_png(variant))
                        )
                    ],
                )[0]
            from .postprocess import apply

            lines = apply(lines)
            pages.append(
                OcrPage(
                    page=index,
                    lines=tuple(line.text for line in lines),
                    boxes=tuple(lines),
                    geometry=OcrGeometry(
                        render_zoom=self._zoom,
                        space=CoordinateSpace.IMAGE_PIXEL,
                    ),
                    notices=tuple(
                        item
                        for item in (
                            RED_STAMP_NOTICE if stamped else "",
                            PERSPECTIVE_NOTICE if perspective else "",
                            CURVATURE_NOTICE if curvature else "",
                        )
                        if item
                    ),
                )
            )
            if on_page is not None:
                on_page(index + 1, total)
        return tuple(pages)
