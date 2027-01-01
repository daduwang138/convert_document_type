"""PDF→Word 页数一致性守护：先保证输出页数与源 PDF 一致，再谈排版精度。

策略（优先级从高到低）：
1. 流式产物重新渲染后的页数 == 源 PDF 页数：保留可编辑流式结果；
2. 不一致：自动回退固定版式（定位式文本框，仍是可编辑文字，保留原格式）；
3. 固定版式仍不一致或构建失败：整页原图落版（最保守保留原格式，页数严格 1:1）；
4. 本机没有 Office / WPS / LibreOffice 时无法渲染核验，跳过并记录日志。

调用时机由 `pdf.py` 的 `PdfToDocxConverter._finish` 决定：只在自动模式下调用；
用户显式选择可编辑模式时不做页数回退。
"""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

from convert_tool.infrastructure.resources import process_resources

logger = logging.getLogger(__name__)

_OFFICE_SLOT = "converters.page_guard_office"

PageCounter = Callable[[Path], int | None]


def _load_office_engine():
    """惰性构建 Office 渲染引擎，避免转换器导入时探测 COM/进程。"""
    from ..external.libreoffice import LibreOfficeRunner
    from ..external.office_com import OfficeComRunner
    from ..external.office_engine import OfficeEngine

    return OfficeEngine(LibreOfficeRunner(None), OfficeComRunner())


def _office_engine():
    return process_resources().required(_OFFICE_SLOT, _load_office_engine)


def _render_docx_to_pdf(docx_path: Path, folder: Path) -> Path | None:
    """把 DOCX 交给本机 Office/WPS/LibreOffice 渲染成 PDF；引擎不可用返回 None。

    渲染失败向上抛出，由各调用方决定是回退整份统计还是放弃质量评估。
    页数核验与版面质量门可以共用同一份产物，避免同一份 DOCX 连续渲染两次。
    """
    from convert_tool.domain.value_objects import FileFormat

    office = _office_engine()
    if not office.supports(FileFormat("docx")):
        return None
    rendered = Path(folder) / "rendered.pdf"
    office.convert_to(docx_path, rendered, FileFormat("pdf"))
    return rendered


def _pdf_page_count(path: Path) -> int:
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    document = pymupdf.open(str(path))
    try:
        return int(document.page_count)
    finally:
        document.close()


def _rendered_docx_page_count_single(docx_path: Path) -> int | None:
    """整份 DOCX 交给本机 Office/WPS/LibreOffice 统计页数；不可用返回 None。"""
    try:
        from convert_tool.domain.value_objects import FileFormat

        office = _office_engine()
        # 快速路径：直接读 Word/WPS 排版页数（ComputeStatistics），避免整份 DOCX→PDF。
        if office.com.supports(FileFormat("docx")):
            try:
                pages = office.com.count_docx_pages(docx_path)
            except Exception as error:  # 统计失败退回渲染核验
                logger.warning("Office 直接统计页数失败，改用渲染核验：%s", error)
                pages = None
            if pages is not None:
                return pages
        with tempfile.TemporaryDirectory(prefix="docx-page-count-") as folder:
            rendered = _render_docx_to_pdf(docx_path, Path(folder))
            if rendered is None:
                return None
            return _pdf_page_count(rendered)
    except Exception as error:  # 核验失败不应阻断主转换
        logger.warning("无法渲染核验 Word 页数：%s", error)
        return None


def _segmented_docx_page_count(docx_path: Path) -> int | None:
    """超长固定版式 DOCX 按 nextPage 分节切成小文档逐段统计再求和。

    只在文档满足「每节 nextPage、关系类型简单」时切分；流式 continuous/nextColumn
    文档或切分异常时返回 None，由调用方回退整份统计。
    """
    from .docx_sections import split_docx_sections

    with tempfile.TemporaryDirectory(prefix="docx-page-seg-") as folder:
        parts = split_docx_sections(docx_path, Path(folder))
        if not parts:
            return None
        total = 0
        for part in parts:
            count = _rendered_docx_page_count_single(part)
            if count is None:
                return None
            total += count
        logger.info("分段 Office 计页：%d 段合计 %d 页（%s）", len(parts), total, docx_path.name)
        return total


