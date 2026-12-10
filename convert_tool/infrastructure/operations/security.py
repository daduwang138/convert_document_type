"""安全与表单操作：加解密、密文标记、自动脱敏、去水印、内容清除与表单填写。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .params import CleanupParams, EditTextParams, FormParams, PasswordParams

_pymupdf = load_pymupdf


def _is_cjk(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def _rgb(value: int) -> tuple[float, float, float]:
    """PyMuPDF 的颜色整数 → insert_text 需要的 0-1 RGB 元组。"""
    return (((value >> 16) & 255) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255)


def _span_at(spans: list[dict], rect) -> dict | None:
    """找到与检索矩形相交的文本 span，用于继承字号与颜色。"""
    for span in spans:
        bbox = span.get("bbox")
        if not bbox:
            continue
        if min(bbox[2], rect.x1) > max(bbox[0], rect.x0) and min(bbox[3], rect.y1) > max(
            bbox[1], rect.y0
        ):
            return span
    return None


def encrypt_pdf(sources: Sequence[Path], target: Path, opts: PasswordParams) -> None:
    """AES-256 加密。user_pw 必需，owner_pw 可选（默认同 user_pw）。"""
    user_pw = opts.user_pw
    if not user_pw:
        raise InvalidOperationInputError("加密需要 user_pw 参数")
    owner_pw = opts.owner_pw or user_pw
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        document.save(
            str(target),
            garbage=4,
            deflate=True,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=user_pw,
            owner_pw=owner_pw,
        )
    finally:
        document.close()


def decrypt_pdf(sources: Sequence[Path], target: Path, opts: PasswordParams) -> None:
    """用密码解锁并保存为无密码副本。password 必需。"""
    password = opts.password
    if not password:
        raise InvalidOperationInputError("解锁需要 password 参数")
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        if document.needs_pass and not document.authenticate(password):
            raise InvalidOperationInputError("密码错误，无法解锁该 PDF")
        document.save(str(target), garbage=4, deflate=True, encryption=pymupdf.PDF_ENCRYPT_NONE)
    finally:
        document.close()


def _remove_texts(sources: Sequence[Path], target: Path, needles: list[str], action: str) -> None:
    """从内容层彻底删除指定文本（文字水印与密文共用）。"""
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        hits = 0
        for page in document:
            page_hits = 0
            for needle in needles:
                for rect in page.search_for(needle):
                    page.add_redact_annot(rect)
                    page_hits += 1
            if page_hits:
                page.apply_redactions()
                hits += page_hits
        if not hits:
            raise InvalidOperationInputError(f"未在文档中找到待删除的文本（{action}）")
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def redact_pdf(sources: Sequence[Path], target: Path, opts: CleanupParams) -> None:
    """从内容层彻底删除指定文本。text=逗号分隔的敏感词列表。"""
    raw = opts.text
    needles = [item.strip() for item in raw.split(",") if item.strip()]
    if not needles:
        raise InvalidOperationInputError("标记密文需要 text 参数（逗号分隔多个词）")
    _remove_texts(sources, target, needles, "标记密文")


def remove_watermark(sources: Sequence[Path], target: Path, opts: CleanupParams) -> None:
    """删除水印，自动判定水印形态，无需用户指定。

    text 可选。给出时先按文本层强制删除指定文字；文本层没有这段文字
    （扫描件水印是图片，文字只存在于图像像素里）则自动回退到形态识别。
    自动识别：跨页重复的小图（扫描件角标）+ 跨页重复的旋转/大字号/浅灰色文本。
    """
    raw = opts.text
    needles = [item.strip() for item in raw.split(",") if item.strip()]
    text_missed = False
    if needles:
        try:
            _remove_texts(sources, target, needles, "去水印")
            return
        except InvalidOperationInputError:
            text_missed = True

    from convert_tool.infrastructure.operations.watermark_auto import remove_auto_watermarks

    min_pages = opts.min_pages
    text_count, image_count = remove_auto_watermarks(sources, target, min_pages)
    if not text_count and not image_count:
        if text_missed:
            raise InvalidOperationInputError(
                f"文本层没有 {raw!r}，也没识别出可自动处理的水印。"
                "扫描件的水印文字在图片里（需 OCR 才有文本层），可留空「水印文字」重试自动识别"
            )
        raise InvalidOperationInputError(
            "未检测到水印。若水印形态特殊，可在「水印文字」中填写水印文字后重试"
        )


def fill_pdf_form(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """填写 AcroForm 字段。fields JSON 在边界解析为字符串字典。"""
    values = FormParams.from_mapping(params).fields
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        matched = 0
        known: set[str] = set()
        for page in document:
            for widget in page.widgets():
                name = str(widget.field_name)
                known.add(name)
                if name in values:
                    widget.field_value = values[name]
                    widget.update()
                    matched += 1
        if not matched:
            raise InvalidOperationInputError(f"字段名不匹配，可用字段：{', '.join(sorted(known))}")
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def smart_redact(sources: Sequence[Path], target: Path, opts: CleanupParams) -> None:
    """自动脱敏：识别身份证/手机号/银行卡/邮箱并底层删除。

    types=逗号分隔的类型（留空=全部）。仅处理有文本层的页面；
    扫描件请先用 OCR 生成隐藏文本层再脱敏。
    """
    from .sensitive import find_sensitive, parse_types

    try:
        types = parse_types(opts.types)
    except ValueError as error:
        raise InvalidOperationInputError(str(error)) from error

    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        hits: dict[str, int] = {}
        for page in document:
            text = page.get_text("text")
            if not text.strip():
                continue
            page_hits = 0
            for kind, value in find_sensitive(text, types):
                for rect in page.search_for(value):
                    # 黑条填充：让"已脱敏"在视觉上可辨（默认白色会像空白）。
                    page.add_redact_annot(rect, fill=(0, 0, 0))
                    hits[kind] = hits.get(kind, 0) + 1
                    page_hits += 1
            if page_hits:
                page.apply_redactions()
        if not hits:
            raise InvalidOperationInputError(
                "未检测到可脱敏的敏感信息（若为扫描件，请先 OCR 生成文本层）"
            )
        document.set_metadata({**document.metadata, "producer": "convert_tool smart_redact"})
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def pdf_password(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """加密或移除密码。params: action=encrypt|decrypt, user_pw/owner_pw/password。"""
    opts = PasswordParams.from_mapping(params)
    if opts.action == "encrypt":
        encrypt_pdf(sources, target, opts)
        return
    if opts.action == "decrypt":
        decrypt_pdf(sources, target, opts)
        return
    raise InvalidOperationInputError("action 只能是 encrypt / decrypt")


def edit_pdf_text(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """查找并替换 PDF 文本层的文字，继承原字号与颜色。

    PDF 是绝对定位绘制流，没有 Word 的自动回流：新文本比原文长会向右溢出、
    比原文短会留白。因此定位为「近似等长替换」，长文本替换需用户自行校对。
    """
    opts = EditTextParams.from_mapping(params)
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        replaced = 0
        for page in document:
            spans = [
                span
                for block in page.get_text("dict")["blocks"]
                for line in block.get("lines", [])
                for span in line.get("spans", [])
                if span.get("text", "").strip()
            ]
            writes: list[tuple[float, float, str, float, int]] = []
            page_hits = 0
            for old, new in opts.replacements:
                for rect in page.search_for(old):
                    span = _span_at(spans, rect)
                    size = float(span["size"]) if span else 11.0
                    color = int(span["color"]) if span else 0
                    baseline_y = float(span["origin"][1]) if span else rect.y1
                    page.add_redact_annot(rect)
                    page_hits += 1
                    if new:
                        writes.append((rect.x0, baseline_y, new, size, color))
            if page_hits:
                page.apply_redactions()
                for x, y, text, size, color in writes:
                    page.insert_text(
                        (x, y),
                        text,
                        fontsize=size,
                        fontname="china-s" if _is_cjk(text) else "helv",
                        color=_rgb(color),
                    )
                replaced += page_hits
        if not replaced:
            raise InvalidOperationInputError("未在文档中找到待替换的文本")
        document.set_metadata({**document.metadata, "producer": "convert_tool edit_pdf_text"})
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def content_cleanup(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """清除内容。params: mode=watermark|text|sensitive。"""
    opts = CleanupParams.from_mapping(params)
    if opts.mode == "watermark":
        remove_watermark(sources, target, opts)
        return
    if opts.mode == "text":
        redact_pdf(sources, target, opts)
        return
    if opts.mode == "sensitive":
        smart_redact(sources, target, opts)
        return
    raise InvalidOperationInputError("mode 只能是 watermark / text / sensitive")
