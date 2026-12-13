"""PDF → DOCX「保留原始版式」引擎：按页面绝对坐标落版，不做文本流重排。

为什么需要：pdf2docx 用「段落间距 + 页边距」逼近原版面，页底累计误差会把整段挤到
下一页（1 页变 2 页、20 页变 32 页、911 页变 1410 页），而字符召回对此完全不敏感。

WPS / Acrobat 的做法是给用户两种模式：流式（好编辑、会漂移）与原始版式
（不重排、页数严格一致，代价是文本框不好编辑）。本模块实现后者：

1. 每页一个分节，页宽页高取自 PDF，页边距归零；
2. 每个文本行写成一段「绝对定位文本框」（`w:framePr` 锚定页面，`wrap=none`），
   字体、字号、颜色、粗斜体照抄，文字仍是普通段落文字（可选中、可检索、可编辑）；
3. 位图按原坐标放进同款文本框，矢量图形（线条、色块、印章）整页渲染成背景图垫在下面；
4. 分节之间强制分页，因此输出页数 = 源页数。

已知取舍：文本框不参与排版，用户在 Word 里挪动段落不会重排相邻内容——这正是
「原始版式」模式的定义。默认关闭，由 `CONVERT_PDF_FIXED_LAYOUT=1` 打开。
"""

from __future__ import annotations

import io
from collections.abc import Callable, Sequence
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Emu, Pt, RGBColor

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .xml_text import xml_safe

TWIPS_PER_PT = 20
EMU_PER_PT = 12700
_BACKGROUND_DPI = 150.0


def _sub(parent, tag: str, **attrs: str):
    node = OxmlElement(f"w:{tag}")
    for key, value in attrs.items():
        node.set(qn(f"w:{key}"), value)
    parent.append(node)
    return node


def _frame(paragraph, box: Sequence[float], height: float, page_width: float) -> None:
    """把段落钉在页面坐标上；宽度给到页面右边界，避免字体度量差异触发折行。"""
    ppr = paragraph._p.get_or_add_pPr()
    _sub(ppr, "snapToGrid", val="0")
    width = max(page_width - float(box[0]) - 2.0, 12.0)
    frame = OxmlElement("w:framePr")
    for key, value in (
        ("wrap", "none"),
        ("hAnchor", "page"),
        ("vAnchor", "page"),
        ("hRule", "exact"),
        ("x", str(int(float(box[0]) * TWIPS_PER_PT))),
        ("y", str(int(float(box[1]) * TWIPS_PER_PT))),
        ("w", str(max(int(width * TWIPS_PER_PT), 20))),
        ("h", str(max(int(height * TWIPS_PER_PT), 20))),
    ):
        frame.set(qn(f"w:{key}"), value)
    ppr.append(frame)
    _sub(
        ppr,
        "spacing",
        before="0",
        after="0",
        line=str(max(int(height * TWIPS_PER_PT), 20)),
        lineRule="exact",
    )
    _sub(ppr, "ind", left="0", right="0", firstLine="0")


def _write_span(paragraph, span) -> None:
    text = xml_safe(span.get("text", ""))
    if not text:
        return
    run = paragraph.add_run(text)
    size = span.get("size") or 10.0
    run.font.size = Pt(size)
    flags = span.get("flags", 0)
    run.font.bold = bool(flags & 16)
    run.font.italic = bool(flags & 2)
    color = span.get("color", 0)
    run.font.color.rgb = RGBColor((color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF)
    name = span.get("font")
    if name:
        run.font.name = name
        rpr = run._r.get_or_add_rPr()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rpr.append(fonts)
        for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
            fonts.set(qn(f"w:{attr}"), name)


def _normalized_png(blob: bytes) -> bytes | None:
    """把任意图片字节转成 PNG：PDF 里常见 CMYK JPEG / JPX，python-docx 不认。"""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(blob)) as image:
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, format="PNG")
            return buffer.getvalue()
    except Exception:
        pass
    try:
        pymupdf = load_pymupdf()
        pixmap = pymupdf.Pixmap(blob)
        if pixmap.colorspace is not None and pixmap.colorspace.n > 3:
            pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
        return pixmap.tobytes("png")
    except Exception:
        return None


