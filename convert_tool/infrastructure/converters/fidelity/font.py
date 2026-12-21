"""字体保真 pass：把源 PDF 的字体/字号/颜色应用到 DOCX run。

匹配策略保守，避免误伤：
* 只处理「整段文字能在 PDF 文本行里找到」的段落；
* 段内每个 run 的文字还要能唯一对应一个 PDF span；
* 同名但样式冲突的 span 视为歧义，直接跳过。

坐标重建引擎生成的 run 本来就带正确样式，这里会识别为「已匹配」而不写入，
所以同一条 pass 对两引擎都安全。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from ..pdf_font_map import map_font
from ..source_cache import active_cache_for

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 已经落成 Word 通用字体的名字不再二次映射：map_font 对未知名字会兜底到 Arial，
# 固定版式引擎可能显式写过 Segoe UI Symbol 这类符号字体，不能被改掉。
_KEEP_FONTS = frozenset(
    {
        "Times New Roman",
        "Arial",
        "Arial Narrow",
        "Courier New",
        "Cambria",
        "Cambria Math",
        "Calibri",
        "Candara",
        "Consolas",
        "DengXian",
        "FangSong",
        "Garamond",
        "Georgia",
        "KaiTi",
        "Microsoft YaHei",
        "NSimSun",
        "Palatino Linotype",
        "Book Antiqua",
        "Segoe UI",
        "Segoe UI Symbol",
        "SimHei",
        "SimSun",
        "Tahoma",
        "Trebuchet MS",
        "Verdana",
    }
)


def _remap_font_name(name: str) -> str:
    if not name or name in _KEEP_FONTS:
        return name
    return map_font(name)


@dataclass(frozen=True)
class _Style:
    font: str
    size: float
    color: int
    bold: bool


def _norm(text: str) -> str:
    return "".join(text.split())


def _unique_styles(styles: list[_Style]) -> _Style | None:
    first = styles[0]
    for other in styles[1:]:
        if other != first:
            return None
    return first


def _pdf_styles(source_pdf: Path) -> tuple[dict[str, _Style], set[str]]:
    """返回 (规范化的 span 文本 → 样式, 规范化整行文本集合)。"""
    spans: dict[str, list[_Style]] = {}
    lines: set[str] = set()
    cache = active_cache_for(source_pdf)
    if cache is not None:
        page_blocks = [cache.page_dict(index)["blocks"] for index in range(cache.page_count)]
    else:
        pymupdf = load_pymupdf()
        document = pymupdf.open(str(source_pdf))
        try:
            page_blocks = [page.get_text("dict")["blocks"] for page in document]
        finally:
            document.close()
    for blocks in page_blocks:
        for block in blocks:
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                line_text = "".join(span.get("text", "") for span in line.get("spans", []))
                if _norm(line_text):
                    lines.add(_norm(line_text))
                for span in line.get("spans", []):
                    text = span.get("text", "")
                    key = _norm(text)
                    if len(key) < 2:
                        continue
                    style = _Style(
                        font=_remap_font_name(str(span.get("font", ""))),
                        size=float(span.get("size", 10.0)),
                        color=int(span.get("color", 0)) & 0xFFFFFF,
                        bold=bool(int(span.get("flags", 0)) & 16),
                    )
                    spans.setdefault(key, []).append(style)
    resolved: dict[str, _Style] = {}
    for key, styles in spans.items():
        unique = _unique_styles(styles)
        if unique is not None:
            resolved[key] = unique
    return resolved, lines


def _run_style(run) -> _Style | None:
    from docx.oxml.ns import qn

    rpr = run.find(qn("w:rPr"))
    if rpr is None:
        return None
    fonts = rpr.find(qn("w:rFonts"))
    size = rpr.find(qn("w:sz"))
    color = rpr.find(qn("w:color"))
    if fonts is None or size is None:
        return None
    try:
        size_pt = int(size.get(qn("w:val"))) / 2
    except (TypeError, ValueError):
        return None
    return _Style(
        font=str(fonts.get(qn("w:eastAsia")) or fonts.get(qn("w:ascii")) or ""),
        size=size_pt,
        color=int(str(color.get(qn("w:val")) or "000000"), 16) if color is not None else 0,
        bold=rpr.find(qn("w:b")) is not None,
    )


def _set_run_style(run, style: _Style) -> None:
    """写入 rPr，按 OOXML schema 顺序插入子元素。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    rpr = run.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        run.insert(0, rpr)

    def ensure(tag: str, rank: int):
        node = rpr.find(qn(f"w:{tag}"))
        if node is not None:
            return node
        node = OxmlElement(f"w:{tag}")
        order = {"rFonts": 0, "b": 1, "color": 2, "sz": 3, "szCs": 4}
        inserted = False
        for child in list(rpr):
            child_rank = order.get(child.tag.split("}")[-1], 99)
            if child_rank > rank:
                child.addprevious(node)
                inserted = True
                break
        if not inserted:
            rpr.append(node)
        return node

    fonts = ensure("rFonts", 0)
    for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(qn(f"w:{attr}"), style.font)
    if style.bold and rpr.find(qn("w:b")) is None:
        ensure("b", 1)
    color = ensure("color", 2)
    color.set(qn("w:val"), f"{style.color:06X}")
    sz = ensure("sz", 3)
    sz.set(qn("w:val"), str(max(2, round(style.size * 2))))
    szcs = ensure("szCs", 4)
    szcs.set(qn("w:val"), str(max(2, round(style.size * 2))))


def apply_source_fonts(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """应用字体样式，返回实际改写的 run 数。

    遍历 `w:p` 而不是 `document.paragraphs`：表单/票据的正文主要在表格单元格里，
    只扫正文段落会漏掉绝大部分 run。
    """
    from docx.oxml.ns import qn

    from ..docx_session import commit_docx, load_docx

    spans, lines = _pdf_styles(source_pdf)
    if not spans:
        return 0
    document, owned = load_docx(docx_path)
    changed = 0
    for paragraph in document.element.body.iter(qn("w:p")):
        runs = [run for run in paragraph if run.tag == qn("w:r")]
        if not runs:
            continue
        texts = ["".join(node.text or "" for node in run.iter(qn("w:t"))) for run in runs]
        if _norm("".join(texts)) not in lines:
            continue
        for run, text in zip(runs, texts, strict=True):
            key = _norm(text)
            style = spans.get(key)
            if style is None or _run_style(run) == style:
                continue
            _set_run_style(run, style)
            changed += 1
    # 多行段落匹配不到单行样式表，但 run 里留下的仍是 PDF 内部字体名（CMR10 等），
    # 统一把 rFonts 的四个字体属性重映射成 Word 通用字体并保持后续样式替换。
    for fonts in document.element.body.iter(qn("w:rFonts")):
        for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
            key = qn(f"w:{attr}")
            current = fonts.get(key)
            if not current:
                continue
            target = _remap_font_name(current)
            if target != current:
                fonts.set(key, target)
                changed += 1
    if changed:
        commit_docx(document, docx_path, owned=owned)
    return changed
