"""压缩与归档操作：基础压缩、精细压缩、扫描件增强、PDF/A 导出与复合入口。"""

from __future__ import annotations

import io
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from ..external.ghostscript import GhostscriptRunner
from .params import OptimizeParams

_pymupdf = load_pymupdf


def compress_pdf(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        document.save(str(target), garbage=4, deflate=True, clean=True)
    finally:
        document.close()


def optimize_pdf(sources: Sequence[Path], target: Path, opts: OptimizeParams) -> None:
    """精细压缩：清理冗余 + 按档位重采样内嵌图片。档位由 OptimizeParams 保证合法。"""
    image_params = {
        "low": {"dpi_threshold": 300, "dpi_target": 150, "quality": 85},
        "medium": {"dpi_threshold": 200, "dpi_target": 110, "quality": 70},
        "high": {"dpi_threshold": 150, "dpi_target": 96, "quality": 55},
    }
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        document.rewrite_images(**image_params[opts.level])
        document.save(
            str(target),
            garbage=4,
            clean=True,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
        )
    finally:
        document.close()


def enhance_scan(sources: Sequence[Path], target: Path, opts: OptimizeParams) -> None:
    """扫描件增强：灰度 → 自动对比度 → 二值化，输出更清晰的 PDF。

    threshold=二值化阈值(0 表示不二值化，仅增强对比度)，由 OptimizeParams 保证范围。
    逐页增强写入临时单页 PDF 再合并，内存峰值只与单页图像相关。
    """
    from PIL import Image, ImageOps

    threshold = opts.threshold
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        if document.page_count == 0:
            raise InvalidOperationInputError("PDF 中没有可增强的页面")
        matrix = pymupdf.Matrix(2, 2)
        with tempfile.TemporaryDirectory(prefix="enhance-") as folder:
            parts: list[Path] = []
            for index in range(document.page_count):
                pixmap = document[index].get_pixmap(matrix=matrix, alpha=False)
                with Image.open(io.BytesIO(pixmap.tobytes("png"))) as raw:
                    gray = ImageOps.autocontrast(raw.convert("L"), cutoff=1)
                    if threshold:
                        gray = gray.point(lambda value: 255 if value > threshold else 0, mode="L")
                    part = Path(folder) / f"page_{index:05d}.pdf"
                    gray.convert("RGB").save(part, format="PDF", resolution=200.0)
                    parts.append(part)
            merged = pymupdf.open()
            try:
                for part in parts:
                    single = pymupdf.open(str(part))
                    try:
                        merged.insert_pdf(single)
                    finally:
                        single.close()
                merged.save(str(target), garbage=3, deflate=True)
            finally:
                merged.close()
    finally:
        document.close()


def pdf_to_pdfa(
    sources: Sequence[Path],
    target: Path,
    params: Mapping[str, str],
    runner: GhostscriptRunner,
) -> None:
    """转换为 PDF/A-2 归档格式（依赖 Ghostscript）。"""
    if not runner.available:
        raise InvalidOperationInputError("需要安装 Ghostscript（gswin64c / gs）才能导出 PDF/A")
    runner.to_pdfa(sources[0], target)


def pdf_optimize(
    sources: Sequence[Path], target: Path, params: Mapping[str, str], runner: GhostscriptRunner
) -> None:
    """压缩与优化。params: mode=basic|strong|pdfa|enhance。"""
    opts = OptimizeParams.from_mapping(params)
    if opts.mode == "basic":
        compress_pdf(sources, target, params)
        return
    if opts.mode == "strong":
        optimize_pdf(sources, target, opts)
        return
    if opts.mode == "pdfa":
        pdf_to_pdfa(sources, target, params, runner)
        return
    if opts.mode == "enhance":
        enhance_scan(sources, target, opts)
        return
    raise InvalidOperationInputError("mode 只能是 basic / strong / pdfa / enhance")