def _write_picture(document, blob: bytes, rect, page_width: float) -> None:
    png = _normalized_png(blob)
    if png is None:
        return
    paragraph = document.add_paragraph()
    _frame(paragraph, (rect.x0, rect.y0, rect.x1, rect.y1), max(rect.height, 1.0), page_width)
    run = paragraph.add_run()
    run.add_picture(
        io.BytesIO(png),
        width=Emu(int(rect.width * EMU_PER_PT)),
        height=Emu(int(rect.height * EMU_PER_PT)),
    )


def _graphics_only_png(page) -> bytes | None:
    """把页面上的矢量图形渲染成一张背景图（文字与位图已在别处落版）。"""
    pymupdf = load_pymupdf()
    copy = None
    try:
        copy = pymupdf.open()
        copy.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        target = copy[0]
        target.add_redact_annot(target.rect)
        target.apply_redactions(
            text=getattr(pymupdf, "PDF_REDACT_TEXT_REMOVE", 1),
            graphics=getattr(pymupdf, "PDF_REDACT_LINE_ART_NONE", 0),
            images=getattr(pymupdf, "PDF_REDACT_IMAGE_REMOVE", 2),
        )
        pixmap = target.get_pixmap(dpi=_BACKGROUND_DPI, alpha=True)
        return pixmap.tobytes("png")
    except Exception:  # 背景图只是视觉补充，失败不影响文字
        return None
    finally:
        if copy is not None:
            copy.close()


def _has_vector_art(page) -> bool:
    try:
        return bool(page.get_drawings())
    except Exception:  # pragma: no cover - 取图元失败按「没有」处理
        return False


def build_fixed_layout(
    source: Path,
    target: Path,
    background: bool = True,
    progress: Callable[[int], None] | None = None,
    should_abort: Callable[[], bool] | None = None,
) -> None:
    """按页面坐标重建 DOCX；`background` 控制是否渲染矢量图形底图。"""
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(source))
    try:
        if getattr(document, "needs_pass", False):
            raise ValueError("该 PDF 已加密，无法直接转换")
        docx = Document()
        total = document.page_count or 1
        for index, page in enumerate(document):
            if should_abort is not None and should_abort():
                raise RuntimeError("转换已取消")
            section = docx.sections[0] if index == 0 else docx.add_section(WD_SECTION.NEW_PAGE)
            width_pt, height_pt = page.rect.width, page.rect.height
            section.page_width = Pt(width_pt)
            section.page_height = Pt(height_pt)
            for margin in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
                setattr(section, margin, Pt(0))
            section.header_distance = Pt(0)
            section.footer_distance = Pt(0)

            if background and _has_vector_art(page):
                png = _graphics_only_png(page)
                if png:
                    _write_picture(docx, png, page.rect, width_pt)

            for block in page.get_text("dict")["blocks"]:
                if block.get("type") == 1:
                    blob = block.get("image")
                    if not blob:
                        continue
                    rect = pymupdf.Rect(block["bbox"]) & page.rect
                    if rect.width > 1 and rect.height > 1:
                        _write_picture(docx, blob, rect, width_pt)
                    continue
                for line in block.get("lines", []):
                    box = line["bbox"]
                    paragraph = docx.add_paragraph()
                    _frame(paragraph, box, max(box[3] - box[1], 1.0), width_pt)
                    for span in line.get("spans", []):
                        _write_span(paragraph, span)
            if progress is not None:
                progress(int((index + 1) * 100 / total))
        stream = io.BytesIO()
        docx.save(stream)
        target.write_bytes(stream.getvalue())
    finally:
        document.close()


def is_enabled(environ: dict[str, str] | None = None) -> bool:
    import os

    value = (environ or os.environ).get("CONVERT_PDF_FIXED_LAYOUT", "0")
    return value.strip().lower() in {"1", "true", "yes", "on"}


__all__: Sequence[str] = ("build_fixed_layout", "is_enabled")
