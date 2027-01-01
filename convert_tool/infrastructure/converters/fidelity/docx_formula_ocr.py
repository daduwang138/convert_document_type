"""公式 OCR 兜底还原：裁剪渲染 PDF 公式区域，经公式识别模型回写 OMML。

从 ``docx_layout_fidelity`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from ..docx_session import commit_docx, load_docx
from ..source_cache import active_cache_for
from .docx_formula_text import (
    _all_document_paragraphs,
    _bigram_coverage,
    _bigrams,
    _formula_signature,
    _looks_like_prose,
    _rewrite_paragraph_with_formulas,
    _visible_omml_text,
)

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


# pix2tex 是 350MB 级深度学习模型：只对「PDF 文本层公式行 ↔ DOCX 段落」签名
# 完全一致、且启发式未命中的段落兜底，每次转换最多 OCR 这么多个公式。
_FORMULA_OCR_LIMIT = 300


_FORMULA_OCR_MIN_SIGNATURE = 4


_FORMULA_OCR_COVERAGE = 0.6


_FORMULA_OCR_ZOOM = 3.0


_FORMULA_OCR_PADDING = 3.0


_M_OMATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath"


_FORMULA_OCR_COMMAND = re.compile(r"\\([A-Za-z]+)")


_SOURCE_ARROWS = ("←", "→", "↔", "⇒", "⇐", "⟶", "⟵", "↦")


_FORMULA_OCR_MAX_GROWTH = 3


_FORMULA_OCR_MAX_EXTRA_CHARS = 12


def _normalize_recognized_latex(latex: str, source_text: str) -> str:
    """修正 pix2tex 在窄裁剪里把负号识别成 `\\leftarrow` 的高频错读。

    仅当源文本含负号且不含箭头时替换；源文本本身有箭头就保持识别结果。
    """
    if "\\leftarrow" not in latex:
        return latex
    has_source_arrow = any(token in source_text for token in _SOURCE_ARROWS)
    has_source_minus = "−" in source_text or "-" in source_text
    if has_source_minus and not has_source_arrow:
        return latex.replace("\\leftarrow", "-")
    return latex


def _ocr_latex_acceptable(latex: str, source_signature: str) -> bool:
    """OCR 结果的保守校验：命令白名单 + 可见文本覆盖率 + 长度膨胀上限。"""
    from ..omml import SUPPORTED_LATEX_COMMANDS, latex_to_omml

    commands = set(_FORMULA_OCR_COMMAND.findall(latex))
    if not commands <= SUPPORTED_LATEX_COMMANDS:
        return False
    if len(latex) > max(len(source_signature) * 8, len(source_signature) + 48):
        return False
    try:
        omath = latex_to_omml(latex)
    except (ValueError, TypeError):
        return False
    visible_signature = _formula_signature(_visible_omml_text(omath))
    if not visible_signature:
        return False
    # 识别结果明显比源文本长（重复符号 / 乱码循环）时拒绝。
    growth_limit = max(
        len(source_signature) * _FORMULA_OCR_MAX_GROWTH,
        len(source_signature) + _FORMULA_OCR_MAX_EXTRA_CHARS,
    )
    if len(visible_signature) > growth_limit:
        return False
    return _bigram_coverage(source_signature, _bigrams(visible_signature)) >= _FORMULA_OCR_COVERAGE


def _pdf_formula_lines(source_pdf: Path) -> list[dict]:
    """按文档顺序取源 PDF 文本层的公式行（页号 / 行框 / 原文 / 去空白文本 / 签名）。"""
    from convert_tool.infrastructure.analysis.formula import is_formula_line, math_font_ratio
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    cache = active_cache_for(source_pdf)
    if cache is not None:
        page_blocks = [cache.page_dict(index)["blocks"] for index in range(cache.page_count)]
    else:
        document = load_pymupdf().open(str(source_pdf))
        try:
            page_blocks = [page.get_text("dict")["blocks"] for page in document]
        finally:
            document.close()

    entries: list[dict] = []
    for page_index, blocks in enumerate(page_blocks):
        for block in blocks:
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                spans = line.get("spans", [])
                text = "".join(str(span.get("text", "")) for span in spans).strip()
                if not is_formula_line(text, math_font_ratio(spans)):
                    continue
                if _looks_like_prose(text):
                    continue  # 正文行里夹一个 ∂ 之类会被 looks_like_formula 命中，不送 OCR
                signature = _formula_signature(text)
                if len(signature) < _FORMULA_OCR_MIN_SIGNATURE:
                    continue
                entries.append(
                    {
                        "page": page_index,
                        "bbox": tuple(line["bbox"]),
                        "text": text,
                        "compact": "".join(text.split()),
                        "signature": signature,
                    }
                )
    return entries


def _render_formula_crop(pdf_document, page_index: int, bbox) -> bytes:
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    page = pdf_document[page_index]
    rect = pymupdf.Rect(*bbox)
    rect = pymupdf.Rect(
        rect.x0 - _FORMULA_OCR_PADDING,
        rect.y0 - _FORMULA_OCR_PADDING,
        rect.x1 + _FORMULA_OCR_PADDING,
        rect.y1 + _FORMULA_OCR_PADDING,
    )
    rect &= page.rect
    if rect.is_empty or rect.width < 2 or rect.height < 2:
        return b""
    zoom = pymupdf.Matrix(_FORMULA_OCR_ZOOM, _FORMULA_OCR_ZOOM)
    return page.get_pixmap(matrix=zoom, clip=rect).tobytes("png")


def _text_layer_formula_latex(entry: dict) -> str | None:
    """文本层完整保留的公式行直接用启发式转 LaTeX，不调用公式模型。

    仅当转换结果的可见 ASCII 字母数字与源签名**完全一致**且通过 OCR 同款校验时
    采用；任何字符丢失或命令不受支持都退回模型识别。
    """
    from convert_tool.infrastructure.analysis.formula import to_latex

    from ..omml import latex_to_omml, sanitize_latex

    raw_latex = to_latex(entry["text"])
    if not raw_latex:
        return None
    latex = sanitize_latex(_normalize_recognized_latex(raw_latex, entry["text"]))
    if not latex or not _ocr_latex_acceptable(latex, entry["signature"]):
        return None
    try:
        visible = _formula_signature(_visible_omml_text(latex_to_omml(latex)))
    except (ValueError, TypeError):
        return None
    if visible != entry["signature"]:
        return None
    return latex


def _ocr_entry_latex(pdf_document, recognizer, entry: dict) -> str | None:
    """优先文本层启发式，失败再渲染公式行框 → OCR → 归一/清理/校验。"""
    from ..omml import sanitize_latex

    deterministic = _text_layer_formula_latex(entry)
    if deterministic is not None:
        return deterministic
    png = _render_formula_crop(pdf_document, entry["page"], entry["bbox"])
    if not png:
        return None
    try:
        # 源文本只作为识别后端的长度上界提示（pix2tex 用它限制解码步数，避免
        # 畸变行陷入重复输出）；识别本身仍只看裁剪图。
        raw_latex = recognizer.recognize(text=entry["text"], image=png)
    except Exception:
        return None
    if not raw_latex:
        return None
    latex = sanitize_latex(_normalize_recognized_latex(raw_latex, entry["text"]))
    if not latex or not _ocr_latex_acceptable(latex, entry["signature"]):
        return None
    return latex


_INLINE_MIN_COMPACT = 6


def _compact_offsets(text: str) -> tuple[str, list[int]]:
    """去掉所有空白；`offsets[i]` 是 compact 第 i 个字符在原文里的下标。"""
    chars: list[str] = []
    offsets: list[int] = []
    for index, char in enumerate(text):
        if char.isspace():
            continue
        chars.append(char)
        offsets.append(index)
    return "".join(chars), offsets


def _inline_formula_spans(text: str, ordered_entries: list[dict]) -> list[tuple[int, int, dict]]:
    """找出段落文本里与 PDF 公式行去空白文本完全一致、互不重叠的区间。

    pdf2docx 会把同一行的「正文 + 公式」并成一段，还会吞掉中间空格；按「去空白后
    完全一致」的长行优先匹配，能安全定位公式片段而不动周围正文。
    """
    compact, offsets = _compact_offsets(text)
    if len(compact) < _INLINE_MIN_COMPACT:
        return []
    occupied = [False] * len(compact)
    spans: list[tuple[int, int, dict]] = []
    for entry in ordered_entries:
        needle = entry["compact"]
        if len(needle) < _INLINE_MIN_COMPACT:
            continue
        start = compact.find(needle)
        while start != -1:
            end = start + len(needle)
            if not any(occupied[start:end]):
                for index in range(start, end):
                    occupied[index] = True
                spans.append((offsets[start], offsets[end - 1] + 1, entry))
                break
            start = compact.find(needle, start + 1)
    spans.sort(key=lambda span: span[0])
    return spans


class _TextLayerOnlyRecognizer:
    """``allow_model=False`` 时占位：可用但不识别，只让文本层确定性路径生效。"""

    name = "text-layer-only"
    priority = 99
    available = True

    def recognize(self, text: str = "", image: bytes | None = None) -> str:
        return ""


def restore_formulas_ocr(
    docx_path: Path | DocumentObject,
    source_pdf: Path,
    recognizer=None,
    *,
    allow_model: bool = True,
) -> int:
    """用 pix2tex 识别 PDF 公式行的裁剪图，把文本层失真的公式替换为 OMML。

    两阶段，都以「和源 PDF 公式行严格对得上」为前提：
    1. 整段公式：段落签名（ASCII 字母数字小写）与公式行**完全一致**时整段替换；
    2. 段内公式：pdf2docx 把「正文 + 公式」并成一段时，按去空白文本完全一致的
       公式行定位片段，只替换公式片段、保留周围正文为普通 run（正文不再被整段
       变成斜体公式字）。

    识别结果做命令白名单 / 可见文本覆盖率 / 长度膨胀校验，不过就保留原文；
    pix2tex 不可用直接返回 0；单文档最多 OCR `_FORMULA_OCR_LIMIT` 次。
    """
    from collections import deque

    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    from convert_tool.infrastructure.analysis.recognizers import InProcessPix2TexRecognizer
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    from ..omml import latex_to_omml

    if recognizer is None:
        recognizer = InProcessPix2TexRecognizer() if allow_model else _TextLayerOnlyRecognizer()
    try:
        if not recognizer.available:
            return 0
    except Exception:  # 可选后端探测失败按不可用处理
        return 0

    document, owned = load_docx(docx_path)
    paragraphs = [
        paragraph
        for paragraph in _all_document_paragraphs(document)
        if paragraph._p.find(_M_OMATH) is None and paragraph.text.strip()
    ]
    if not paragraphs:
        return 0

    entries = _pdf_formula_lines(Path(source_pdf))
    if not entries:
        return 0

    pending: dict[str, list] = {}
    for paragraph in paragraphs:
        signature = _formula_signature(paragraph.text.strip())
        if len(signature) < _FORMULA_OCR_MIN_SIGNATURE:
            continue
        pending.setdefault(signature, []).append(paragraph)
    queues: dict[str, deque[dict]] = {}
    for entry in entries:
        if entry["signature"] in pending:
            queues.setdefault(entry["signature"], deque()).append(entry)

    converted = 0
    calls = 0
    cache: dict[tuple[str, str], str | None] = {}
    replaced_ids: set[int] = set()
    pdf_document = load_pymupdf().open(str(source_pdf))

    def recognize_entry(entry: dict) -> str | None:
        """同一公式行（签名 + 去空白原文）只识别一次，重复行复用结果。"""
        nonlocal calls
        key = (entry["signature"], entry["compact"])
        if key in cache:
            return cache[key]
        deterministic = _text_layer_formula_latex(entry)
        if deterministic is not None:
            cache[key] = deterministic
            return deterministic
        calls += 1
        latex = _ocr_entry_latex(pdf_document, recognizer, entry)
        cache[key] = latex
        return latex

    try:
        # 阶段一：签名完全一致的独立公式段，整段替换。
        for signature, targets in pending.items():
            queue = queues.get(signature)
            while queue and targets and calls < _FORMULA_OCR_LIMIT:
                paragraph = targets.pop(0)
                entry = queue.popleft()
                latex = recognize_entry(entry)
                if latex is None:
                    continue
                element = paragraph._p
                for child in list(element):
                    if child.tag != f"{_W}pPr":
                        element.remove(child)
                element.append(latex_to_omml(latex))
                replaced_ids.add(id(element))
                converted += 1

        # 阶段二：段落内嵌的公式片段，只替换完全对得上的片段。
        if calls < _FORMULA_OCR_LIMIT:
            ordered = sorted(entries, key=lambda entry: len(entry["compact"]), reverse=True)
            for paragraph in paragraphs:
                if calls >= _FORMULA_OCR_LIMIT:
                    break
                if id(paragraph._p) in replaced_ids:
                    continue
                spans = _inline_formula_spans(paragraph.text, ordered)
                if not spans:
                    continue
                replacements: list[tuple[int, int, str]] = []
                for start, end, entry in spans:
                    line_key = (entry["signature"], entry["compact"])
                    if line_key not in cache and calls >= _FORMULA_OCR_LIMIT:
                        break
                    latex = recognize_entry(entry)
                    if latex is None:
                        continue
                    replacements.append((start, end, latex))
                if replacements:
                    _rewrite_paragraph_with_formulas(paragraph, replacements)
                    converted += len(replacements)
    finally:
        pdf_document.close()

    if converted:
        commit_docx(document, docx_path, owned=owned)
    return converted
