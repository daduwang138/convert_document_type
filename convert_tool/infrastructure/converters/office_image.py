"""Word / Excel / PPT → 图片：先转 PDF，再逐页渲染成位图。

高质量路径依赖本机 Office（Word/Excel/PPT COM）或 LibreOffice；Word 还有内置排版
兜底，Excel / PPT 没有可用的内置渲染器，缺套件时必须明确报错而不是产出错版图。

两段式的好处是页面尺寸、分页、页眉页脚全部由 Office 决定，与「先另存 PDF 再截图」
完全一致；渲染段复用 `PdfToImageConverter`，多页自动打包 ZIP。
"""

from __future__ import annotations

import logging

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat

from .contracts import ConversionContext

logger = logging.getLogger(__name__)

# 第一段（排版成 PDF）占总进度的比例，剩余给逐页渲染。
_PDF_SHARE = 60


class OfficeToImageConverter:
    def __init__(self, to_pdf, image_converter) -> None:
        self._to_pdf = to_pdf
        self._image = image_converter

    def convert(self, context: ConversionContext) -> str | None:
        temp_pdf = context.target_path.with_name(f".{context.target_path.stem}.tmp.pdf")
        temp_pdf.unlink(missing_ok=True)
        try:
            self._to_pdf.convert(
                ConversionContext(
                    key=ConversionKey(context.key.source, FileFormat("pdf")),
                    source_path=context.source_path,
                    target_path=temp_pdf,
                    should_abort=context.should_abort,
                    report_progress=lambda percent: context.progress(percent * _PDF_SHARE / 100),
                )
            )
            if not temp_pdf.is_file() or temp_pdf.stat().st_size == 0:
                raise ConversionError("排版阶段没有产出 PDF，无法继续导出图片")
            image_key = ConversionKey(FileFormat("pdf"), context.key.target)
            return self._image.convert(
                ConversionContext(
                    key=image_key,
                    source_path=temp_pdf,
                    target_path=context.target_path,
                    should_abort=context.should_abort,
                    report_progress=lambda percent: context.progress(
                        _PDF_SHARE + percent * (100 - _PDF_SHARE) / 100
                    ),
                )
            )
        finally:
            temp_pdf.unlink(missing_ok=True)


class SpreadsheetToImageConverter:
    """Excel / PPT → 图片：没有内置渲染兜底，缺 Office/LibreOffice 时直接说明原因。"""

    def __init__(self, to_pdf, image_converter, engine=None) -> None:
        self._inner = OfficeToImageConverter(to_pdf, image_converter)
        self._engine = engine

    def convert(self, context: ConversionContext) -> str | None:
        if self._engine is not None and not self._engine.supports(context.key.source):
            raise ConversionError(
                "Excel / PPT 转图片需要本机安装 Microsoft Office 或 WPS（或 LibreOffice）："
                "这两种格式没有内置渲染器，缺套件时无法保证版式正确。"
                "可先装 WPS/Office，或改选「图片 → PDF」等不依赖套件的方向。"
            )
        return self._inner.convert(context)
