from __future__ import annotations

import io
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError, InvalidOperationInputError
from convert_tool.infrastructure.converters.contracts import MAX_IMAGE_FRAMES
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

_pymupdf = load_pymupdf


def merge_pdfs(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    pymupdf = _pymupdf()
    merged = pymupdf.open()
    try:
        for path in sources:
            source = pymupdf.open(str(path))
            try:
                merged.insert_pdf(source)
            finally:
                source.close()
        merged.save(str(target), garbage=4, deflate=True)
    finally:
        merged.close()


def split_pdf(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for index in range(document.page_count):
                single = pymupdf.open()
                try:
                    single.insert_pdf(document, from_page=index, to_page=index)
                    archive.writestr(
                        f"page_{index + 1:03d}.pdf",
                        single.tobytes(garbage=4, deflate=True),
                    )
                finally:
                    single.close()
    finally:
        document.close()


def compress_pdf(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        document.save(str(target), garbage=4, deflate=True, clean=True)
    finally:
        document.close()


def images_to_pdf(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    from PIL import Image, ImageSequence

    frames: list[Image.Image] = []
    for path in sources:
        with Image.open(path) as image:
            frame_count = getattr(image, "n_frames", 1)
            if len(frames) + frame_count > MAX_IMAGE_FRAMES:
                raise ConversionError(f"合并图片总帧数超过 {MAX_IMAGE_FRAMES} 帧上限")
            for frame in ImageSequence.Iterator(image):
                frames.append(frame.convert("RGB"))
    if not frames:
        raise ConversionError("没有可导出的图片帧")
    frames[0].save(
        target,
        format="PDF",
        resolution=150.0,
        save_all=True,
        append_images=frames[1:],
    )


def _param(params: Mapping[str, str], name: str, default: str) -> str:
    return (params.get(name) or default).strip()


def _int_param(params: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = _param(params, name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise InvalidOperationInputError(f"{name} 必须是整数，收到 {raw!r}") from error
    if not low <= value <= high:
        raise InvalidOperationInputError(f"{name} 必须在 {low}–{high} 之间，收到 {value}")
    return value


def add_page_numbers(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """每页底部插入页码。params: position=bottom|top, start=起始页码。"""
    position = _param(params, "position", "bottom")
    if position not in ("bottom", "top"):
        raise InvalidOperationInputError("position 只能是 bottom 或 top")
    start = _int_param(params, "start", 1, 0, 99999)
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for index, page in enumerate(document):
            rect = page.rect
            y = rect.height - 24 if position == "bottom" else 20
            page.insert_text((rect.width / 2 - 10, y), str(start + index), fontsize=11)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def rotate_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """旋转全部页面。params: angle=90|180|270。"""
    angle = _int_param(params, "angle", 90, 1, 359)
    if angle % 90 != 0:
        raise InvalidOperationInputError("angle 必须是 90 的倍数")
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for page in document:
            page.set_rotation((page.rotation + angle) % 360)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def crop_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """按比例裁剪每页四周。params: left/right/top/bottom=裁掉百分比(0-40)。"""
    edges = {
        name: _int_param(params, name, 0, 0, 40) for name in ("left", "right", "top", "bottom")
    }
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for page in document:
            rect = page.rect
            clip = pymupdf.Rect(
                rect.x0 + rect.width * edges["left"] / 100,
                rect.y0 + rect.height * edges["top"] / 100,
                rect.x1 - rect.width * edges["right"] / 100,
                rect.y1 - rect.height * edges["bottom"] / 100,
            )
            page.set_cropbox(clip)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def encrypt_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """AES-256 加密。params: user_pw=必需, owner_pw=可选（默认同 user_pw）。"""
    user_pw = params.get("user_pw") or ""
    if not user_pw:
        raise InvalidOperationInputError("加密需要 user_pw 参数")
    owner_pw = params.get("owner_pw") or user_pw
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


def decrypt_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """用密码解锁并保存为无密码副本。params: password=必需。"""
    password = params.get("password") or ""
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


def redact_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """从内容层彻底删除指定文本。params: text=逗号分隔的敏感词列表。"""
    raw = params.get("text") or ""
    needles = [item.strip() for item in raw.split(",") if item.strip()]
    if not needles:
        raise InvalidOperationInputError("标记密文需要 text 参数（逗号分隔多个词）")
    _remove_texts(sources, target, needles, "标记密文")


def remove_watermark(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """删除水印，自动判定水印形态，无需用户指定。

    params: text 可选。给出时先按文本层强制删除指定文字；文本层没有这段文字
    （扫描件水印是图片，文字只存在于图像像素里）则自动回退到形态识别。
    自动识别：跨页重复的小图（扫描件角标）+ 跨页重复的旋转/大字号/浅灰色文本。
    """
    raw = params.get("text") or ""
    needles = [item.strip() for item in raw.split(",") if item.strip()]
    text_missed = False
    if needles:
        try:
            _remove_texts(sources, target, needles, "去水印")
            return
        except InvalidOperationInputError:
            text_missed = True

    from convert_tool.infrastructure.operations.watermark_auto import remove_auto_watermarks

    min_pages = _int_param(params, "min_pages", 2, 2, 100) if params.get("min_pages") else None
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
    """填写 AcroForm 字段。params: fields=JSON 对象（字段名 → 值）。"""
    import json

    raw = params.get("fields") or ""
    if not raw.strip():
        raise InvalidOperationInputError("填写表单需要 fields 参数（JSON 对象）")
    try:
        values = {str(key): str(value) for key, value in json.loads(raw).items()}
    except ValueError as error:
        raise InvalidOperationInputError(f"fields 不是合法 JSON: {error}") from error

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


def optimize_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """精细压缩：清理冗余 + 按档位重采样内嵌图片。params: level=low|medium|high。"""
    level = _param(params, "level", "medium")
    image_params = {
        "low": {"dpi_threshold": 300, "dpi_target": 150, "quality": 85},
        "medium": {"dpi_threshold": 200, "dpi_target": 110, "quality": 70},
        "high": {"dpi_threshold": 150, "dpi_target": 96, "quality": 55},
    }
    if level not in image_params:
        raise InvalidOperationInputError("level 只能是 low / medium / high")
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        document.rewrite_images(**image_params[level])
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


def enhance_scan(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """扫描件增强：灰度 → 自动对比度 → 二值化，输出更清晰的 PDF。

    params: threshold=二值化阈值(0 表示不二值化，仅增强对比度)。
    """
    from PIL import Image, ImageOps

    threshold = _int_param(params, "threshold", 180, 0, 255)
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        if document.page_count == 0:
            raise InvalidOperationInputError("PDF 中没有可增强的页面")
        images: list[Image.Image] = []
        for index in range(document.page_count):
            pixmap = document[index].get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
            with Image.open(io.BytesIO(pixmap.tobytes("png"))) as raw:
                gray = ImageOps.autocontrast(raw.convert("L"), cutoff=1)
                if threshold:
                    gray = gray.point(lambda value: 255 if value > threshold else 0, mode="L")
                images.append(gray.convert("RGB"))
    finally:
        document.close()
    images[0].save(
        target,
        format="PDF",
        resolution=200.0,
        save_all=True,
        append_images=images[1:],
    )


def pdf_to_pdfa(
    sources: Sequence[Path],
    target: Path,
    params: Mapping[str, str],
    runner,
) -> None:
    """转换为 PDF/A-2 归档格式（依赖 Ghostscript）。"""
    if not runner.available:
        raise InvalidOperationInputError("需要安装 Ghostscript（gswin64c / gs）才能导出 PDF/A")
    runner.to_pdfa(sources[0], target)


def _parse_page_selection(expression: str, total: int) -> list[int]:
    """解析 1-based 页码表达式（如 1-3,5 / 2- / -3），返回 0-based 有序去重列表。"""
    if not expression.strip():
        raise InvalidOperationInputError("需要 pages 参数，例如 1-3,5")
    if total <= 0:
        raise InvalidOperationInputError("PDF 中没有可编辑的页面")
    selected: list[int] = []
    for chunk in expression.split(","):
        item = chunk.strip()
        if not item:
            continue
        if "-" in item:
            left, _, right = item.partition("-")
            start = int(left) if left.strip() else 1
            end = int(right) if right.strip() else total
        else:
            start = end = int(item)
        if start < 1 or end > total or start > end:
            raise InvalidOperationInputError(f"页码 {item} 超出范围 1-{total} 或起止颠倒")
        selected.extend(range(start - 1, end))
    if not selected:
        raise InvalidOperationInputError("pages 未选中任何页面")
    deduped: list[int] = []
    for index in selected:
        if index not in deduped:
            deduped.append(index)
    return deduped


def smart_redact(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """自动脱敏：识别身份证/手机号/银行卡/邮箱并底层删除。

    params: types=逗号分隔的类型（留空=全部）。仅处理有文本层的页面；
    扫描件请先用 OCR 生成隐藏文本层再脱敏。
    """
    from .sensitive import find_sensitive, parse_types

    try:
        types = parse_types(params.get("types") or "")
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


def edit_pages(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """页面管理：删除 / 提取 / 重排。params: action=delete|extract|reorder, pages=页码表达式。"""
    action = _param(params, "action", "")
    if action not in ("delete", "extract", "reorder"):
        raise InvalidOperationInputError("action 只能是 delete / extract / reorder")
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        total = document.page_count
        selected = _parse_page_selection(_param(params, "pages", ""), total)
        if action == "delete":
            removed = set(selected)
            keep = [index for index in range(total) if index not in removed]
            if not keep:
                raise InvalidOperationInputError("不能删除全部页面")
        elif action == "extract":
            keep = sorted(selected)
        else:
            if len(selected) != total or set(selected) != set(range(total)):
                raise InvalidOperationInputError(
                    f"重排需要给出 1-{total} 的全部页面各一次，收到 {len(selected)} 个"
                )
            keep = selected
        document.select(keep)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def extract_fields(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """按领域模板抽取字段，输出结构稳定的 JSON。params: template=invoice|contract|resume。"""
    import json

    from .extraction import extract, parse_template

    try:
        template = parse_template(params.get("template") or "")
    except ValueError as error:
        raise InvalidOperationInputError(str(error)) from error

    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        if document.page_count == 0:
            raise InvalidOperationInputError("PDF 中没有可抽取的页面")
        text = "\n".join(page.get_text("text") for page in document)
    finally:
        document.close()
    if not text.strip():
        raise InvalidOperationInputError(
            "该 PDF 没有文本层（疑似扫描件），请先 OCR 生成文本层后再抽取"
        )

    values = extract(text, template)
    if not values:
        raise InvalidOperationInputError(
            f"未按「{template.label}」模板提取到任何字段，请确认模板与文档类型匹配"
        )
    expected = [rule.name for rule in template.fields]
    payload = {
        "template": template.key,
        "template_label": template.label,
        "source": sources[0].name,
        "fields": values,
        "missing": [name for name in expected if name not in values],
        "coverage": f"{len(values)}/{len(expected)}",
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def invoice_ledger(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """批量发票 → Excel 台账（每行一张发票，金额列带合计公式）。"""
    from .ledger import build_ledger

    build_ledger(sources, target)


def classify_archive(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """按领域模板命中数分类并打包 ZIP。params: min_fields=判定阈值（默认 2）。"""
    from .classify import build_archive

    min_fields = _int_param(params, "min_fields", 2, 1, 10)
    build_archive(sources, target, min_fields)


def compare_quality(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """对比原文件与转换结果的质量：页面完整性、文本召回率、逐页渲染相似度。

    params: dpi=渲染倍率（默认 1.0，越大越准但越慢）。
    """
    import io

    from PIL import Image, ImageChops, ImageStat

    if len(sources) != 2:
        raise InvalidOperationInputError("质量对比需要恰好 2 个文件（原文、转换结果）")
    zoom = _int_param(params, "dpi", 1, 1, 3)
    pymupdf = _pymupdf()

    def load(path: Path) -> tuple[list[str], list[bytes]]:
        document = pymupdf.open(str(path))
        try:
            if document.page_count == 0:
                raise InvalidOperationInputError(f"{path.name} 没有可对比的页面")
            matrix = pymupdf.Matrix(zoom, zoom)
            texts = [page.get_text("text") for page in document]
            pixmaps = [
                page.get_pixmap(matrix=matrix, alpha=False).tobytes("png") for page in document
            ]
            return texts, pixmaps
        finally:
            document.close()

    def trigrams(text: str) -> set[str]:
        clean = "".join(text.split())
        if len(clean) < 3:
            return {clean} if clean else set()
        return {clean[index : index + 3] for index in range(len(clean) - 2)}

    def render_similarity(left: bytes, right: bytes) -> float:
        with Image.open(io.BytesIO(left)) as first, Image.open(io.BytesIO(right)) as second:
            base = first.convert("L")
            other = second.convert("L").resize(base.size)
            mean = ImageStat.Stat(ImageChops.difference(base, other)).mean[0]
            return max(0.0, 1.0 - mean / 255.0)

    original_texts, original_pix = load(sources[0])
    result_texts, result_pix = load(sources[1])
    total = max(len(original_texts), len(result_texts))

    original_grams = trigrams("".join(original_texts))
    result_grams = trigrams("".join(result_texts))
    recall = len(original_grams & result_grams) / len(original_grams) if original_grams else 1.0

    rows: list[str] = []
    page_scores: list[float] = []
    empty_pages: list[int] = []
    for index in range(total):
        left_text = original_texts[index] if index < len(original_texts) else ""
        right_text = result_texts[index] if index < len(result_texts) else ""
        page_original = trigrams(left_text)
        page_recall = (
            len(page_original & trigrams(right_text)) / len(page_original) if page_original else 1.0
        )
        if left_text.strip() and not right_text.strip():
            empty_pages.append(index + 1)
        if index < len(original_pix) and index < len(result_pix):
            score = render_similarity(original_pix[index], result_pix[index])
            page_scores.append(score)
            rows.append(f"| {index + 1} | {page_recall:.1%} | {score:.1%} |")
        else:
            rows.append(f"| {index + 1} | {page_recall:.1%} | — |")

    average_render = sum(page_scores) / len(page_scores) if page_scores else 0.0
    missing_chars = sum(result_texts[i].count("\ufffd") for i in range(len(result_texts)))
    report = [
        "# 转换质量报告",
        "",
        f"- 原文：`{sources[0].name}`（{len(original_texts)} 页）",
        f"- 结果：`{sources[1].name}`（{len(result_texts)} 页）",
        "",
        "## 总览",
        "",
        "| 指标 | 数值 | 判定 |",
        "|---|---|---|",
        (
            f"| 页面完整性 | {len(result_texts)} / {len(original_texts)} | "
            f"{'✅ 完整' if len(result_texts) >= len(original_texts) else '⚠️ 缺页'} |"
        ),
        f"| 文本召回率 | {recall:.1%} | {_grade(recall, 0.95, 0.8)} |",
        f"| 平均渲染相似度 | {average_render:.1%} | {_grade(average_render, 0.9, 0.7)} |",
        (
            f"| 疑似丢字（U+FFFD） | {missing_chars} 处 | "
            f"{'✅ 无' if missing_chars == 0 else '⚠️ 字体缺失'} |"
        ),
        (
            f"| 内容丢失页 | {len(empty_pages)} 页 | "
            f"{'✅ 无' if not empty_pages else '⚠️ 第 ' + ', '.join(str(p) for p in empty_pages) + ' 页'}"
        ),
        "",
        "## 逐页指标",
        "",
        "| 页 | 文本召回 | 渲染相似度 |",
        "|---|---|---|",
        *rows,
        "",
        "> 渲染相似度按灰度像素平均差换算（100% = 完全一致）。文字重排但内容正确的文档，"
        "该项会明显低于文本召回率，属正常现象；判断转换是否可用以文本召回率为主。",
    ]
    target.write_text("\n".join(report), encoding="utf-8")


def _grade(value: float, good: float, fair: float) -> str:
    if value >= good:
        return "✅ 优秀"
    if value >= fair:
        return "⚠️ 可接受"
    return "❌ 偏差较大"


def compare_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """逐页文本比较，生成 Markdown 差异报告。params: context_lines=上下文行数。"""
    import difflib

    if len(sources) != 2:
        raise InvalidOperationInputError("比较 PDF 需要恰好 2 个文件")
    context = _int_param(params, "context_lines", 3, 0, 20)
    pymupdf = _pymupdf()

    def page_texts(path: Path) -> list[str]:
        document = pymupdf.open(str(path))
        try:
            if document.page_count == 0:
                raise InvalidOperationInputError(f"{path.name} 没有可比较的页面")
            return [page.get_text("text") for page in document]
        finally:
            document.close()

    left_pages = page_texts(sources[0])
    right_pages = page_texts(sources[1])
    total = max(len(left_pages), len(right_pages))
    report = [
        "# PDF 比较报告",
        "",
        f"- 文件 A：`{sources[0].name}`（{len(left_pages)} 页）",
        f"- 文件 B：`{sources[1].name}`（{len(right_pages)} 页）",
        f"- 页数差异：{len(right_pages) - len(left_pages):+d}",
        "",
    ]
    changed_pages = 0
    for index in range(total):
        left = left_pages[index].splitlines() if index < len(left_pages) else []
        right = right_pages[index].splitlines() if index < len(right_pages) else []
        if left == right:
            continue
        changed_pages += 1
        diff = difflib.unified_diff(
            left,
            right,
            fromfile=f"A 第 {index + 1} 页",
            tofile=f"B 第 {index + 1} 页",
            lineterm="",
            n=context,
        )
        report.append(f"## 第 {index + 1} 页")
        report.append("")
        report.append("```diff")
        report.extend(diff)
        report.append("```")
        report.append("")
    if changed_pages == 0:
        report.append("两个 PDF 的文本内容完全一致。")
    else:
        report.insert(4, f"- 有差异的页数：{changed_pages} / {total}")
    target.write_text("\n".join(report), encoding="utf-8")


def add_watermark(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """每页叠加文字水印。params: text=水印文字, opacity=透明度百分比。"""
    text = _param(params, "text", "")
    if not text:
        raise InvalidOperationInputError("water mark 需要 text 参数")
    opacity = _int_param(params, "opacity", 15, 1, 100)
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for page in document:
            rect = page.rect
            fontsize = max(12.0, min(rect.width, rect.height) / 8)
            pivot = pymupdf.Point(rect.width / 2, rect.height / 2)
            morph = (pivot, pymupdf.Matrix(1, 1).prerotate(-45))
            # 内置字体不含 CJK，中文水印改用 pymupdf 自带的简体中文基字体。
            fontname = "china-s" if any(ord(char) > 127 for char in text) else "helv"
            page.insert_text(
                (rect.width * 0.1, rect.height / 2),
                text,
                fontsize=fontsize,
                fontname=fontname,
                morph=morph,
                fill_opacity=opacity / 100,
                color=(0.6, 0.6, 0.6),
                overlay=True,
            )
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


# ---------------------------------------------------------------------------
# 复合操作：把同类能力收进一个入口，用 action / mode 分流到具体实现。
# 这样界面上的操作数量与「用户想做的事」对齐，而不是与实现函数对齐。
# ---------------------------------------------------------------------------


def manage_pages(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """页面管理。params: action=merge|delete|extract|reorder, pages=页码表达式。"""
    action = _param(params, "action", "merge")
    if action == "merge":
        merge_pdfs(sources, target, params)
        return
    if action not in ("delete", "extract", "reorder"):
        raise InvalidOperationInputError("action 只能是 merge / delete / extract / reorder")
    if len(sources) > 1:
        raise InvalidOperationInputError(
            f"页面{action}一次只能处理 1 个文件，当前 {len(sources)} 个"
        )
    edit_pages(sources, target, params)


def pdf_optimize(sources: Sequence[Path], target: Path, params: Mapping[str, str], runner) -> None:
    """压缩与优化。params: mode=basic|strong|pdfa|enhance。"""
    mode = _param(params, "mode", "basic")
    if mode == "basic":
        compress_pdf(sources, target, params)
        return
    if mode == "strong":
        optimize_pdf(sources, target, params)
        return
    if mode == "pdfa":
        pdf_to_pdfa(sources, target, params, runner)
        return
    if mode == "enhance":
        enhance_scan(sources, target, params)
        return
    raise InvalidOperationInputError("mode 只能是 basic / strong / pdfa / enhance")


def pdf_password(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """加密或移除密码。params: action=encrypt|decrypt, user_pw/owner_pw/password。"""
    action = _param(params, "action", "encrypt")
    if action == "encrypt":
        encrypt_pdf(sources, target, params)
        return
    if action == "decrypt":
        decrypt_pdf(sources, target, params)
        return
    raise InvalidOperationInputError("action 只能是 encrypt / decrypt")


def content_cleanup(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """清除内容。params: mode=watermark|text|sensitive。"""
    mode = _param(params, "mode", "watermark")
    if mode == "watermark":
        remove_watermark(sources, target, params)
        return
    if mode == "text":
        redact_pdf(sources, target, params)
        return
    if mode == "sensitive":
        smart_redact(sources, target, params)
        return
    raise InvalidOperationInputError("mode 只能是 watermark / text / sensitive")


def pdf_compare(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """比较或评分。params: mode=diff|score。"""
    mode = _param(params, "mode", "diff")
    if mode == "diff":
        compare_pdf(sources, target, params)
        return
    if mode == "score":
        compare_quality(sources, target, params)
        return
    raise InvalidOperationInputError("mode 只能是 diff / score")
