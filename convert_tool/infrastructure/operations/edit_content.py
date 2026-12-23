"""PDF 块级编辑：改字 / 删字 / 换图 / 贴图 / 批注（`pdf_edit_content`）。

为什么单开一个操作而不是继续堆在 `pdf_edit_text` 上：指标要求的是**五类块级编辑**，
`pdf_edit_text` 只覆盖「近似等长替换」。这里把五件事收进一个带 `action` 的操作，
共用同一套「按源文本定位 → 取原字号/颜色 → redact → 回写」的几何逻辑。

精度边界（写进文档、也在错误提示里说明）：

* PDF 是绝对定位绘制流，**没有段落回流**。改字后新文本比原来长时只有三种出路：
  缩字号塞进原框（默认 `fit=shrink`）、允许向右溢出压邻格（`fit=overflow`）、
  只保留原字号不缩（`fit=keep`，长度超出照样溢出）。不做「重排后文」——那等于重排整页，
  与「保留原始版式」冲突。
* 改字会继承原 span 的**字号与颜色**；字体按是否含中日韩字符在 `china-s` / `helv` 之间选，
  不嵌入源字体（PDF 里同名不同字体无法可靠映射，硬猜会出乱码）。
* 换图/贴图按给定矩形落位，`keep_proportion=True`，不裁剪原图。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import InvalidOperationInputError

from .params import EditContentParams
from .pdf_io import open_pdf_document
from .source_names import source_display_name

# 缩字号的下限：再小就失去可读性，宁可溢出并让用户改文案。
_MIN_FONT_PT = 4.0


def edit_pdf_content(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """块级编辑入口。params.action 决定走哪条分支。"""
    opts = EditContentParams.from_mapping(params)
    if opts.action in ("update_text", "delete_text"):
        _edit_text(sources[0], target, opts)
        return
    if opts.action in ("replace_image", "insert_image", "signature"):
        _place_image(sources, target, opts)
        return
    if opts.action == "annotate":
        _annotate(sources[0], target, opts)
        return
    if opts.action == "flatten_annotations":
        _flatten_annotations(sources[0], target, opts)
        return
    if opts.action == "add_form_field":
        _add_form_field(sources[0], target, opts)
        return
    if opts.action == "update_form_field":
        _update_form_field(sources[0], target, opts)
        return
    raise InvalidOperationInputError("未知的 action")


# ---- 文字：改字 / 删字 ----


def _edit_text(source: Path, target: Path, opts: EditContentParams) -> None:
    if not opts.replacements:
        raise InvalidOperationInputError(
            '改字/删字需要 replacements 参数（JSON 数组，形如 [{"old": "张三", "new": "李四"}]）'
        )
    pymupdf = _pymupdf()
    document = open_pdf_document(source)
    try:
        edited = 0
        page_indexes = _page_indexes(document, opts.page)
        for index in page_indexes:
            page = document[index]
            spans = _spans(page)
            writes: list[tuple[object, float, str, float, int]] = []
            hits = 0
            for old, new in opts.replacements:
                for rect in _find_rects(page, old):
                    span = _span_at(spans, rect)
                    size = float(span["size"]) if span else 11.0
                    color = int(span["color"]) if span else 0
                    baseline = float(span["origin"][1]) if span else rect.y1
                    page.add_redact_annot(rect)
                    hits += 1
                    if new:
                        writes.append((rect, baseline, new, size, color))
            if not hits:
                continue
            _apply_redactions(page, images=pymupdf.PDF_REDACT_IMAGE_NONE)
            for rect, baseline, text, size, color in writes:
                _write_text(page, rect, baseline, text, size, color, opts.fit)
            edited += hits
        if not edited:
            raise InvalidOperationInputError(
                _not_found_message(opts.replacements, len(page_indexes))
            )
        document.set_metadata({**document.metadata, "producer": "convert_tool edit_content"})
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def _write_text(page, rect, baseline: float, text: str, size: float, color: int, fit: str) -> None:
    """把新文本写回原位置：按可用宽度决定是否缩字号。"""
    pymupdf = _pymupdf()
    fontname = "china-s" if _is_cjk(text) else "helv"
    font = pymupdf.Font(fontname)
    available = float(rect.width)
    if fit == "shrink" and available > 0:
        measured = font.text_length(text, fontsize=size)
        if measured > available:
            size = max(_MIN_FONT_PT, size * available / measured)
    page.insert_text(
        (float(rect.x0), baseline),
        text,
        fontsize=size,
        fontname=fontname,
        color=_rgb(color),
    )


# ---- 图片：换图 / 贴图 ----


def _place_image(sources: Sequence[Path], target: Path, opts: EditContentParams) -> None:
    if len(sources) < 2:
        raise InvalidOperationInputError(
            "换图/贴图需要在同一任务里带上图片文件（第 2 个文件作为素材）"
        )
    image = sources[1]
    pymupdf = _pymupdf()
    document = open_pdf_document(sources[0])
    try:
        indexes = _page_indexes(document, opts.page)
        if opts.action == "signature" and opts.page is None:
            indexes = [document.page_count - 1]
        page = document[indexes[0]]
        if opts.action == "replace_image":
            if opts.rect is None:
                raise InvalidOperationInputError("换图需要 rect 指定要替换的区域（x0,y0,x1,y1）")
            rect = pymupdf.Rect(*opts.rect)
            page.add_redact_annot(rect)
            _apply_redactions(page, images=pymupdf.PDF_REDACT_IMAGE_REMOVE)
        else:
            rect = _insert_rect(page, opts, image)
        try:
            page.insert_image(rect, filename=str(image), keep_proportion=True, overlay=True)
        except Exception as error:
            raise InvalidOperationInputError(
                f"无法读取图片素材「{source_display_name(image)}」：请确认是有效图片文件"
            ) from error
        document.set_metadata({**document.metadata, "producer": "convert_tool edit_content"})
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def _insert_rect(page, opts: EditContentParams, image: Path):
    """贴图落位：优先 rect；否则按 x / y / width + 图片真实宽高比算矩形。"""
    pymupdf = _pymupdf()
    if opts.rect is not None:
        return pymupdf.Rect(*opts.rect)
    if opts.x is None or opts.y is None or opts.width is None:
        raise InvalidOperationInputError("贴图需要 rect，或 x / y / width 三个参数")
    if opts.width <= 0:
        raise InvalidOperationInputError("width 必须大于 0")
    ratio = 0.75
    size = _image_size(image)
    if size and size[0]:
        ratio = size[1] / size[0]
    height = float(opts.width) * ratio
    x0, y0 = float(opts.x), float(opts.y)
    if opts.anchor == "center":
        x0 -= float(opts.width) / 2
        y0 -= height / 2
    elif opts.anchor == "top-center":
        x0 -= float(opts.width) / 2
    elif opts.anchor == "bottom-center":
        x0 -= float(opts.width) / 2
        y0 -= height
    rect = pymupdf.Rect(x0, y0, x0 + float(opts.width), y0 + height)
    if not rect.intersects(page.rect):
        raise InvalidOperationInputError("贴图位置超出页面范围")
    return rect


def _image_size(path: Path) -> tuple[int, int] | None:
    try:
        from PIL import Image

        with Image.open(path) as image:
            return image.size
    except Exception:  # 读不到尺寸就交给 insert_image 自己缩
        return None


# ---- 批注 ----


def _annotate(source: Path, target: Path, opts: EditContentParams) -> None:
    pymupdf = _pymupdf()
    document = open_pdf_document(source)
    try:
        added = 0
        page_indexes = _page_indexes(document, opts.page)
        for index in page_indexes:
            page = document[index]
            rects = []
            if opts.rect is not None:
                rects.append(pymupdf.Rect(*opts.rect))
            elif opts.text:
                rects.extend(_find_rects(page, opts.text))
            if not rects:
                continue
            for rect in rects:
                _add_annotation(page, rect, opts)
                added += 1
        if not added:
            raise InvalidOperationInputError("批注需要 rect，或 text 能在页面上定位到内容")
        document.set_metadata({**document.metadata, "producer": "convert_tool edit_content"})
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def _add_annotation(page, rect, opts: EditContentParams) -> None:
    color = _rgb(_style_color(opts.style))
    if opts.style == "highlight":
        annot = page.add_highlight_annot(rect)
    elif opts.style == "underline":
        annot = page.add_underline_annot(rect)
    elif opts.style == "strikeout":
        annot = page.add_strikeout_annot(rect)
    elif opts.style == "note":
        annot = page.add_text_annot((rect.x1, rect.y0), opts.content or "批注")
    elif opts.style == "rect":
        annot = page.add_rect_annot(rect)
    elif opts.style == "circle":
        annot = page.add_circle_annot(rect)
    elif opts.style == "line":
        annot = page.add_line_annot(rect.tl, rect.br)
    else:  # freetext
        annot = page.add_freetext_annot(rect, opts.content or "批注", fontsize=10)
    if annot is None:
        return
    try:
        annot.set_colors(stroke=color)
        annot.update(opacity=opts.opacity)
    except Exception:  # 某些注释类型不接受该样式，保留默认外观
        pass


def _style_color(style: str) -> int:
    return 0xFFF2C94C if style == "highlight" else 0xFFCC0000


def _flatten_annotations(source: Path, target: Path, opts: EditContentParams) -> None:
    """把整份文档的批注/高亮等扁平化进页面内容：外观不变，但不再是可编辑批注对象。"""
    _pymupdf()
    document = open_pdf_document(source)
    try:
        if not document.has_annots():
            raise InvalidOperationInputError("文档中没有可扁平化的批注")
        document.bake(annots=True, widgets=False)
        document.set_metadata({**document.metadata, "producer": "convert_tool edit_content"})
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


# ---- PDF 表单字段：创建 / 编辑 ----


def _find_field(document, name: str):
    for page in document:
        for widget in page.widgets() or []:
            if widget.field_name == name:
                return page, widget
    return None


def _checkbox_value(raw: str) -> bool:
    return raw.strip().lower() in ("1", "true", "yes", "on", "是", "checked")


def _add_form_field(source: Path, target: Path, opts: EditContentParams) -> None:
    """新建文本框或复选框；字段名不得与已有字段重复。"""
    if not opts.field_name.strip():
        raise InvalidOperationInputError("新建表单字段需要 field_name 参数")
    if opts.rect is None:
        raise InvalidOperationInputError("新建表单字段需要 rect 指定区域（x0,y0,x1,y1）")
    pymupdf = _pymupdf()
    document = open_pdf_document(source)
    try:
        if _find_field(document, opts.field_name) is not None:
            raise InvalidOperationInputError(f"表单字段已存在：{opts.field_name}")
        index = 0 if opts.page is None else _page_indexes(document, opts.page)[0]
        page = document[index]
        widget = pymupdf.Widget()
        widget.field_name = opts.field_name
        widget.field_type = (
            pymupdf.PDF_WIDGET_TYPE_CHECKBOX
            if opts.field_type == "checkbox"
            else pymupdf.PDF_WIDGET_TYPE_TEXT
        )
        widget.rect = pymupdf.Rect(*opts.rect)
        if opts.field_type == "checkbox":
            widget.field_value = _checkbox_value(opts.field_value)
            widget.field_label = opts.content or opts.field_name
        else:
            widget.field_value = opts.field_value or opts.content
            widget.text_fontsize = 10
            widget.text_color = (0, 0, 0)
            widget.fill_color = (1, 1, 1)
            widget.border_color = (0, 0, 0)
            widget.border_width = 1
        page.add_widget(widget)
        widget.update()
        document.set_metadata({**document.metadata, "producer": "convert_tool edit_content"})
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def _update_form_field(source: Path, target: Path, opts: EditContentParams) -> None:
    """编辑已有表单字段的值与位置（按 field_name 定位）。"""
    if not opts.field_name.strip():
        raise InvalidOperationInputError("编辑表单字段需要 field_name 参数")
    pymupdf = _pymupdf()
    document = open_pdf_document(source)
    try:
        found = _find_field(document, opts.field_name)
        if found is None:
            raise InvalidOperationInputError(f"未找到表单字段：{opts.field_name}")
        _page, widget = found
        if widget.field_type == pymupdf.PDF_WIDGET_TYPE_CHECKBOX:
            widget.field_value = _checkbox_value(opts.field_value or opts.content)
        elif opts.field_value or opts.content:
            widget.field_value = opts.field_value or opts.content
        if opts.rect is not None:
            widget.rect = pymupdf.Rect(*opts.rect)
        widget.update()
        document.set_metadata({**document.metadata, "producer": "convert_tool edit_content"})
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


# ---- 共用小工具 ----


def _apply_redactions(page, *, images: int) -> None:
    """擦除内容时**保留矢量线稿**（表格框线、底纹、页眉横线）。

    `apply_redactions()` 默认 `graphics=PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED`，
    会把与目标框相交的表格线、底色块一起删掉——改一个单元格就把表框打穿，
    是块级编辑最伤版式的一种失误。这里显式关掉线稿擦除。
    """
    pymupdf = _pymupdf()
    page.apply_redactions(images=images, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)


def _find_rects(page, needle: str) -> list:
    """定位目标文字：先走 `search_for`，失败再退到字形级（去空白）匹配。

    为什么需要退路：中文 PDF（尤其 Office 导出、OCR、排版软件导出）常在字与字之间
    插入定位字符或空格，文本层实际是「张 三」「甲 方：」这种碎片，`search_for("张三")`
    直接返回空。这里按 `rawdict` 的字形序列拼串、忽略空白后再找，命中就取这些字形的
    联合外框，因此擦除范围仍然是**字形本身的紧包围盒**，不会连带切掉旁边的内容。
    跨行命中不在此处理（PDF 无回流，回写会错行），交给未命中提示说明。
    """
    if not needle:
        return []
    pymupdf = _pymupdf()
    found = page.search_for(needle)
    if found:
        return found
    key = _squeeze(needle)
    if not key:
        return []
    hits: list[object] = []
    try:
        raw = page.get_text("rawdict")
    except Exception:  # 拿不到字形信息就按未命中处理
        return []
    for block in raw.get("blocks", []):
        for line in block.get("lines", []):
            chars = [
                char
                for span in line.get("spans", [])
                for char in span.get("chars", [])
                if _squeeze(char.get("c", ""))
            ]
            text = "".join(_squeeze(char["c"]) for char in chars)
            start = text.find(key)
            while start >= 0:
                picked = chars[start : start + len(key)]
                rect = pymupdf.Rect(picked[0]["bbox"])
                for char in picked[1:]:
                    rect |= pymupdf.Rect(char["bbox"])
                hits.append(rect)
                start = text.find(key, start + len(key))
    return hits


def _squeeze(text: str) -> str:
    return "".join(char for char in text if not char.isspace())


def _not_found_message(replacements: tuple[tuple[str, str], ...], page_count: int) -> str:
    wanted = "、".join(old for old, _ in replacements if old)
    return (
        f"未在文档中找到需要改动的文字：{wanted}（已检索 {page_count} 页）。"
        "若文字是扫描图或跨行断开的短语，请改用 pdf_edit_text 的等长替换，"
        "或先确认该页是否包含可编辑文本层。"
    )


def _pymupdf():
    import pymupdf

    return pymupdf


def _is_cjk(text: str) -> bool:
    return any("\u2e80" <= char <= "\u9fff" or "\uf900" <= char <= "\ufaff" for char in text)


def _rgb(value: int) -> tuple[float, float, float]:
    return (
        ((value >> 16) & 0xFF) / 255,
        ((value >> 8) & 0xFF) / 255,
        (value & 0xFF) / 255,
    )


def _spans(page) -> list[dict]:
    return [
        span
        for block in page.get_text("dict")["blocks"]
        for line in block.get("lines", [])
        for span in line.get("spans", [])
        if span.get("text", "").strip()
    ]


def _span_at(spans: list[dict], rect) -> dict | None:
    best = None
    best_area = 0.0
    for span in spans:
        box = span.get("bbox")
        if not box:
            continue
        overlap_x = min(box[2], rect.x1) - max(box[0], rect.x0)
        overlap_y = min(box[3], rect.y1) - max(box[1], rect.y0)
        if overlap_x <= 0 or overlap_y <= 0:
            continue
        area = overlap_x * overlap_y
        if area > best_area:
            best, best_area = span, area
    return best


def _page_indexes(document, page: int | None) -> list[int]:
    if page is None:
        return list(range(document.page_count))
    if not 1 <= page <= document.page_count:
        raise InvalidOperationInputError(f"page 超出范围 1-{document.page_count}")
    return [page - 1]