def rendered_docx_page_count(docx_path: Path) -> int | None:
    """把 DOCX 交给本机 Office/WPS/LibreOffice 渲染成 PDF 后数页；不可用返回 None。"""
    if docx_path.suffix.lower() == ".docx" and docx_path.is_file():
        try:
            segmented = _segmented_docx_page_count(docx_path)
        except Exception as error:  # 分段失败回退整份
            logger.warning("分段 Office 计页失败，改用整份统计：%s", error)
            segmented = None
        if segmented is not None:
            return segmented
    return _rendered_docx_page_count_single(docx_path)


def _swap_in(temp: Path, target: Path) -> None:
    os.replace(temp, target)


def _try_mixed_fallback(
    source_pdf: Path,
    target_docx: Path,
    source_pages: int,
    counter: PageCounter,
    *,
    reason: str,
    on_pages: Callable[[int | None], None] | None = None,
) -> bool:
    """自动降级优先走可重排/混合渲染，而不是整份文本框固定落版。

    仅对中等页数文本型 PDF 尝试，避免超大样本在自动兜底里耗时失控；超过阈值
    或模型渲染不出有效文本时返回 False，由调用方继续固定版式/整页原图兜底。
    """
    if source_pages > 200:
        return False
    from ..document_ir.assemble import assemble_document_model
    from ..document_ir.render.docx_reflow import needs_mixed_layout, write_docx
    from .docx_structure import inspect_docx

    temp = target_docx.with_name(f".{target_docx.stem}.mixed{target_docx.suffix}")
    try:
        model = assemble_document_model(source_pdf)
        if not model.pages:
            return False
        mixed = needs_mixed_layout(model, source_pdf)
        write_docx(model, temp, mixed=mixed, source_pdf=source_pdf if mixed else None)
        try:
            # 自动兜底重建后段落里仍是文本层原文：用零模型成本的确定性公式转换
            # 找回 OMML，避免相对流式稿的公式可编辑率回退（不加载 pix2tex）。
            from .docx_layout_fidelity import restore_formulas_ocr

            restore_formulas_ocr(temp, source_pdf, allow_model=False)
        except Exception as error:
            logger.debug("自动兜底后的文本层公式转换失败：%s", error)
        info = inspect_docx(temp)
        if info.get("chars", 0) <= 0 or info.get("kind") not in {"reflow", "mixed"}:
            logger.warning("自动混合/可重排回退产物无有效文本，继续固定版式：%s", reason)
            return False
        output_pages = counter(temp) if counter is not None else None
        if output_pages is not None and output_pages != source_pages:
            logger.info(
                "自动可重排/混合回退页数与源 PDF 不一致（源 %d，输出 %d），按页数优化目标保留可编辑稿",
                source_pages,
                output_pages,
            )
        _swap_in(temp, target_docx)
        if on_pages is not None:
            on_pages(output_pages)
        logger.info(
            "页数守护：%s，自动回退为%s渲染（产物 %s，正文段落 %d、文本框 %d）",
            reason,
            "混合（按区域降级）" if mixed else "可重排",
            info.get("kind"),
            info.get("body_paragraphs", 0),
            info.get("textboxes", 0),
        )
        return True
    except Exception as error:
        logger.warning("自动可重排/混合回退失败，继续固定版式：%s", error)
        return False
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def _fallback_fixed(
    source_pdf: Path,
    target_docx: Path,
    source_pages: int,
    counter: PageCounter,
    *,
    reason: str = "流式结果页数不一致",
    on_pages: Callable[[int | None], None] | None = None,
) -> bool:
    """自动兜底入口：优先可重排/混合渲染；失败再退回固定版式，最后整页原图。

    函数名保留 `_fallback_fixed` 兼容既有调用与测试注入，但内部顺序已改为
    先 `_try_mixed_fallback`，显式 `LayoutMode.FIXED` 仍直接走固定版式引擎。
    """
    from .pdf_fixed_layout import build_fixed_layout

    if _try_mixed_fallback(
        source_pdf,
        target_docx,
        source_pages,
        counter,
        reason=reason,
        on_pages=on_pages,
    ):
        return True

    temp = target_docx.with_name(f".{target_docx.stem}.fixed{target_docx.suffix}")
    try:
        text_cache: dict[int, list[dict]] = {}
        build_fixed_layout(source_pdf, temp, text_cache=text_cache)
        restored = 0
        try:
            from .docx_layout_fidelity import restore_formulas_fixed_layout

            restored = restore_formulas_fixed_layout(
                temp, source_pdf=source_pdf, pdf_text_cache=text_cache
            )
        except Exception as error:  # 公式可编辑化失败不能破坏固定版式
            logger.warning("固定版式文本框公式转换跳过：%s", error)
            restored = 0
        # 固定版式与 OMML 合并在同一次页数核验里检查：大多数样本无 OMML 改动，
        # 这样比先数一遍固定版式、再数一遍 OMML 少启动一次 WPS/Office（约 5–6 秒）。
        fixed_pages = counter(temp)
        if fixed_pages is not None and fixed_pages != source_pages and restored:
            logger.warning(
                "固定版式文本框转 OMML 后页数变化（%d→%d），回退无 OMML 的固定版式",
                source_pages,
                fixed_pages,
            )
            build_fixed_layout(source_pdf, temp)
            restored = 0
            fixed_pages = counter(temp)
        if fixed_pages is not None and fixed_pages != source_pages:
            logger.warning(
                "固定版式输出仍与源 PDF 页数不一致：源 %d 页，固定版式 %d 页；改用整页原图保留原格式",
                source_pages,
                fixed_pages,
            )
            return False
        _swap_in(temp, target_docx)
        if on_pages is not None:
            on_pages(fixed_pages)
        logger.info(
            "页数守护：%s，已改用固定版式（定位式可编辑文本）保留原格式，共 %d 页；"
            "文本框公式转 OMML %d 处",
            reason,
            source_pages,
            restored,
        )
        return True
    except Exception as error:  # 固定版式失败继续走整页原图
        logger.warning("固定版式回退失败，改用整页原图：%s", error)
        return False
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def _fallback_raster(source_pdf: Path, target_docx: Path, source_pages: int) -> bool:
    from .pdf_fixed_layout import build_page_image_docx

    temp = target_docx.with_name(f".{target_docx.stem}.raster{target_docx.suffix}")
    try:
        build_page_image_docx(source_pdf, temp)
        _swap_in(temp, target_docx)
        logger.info(
            "页数守护：已按整页原图保留原格式（不可编辑兜底），共 %d 页",
            source_pages,
        )
        return True
    except Exception as error:  # 兜底失败保留现有流式产物
        logger.warning("整页原图兜底失败，保留当前 Word 产物：%s", error)
        return False
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def _fallback_low_quality_flow(
    source_pdf: Path,
    target_docx: Path,
    source_pages: int,
    counter: PageCounter,
    *,
    rendered_pdf: Path | None = None,
    on_rendered: Callable[[int | None], None] | None = None,
) -> str | None:
    """页数一致但行级版面严重错位时，保守回退固定版式。"""
    from .layout_quality import assess_docx_layout

    if rendered_pdf is None:
        quality = assess_docx_layout(source_pdf, target_docx)
    else:
        quality = assess_docx_layout(source_pdf, target_docx, rendered_pdf=rendered_pdf)
    if quality is None or not quality.low_quality:
        if quality is not None:
            logger.info(
                "流式版面质量门通过：位置 %.4f / 严格对齐 %.4f / %d 行",
                quality.line_position,
                quality.line_aligned,
                quality.matched_lines,
            )
        return None

    logger.warning(
        "流式稿页数一致但版面质量过低（位置 %.4f、严格对齐 %.4f、%d 行），回退固定版式",
        quality.line_position,
        quality.line_aligned,
        quality.matched_lines,
    )
    if _fallback_fixed(
        source_pdf,
        target_docx,
        source_pages,
        counter,
        reason="流式结果页数一致但版面错位明显",
        on_pages=on_rendered,
    ):
        return "fixed"
    if _fallback_raster(source_pdf, target_docx, source_pages):
        if on_rendered is not None:
            on_rendered(source_pages)
        return "raster"
    return None


def enforce_page_count(
    source_pdf: Path,
    target_docx: Path,
    source_pages: int,
    counter: PageCounter | None = None,
    *,
    fixed_already: bool = False,
    quality_gate: bool = False,
    allow_degrade: bool = True,
    on_rendered: Callable[[int | None], None] | None = None,
) -> str:
    """核验并守护 Word 产物页数/版面质量。

    返回值：`matched`（原本一致）、`fixed`（已自动兜底降级；优先可重排/混合渲染，
    失败才固定版式）、`raster`（已回退整页原图）、`unverified`（无渲染引擎无法核验）、
    `kept`（兜底失败或扫描件保留可编辑 OCR 结果）。

    `allow_degrade=False` 用于扫描件 OCR 路线：页数不一致时保留可编辑 OCR 结果
    并返回 `kept`，不再用固定版式/整页图片覆盖已识别出的可编辑文本。

    开启质量门且使用默认核验器（未注入 `counter`）时，先渲染一次 DOCX→PDF：
    页数从这份 PDF 读，页数一致时版面评分继续用同一份 PDF，不再二次渲染。
    """
    probe = counter if counter is not None else rendered_docx_page_count
    if quality_gate and not fixed_already and counter is None:
        with tempfile.TemporaryDirectory(prefix="docx-quality-render-") as folder:
            try:
                shared = _render_docx_to_pdf(target_docx, Path(folder))
            except Exception as error:  # 渲染失败按无法核验处理
                logger.warning("无法渲染核验 Word 页数：%s", error)
                shared = None
            if shared is not None:
                return _judge_page_count(
                    source_pdf,
                    target_docx,
                    source_pages,
                    _pdf_page_count(shared),
                    probe,
                    quality_gate=True,
                    fixed_already=False,
                    allow_degrade=allow_degrade,
                    rendered_pdf=shared,
                    on_rendered=on_rendered,
                )
    return _judge_page_count(
        source_pdf,
        target_docx,
        source_pages,
        probe(target_docx),
        probe,
        quality_gate=quality_gate,
        fixed_already=fixed_already,
        allow_degrade=allow_degrade,
        on_rendered=on_rendered,
    )


def _judge_page_count(
    source_pdf: Path,
    target_docx: Path,
    source_pages: int,
    rendered: int | None,
    probe: PageCounter,
    *,
    quality_gate: bool,
    fixed_already: bool,
    allow_degrade: bool = True,
    rendered_pdf: Path | None = None,
    on_rendered: Callable[[int | None], None] | None = None,
) -> str:
    if on_rendered is not None:
        on_rendered(rendered)
    if rendered is None:
        logger.info("未检测到可用的 Office/WPS/LibreOffice，跳过 Word 页数核验")
        return "unverified"
    if rendered == source_pages:
        if quality_gate and not fixed_already:
            fallback_status = _fallback_low_quality_flow(
                source_pdf,
                target_docx,
                source_pages,
                probe,
                rendered_pdf=rendered_pdf,
                on_rendered=on_rendered,
            )
            if fallback_status is not None:
                return fallback_status
        return "matched"

    if not allow_degrade:
        logger.warning(
            "Word 输出页数与源 PDF 不一致：源 %d 页，输出 %d 页；扫描件保留可编辑 OCR 结果，不降级为固定版式/整页原图",
            source_pages,
            rendered,
        )
        return "kept"

    logger.warning(
        "Word 输出页数与源 PDF 不一致：源 %d 页，输出 %d 页；自动模式优先改用可重排/混合渲染保底",
        source_pages,
        rendered,
    )
    if not fixed_already and _fallback_fixed(
        source_pdf, target_docx, source_pages, probe, on_pages=on_rendered
    ):
        return "fixed"
    if _fallback_raster(source_pdf, target_docx, source_pages):
        if on_rendered is not None:
            on_rendered(source_pages)
        return "raster"
    return "kept"
