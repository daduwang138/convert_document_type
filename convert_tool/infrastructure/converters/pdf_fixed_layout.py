"""PDF → DOCX「保留原始版式」引擎：按页面绝对坐标落版，不做文本流重排。

为什么需要：pdf2docx 用「段落间距 + 页边距」逼近原版面，页底累计误差会把整段挤到
下一页（1 页变 2 页、20 页变 32 页、911 页变 1410 页），而字符召回对此完全不敏感。

WPS / Acrobat 的做法是给用户两种模式：流式（好编辑、会漂移）与原始版式
（不重排、页数严格一致，代价是文本框不好编辑）。Acrobat 的「Retain Page Layout」
把每个文本块放进绝对定位的浮动文本框，WPS 的「以文本框形式还原内容」同理——本模块
对标这一点：

1. 每页一个分节，页宽页高取自 PDF，页边距归零；
2. 一个 PDF 文本块 = 一个**浮动文本框**（`wp:anchor` + `w:txbxContent`，锚定页面坐标，
   `wrap=none`），块内每行一段、行距 exact 照抄行高、行首缩进补回 x 差；
   字体、字号、颜色、粗斜体照抄，文字仍是普通文字（可选中、可检索、可编辑）；
3. 位图按原坐标锚定，矢量图形（线条、色块、印章）整页渲染成背景图垫在最底层；
4. 每页正文流只留一个 1 磅空段落，浮动框不推进分页，因此输出页数 = 源页数。

早期版本用 `w:framePr`（框架）锚定每一**行**：框架段落仍占正文流的行高，45 行/页
×13.5 磅 = 约 600 磅，15 页的 arXiv 论文被顶成 34–54 页，块 IoU 只有 0.46–0.74。
换成浮动文本框后页数严格 1:1，块矩形由「一行」变成「整块」，与评测口径（块级 IoU）对齐。

已知取舍：浮动框不参与排版，用户在 Word 里挪动段落不会重排相邻内容——这正是
「原始版式」模式的定义。默认关闭，由 `CONVERT_PDF_FIXED_LAYOUT=1` 打开。
"""

from __future__ import annotations

import hashlib
import io
import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from docx.enum.section import WD_SECTION
from docx.image.image import Image as DocxImage
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.oxml.shape import CT_Inline
from docx.parts.image import ImagePart
from docx.shared import Emu, Pt

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .pdf_font_map import map_font
from .xml_text import xml_safe

TWIPS_PER_PT = 20
EMU_PER_PT = 12700
logger = logging.getLogger(__name__)
_BACKGROUND_DPI = 300
# 竖排/斜排文字裁图用的分辨率，300 dpi 下 9 pt 小字放大仍清晰。
_ROTATED_DPI = 300.0
# 行框高度至少为字号的这个倍数：PDF 行框常常小于字体本身，太小会被 Word 裁掉。
_LINE_BOX_RATIO = 1.18
# Word 把基线放在「行框底部 - 降部」，降部按字号的比例估。实测校准值见 docs。
_ASCENT_TRIM = 0.24
# 文本框宽度比行框多留的余量（磅），只为了避免框被判定成零宽，不覆盖相邻单元格。
_BOX_PADDING = 1.5
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_SHAPE_NS = 'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"'


def _sub(parent, tag: str, **attrs: str):
    node = OxmlElement(f"w:{tag}")
    for key, value in attrs.items():
        node.set(qn(f"w:{key}"), value)
    parent.append(node)
    return node


def _shrink(paragraph) -> None:
    """把承载浮动对象的段落压到近乎没有高度，避免正文流推进分页。"""
    ppr = paragraph._p.get_or_add_pPr()
    _sub(ppr, "spacing", before="0", after="0", line="1", lineRule="exact")
    run = OxmlElement("w:r")
    rpr = _sub(run, "rPr")
    _sub(rpr, "sz", val="2")
    _sub(rpr, "szCs", val="2")
    paragraph._p.append(run)


_MATH_FALLBACK = "Cambria Math"
_GLYPH_COVER: dict[tuple[str, str], bool] = {}


def _has_glyph(font_name: str, char: str) -> bool:
    """目标字体里有没有这个字符的字形（结果按「字体+字符」缓存）。"""
    key = (font_name, char)
    cached = _GLYPH_COVER.get(key)
    if cached is None:
        try:
            cached = bool(_measure_font(font_name).has_glyph(ord(char)))
        except Exception:  # 度量表缺失时按「有」处理，保持原字体
            cached = True
        _GLYPH_COVER[key] = cached
    return cached


def _span_segments(span) -> list[tuple[str, str]]:
    """把 span 文本按目标字体切片：目标字体缺字形的字符单独走 Cambria Math。

    Times New Roman 没有 `∥ ↦ ∇ ∗` 这些关系符号，Word/LibreOffice 会自行 fallback
    到别的字体（本机实测落 MS-UIGothic），而字距补偿按 Times 量出的宽度与它不一致。
    显式切成 Cambria Math 的 run，字形、度量、渲染三者就都确定了。

    只处理非 CJK 的高码位字符：中文的度量表是借拉丁表近似的（见 `_measure_font`），
    拿它查 `has_glyph` 会把整段中文误判成缺字形。
    """
    raw = str(span.get("text") or "")
    if not raw:
        return []
    base = map_font(span.get("font"))
    segments: list[tuple[str, str]] = []
    buffer: list[str] = []
    current = base
    for char in raw:
        target = base
        # ASCII 与拉丁-1 必然有字形；只对数学符号区块查表（装饰方块 `■`、项目符号
        # 这类字符切走只会让行宽偏离，不值得）
        if _is_math_symbol(char) and base != _MATH_FALLBACK:
            if not _has_glyph(base, char):
                target = _MATH_FALLBACK
        if target != current and buffer:
            segments.append(("".join(buffer), current))
            buffer = []
        current = target
        buffer.append(char)
    if buffer:
        segments.append(("".join(buffer), current))
    return segments


def _is_math_symbol(char: str) -> bool:
    """数学运算符、杂项技术符号与箭头：这些才值得为字形另选字体。"""
    code = ord(char)
    return (
        0x2100 <= code <= 0x214F  # Letterlike（ℓ ℝ ℏ）
        or 0x2190 <= code <= 0x21FF  # 箭头（↦ →）
        or 0x2200 <= code <= 0x22FF  # 数学运算符（∀ ∈ ∑ ∥ ∇）
        or 0x2300 <= code <= 0x23FF  # 杂项技术符号（LaTeX 可伸缩括号/花括号分段）
        or 0x27C0 <= code <= 0x27EF  # 杂项数学符号 A
        or 0x2A00 <= code <= 0x2AFF  # 补充数学运算符
        or 0x1D400 <= code <= 0x1D7FF  # 数学字母数字符号
    )


def _line_baseline(line) -> float | None:
    """行基线：取行内最大字号 span 的 origin.y（其余 span 都是围绕它排的）。"""
    spans = line.get("spans") or []
    if not spans:
        return None
    main = max(spans, key=lambda item: float(item.get("size") or 0.0))
    origin = main.get("origin")
    return float(origin[1]) if origin else None


def _span_position(span, baseline: float | None, main_size: float) -> int | None:
    """span 相对行基线的抬升量，单位 half-points（Word 的 `w:position`）。

    只对「比行主字号小、且基线明显偏离」的 span 返回偏移——这是 PDF 里上下标的
    全部特征：LaTeX 的上标是 0.73 倍字号、抬高 0.18 em，下标压低 0.24 em。
    实测 Word 严格按这个值抬：position=12 的 8.5 pt 数字比正文基线高 6.00 pt。

    不写 `w:vertAlign`：它只有「上标/下标」两档固定规格，抬升量由 Word 定，
    而 PDF 里每种公式的偏移各不相同。整行都是小字（脚注行、图内标签）时
    `main_size` 就是那个小字号，比值不触发，不会被误判成上下标。
    """
    origin = span.get("origin")
    if baseline is None or not origin:
        return None
    size = float(span.get("size") or 0.0)
    if size <= 0.0 or size >= main_size * 0.95:
        return None
    offset = baseline - float(origin[1])
    if abs(offset) <= main_size * 0.08:
        return None
    return round(offset * 2)


def _run_xml(span, tracking: int = 0, position: int | None = None, scale: int = 0) -> str:
    """一个 span 写成若干 run：字体按 `_span_segments` 的切片确定。"""
    segments = _span_segments(span)
    if not segments:
        return ""
    return "".join(
        _segment_xml(span, text, name, tracking, position, scale) for text, name in segments
    )


def _segment_xml(
    span,
    raw: str,
    name: str,
    tracking: int = 0,
    position: int | None = None,
    scale: int = 0,
) -> str:
    text = xml_safe(raw)
    if not text:
        return ""
    size = float(span.get("size") or 10.0)
    flags = span.get("flags", 0)
    color = int(span.get("color", 0) or 0)
    rpr = ["<w:rPr>"]
    rpr.append(
        f'<w:rFonts w:ascii="{escape(name)}" w:hAnsi="{escape(name)}" '
        f'w:eastAsia="{escape(name)}" w:cs="{escape(name)}"/>'
    )
    if flags & 16:
        rpr.append("<w:b/>")
    if flags & 2:
        rpr.append("<w:i/>")
    rpr.append(
        f'<w:color w:val="{(color >> 16) & 0xFF:02X}{(color >> 8) & 0xFF:02X}{color & 0xFF:02X}"/>'
    )
    half_points = max(2, round(size * 2))
    rpr.append(f'<w:sz w:val="{half_points}"/><w:szCs w:val="{half_points}"/>')
    if scale and scale != 100:
        rpr.append(f'<w:w w:val="{scale}"/>')
    if position:
        rpr.append(f'<w:position w:val="{position}"/>')
    if tracking:
        # 字距按 **run 自己的字号** 再夹一次：行级夹的是「行内最大 span 字号 × 0.2」，
        # 一行里混着 50 pt 巨型括号与 11 pt 正文时，行级夹会给正文放行 10 pt/字，
        # 实测把 `E∥v∥` 这种公式碎片撑到源宽的 2.5 倍（单页 dw 偏差 +15 pt）。
        limit = max(1, round(size * 0.2 * 20))
        # 两个汉字的短标签（如统计图表里的“亿吨”“民航”“万吨”）源 PDF 可能
        # 已带 0.2em 以上字距；目标字体重排后只有 2 个字，宽度差全压在唯一
        # 一个字间隙上，0.2em/字的夹取会把 15pt 源宽截在 13.2pt。对纯两字
        # CJK run 放宽到 0.5em，仍不放行巨型公式括号的混合字号片段。
        if len(text) == 2 and all(_is_wide_char(char, True) for char in text):
            limit = max(limit, round(size * 0.5 * 20))
        tracking = max(-limit, min(limit, tracking))
        rpr.append(f'<w:spacing w:val="{tracking}"/>')
    rpr.append("<w:noProof/>")
    rpr.append("</w:rPr>")
    return f'<w:r>{"".join(rpr)}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _line_box_height(line) -> float:
    """行框高：**只用字号推**，不吃 PDF 的 bbox 高度。

    实测规律（Word exact 行距下）：基线 = 框顶 + 0.8 × 行距，而框顶 = 基线 − 行距 + 0.24 × 字号，
    所以 `dy = −0.2 × 行距 + 0.24 × 字号`。取 `行距 = 1.18 × 字号` 时 dy ≈ 0，
    与字体无关（Graphik 描述符正常、SourceHanSans 报 2.86 em，同字号 dy 都是 −3.3 pt，
    因为源 bbox 被坏描述符撑到 2.86 em 时 dy 就变成 −0.33 em）。

    必须和 `_line_paragraph_xml` 用**同一个值**：只改框高不改行距，文字会被行距推下去
    （实测 dy 从 −3.4 pt 变 +12.3 pt）。
    """
    size = max((float(span.get("size") or 10.0) for span in line.get("spans", [])), default=10.0)
    return max(size * _LINE_BOX_RATIO, 1.0)


_TRACKING_FONTS: dict[str, object] = {}
_CAMBRIA_PATH = Path(r"C:\Windows\Fonts\cambria.ttc")
_TIMES_PATH = Path(r"C:\Windows\Fonts\times.ttf")
_TIMES_BOLD_PATH = Path(r"C:\Windows\Fonts\timesbd.ttf")
_CJK_TRACKING_FILES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("simhei", "heiti", "stheiti"), ("simhei.ttf",)),
    (("simsun", "nsimsun", "stsong", "songti", "fangsong", "stfangsong"), ("simsun.ttc",)),
    (("microsoft yahei", "yahei", "msyh"), ("msyh.ttc", "msyh.ttf")),
    (("kaiti", "stkaiti"), ("simkai.ttf",)),
    (("fangsong",), ("simfang.ttf",)),
)


def _cjk_tracking_font_path(target: str) -> Path | None:
    lowered = target.lower()
    for hints, filenames in _CJK_TRACKING_FILES:
        if any(hint in lowered for hint in hints):
            for filename in filenames:
                candidate = Path(r"C:\Windows\Fonts") / filename
                if candidate.exists():
                    return candidate
            return None
    return None


def _measure_font(
    target: str = "Times New Roman", bold: bool = False, *, cjk_metrics: bool = False
):
    """目标字体对应的度量表。

    必须按**实际渲染的字体**量自然宽：标题映射到 Arial Bold，若拿 Times 量，
    Times 算出来已接近源宽，字距只补 1 pt/字，而 Arial Bold 实际宽 13%——
    字距写了却没补够。PyMuPDF 自带标准 14 字体，与 Arial/Times/Courier New 度量兼容。

    Cambria Math 在 `cambria.ttc` 的第 1 个字面，PyMuPDF 不支持指定索引，
    用同文件的 Cambria Regular（第 0 个）代替——它就是 Cambria Math 的字母原型，
    比 Times 接近得多；文件不存在（非 Windows 打包环境）时退回 Times。
    """
    key = f"{target}|{int(bold)}|{int(cjk_metrics)}"
    font = _TRACKING_FONTS.get(key)
    if font is None:
        lowered = target.lower()
        cjk_path = _cjk_tracking_font_path(lowered) if cjk_metrics else None
        if cjk_path is not None:
            font = load_pymupdf().Font(fontfile=str(cjk_path))
            _TRACKING_FONTS[key] = font
            return font
        if "courier" in lowered:
            name = "cobo" if bold else "cour"
        elif "cambria" in lowered and _CAMBRIA_PATH.exists():
            font = load_pymupdf().Font(fontfile=str(_CAMBRIA_PATH))
            _TRACKING_FONTS[key] = font
            return font
        elif "times" in lowered and (_TIMES_BOLD_PATH.exists() if bold else _TIMES_PATH.exists()):
            # 实际 Times New Roman 字体文件：base14 Times 在 ≥ ≤ ∞ 等 Unicode 符号上
            # 度量退化成 1 em（实测源 8.5pt 却算成 11pt），字距/缩放补偿全错位。
            font = load_pymupdf().Font(fontfile=str(_TIMES_BOLD_PATH if bold else _TIMES_PATH))
            _TRACKING_FONTS[key] = font
            return font
        elif "times" in lowered or "cambria" in lowered:
            name = "tibo" if bold else "tiro"
        else:
            name = "hebo" if bold else "helv"
        font = load_pymupdf().Font(fontname=name)
        _TRACKING_FONTS[key] = font
    return font


_CJK_FONTS = frozenset(
    {
        "SimSun",
        "SimHei",
        "KaiTi",
        "FangSong",
        "Microsoft YaHei",
        "NSimSun",
        "STSong",
        "STKaiti",
        "STFangsong",
        "STHeiti",
    }
)


def _is_cjk_font(font: str) -> bool:
    return font in _CJK_FONTS


def _is_wide_char(char: str, cjk_font: bool) -> bool:
    """这个字符在目标字体里是不是全角（1 em）。

    中文行的 `“ ” — … ·` 落在通用标点区（U+2000–U+206F），原来被当成拉丁字符查
    Helvetica 表，`“` 只算 0.33 em，而中文字体里它是全角 1 em——一行 20 字里两个引号
    就差 6.7%，正是中文报告类行宽 5–10% 偏差的来源。西文 span 里这些标点仍是半角，
    所以要不要算全角取决于字体。
    """
    code = ord(char)
    if 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF:
        return True
    if 0x3000 <= code <= 0x303F:  # CJK 标点（。、〈〉）
        return True
    if 0xFF01 <= code <= 0xFF60 or 0xFFE0 <= code <= 0xFFE6:  # 全角 ASCII 与全角符号
        return True
    if cjk_font and 0x2000 <= code <= 0x206F:  # 中文语境下的通用标点（“”—…）
        return True
    return cjk_font and code == 0x00B7  # 中文间隔号


def _wide_char_count(text: str, cjk_font: bool) -> int:
    return sum(1 for char in text if _is_wide_char(char, cjk_font))


def _safe_measure_text(
    font_name: str,
    bold: bool,
    text: str,
    fontsize: float,
    *,
    cjk_metrics: bool = False,
) -> float:
    """字体度量失败时返回 0，由调用方决定按原宽度落位。"""
    try:
        return _measure_font(font_name, bold, cjk_metrics=cjk_metrics).text_length(
            text, fontsize=fontsize
        )
    except Exception:
        return 0.0


def line_compensation(line, *, exclude_gaps: bool = False) -> tuple[int, int]:
    """返回（字间距 twips，字符缩放百分比）。当前只用字间距，缩放恒为 0。

    试过「中文行改用字符缩放 `w:w`」：视觉上更对（中文的行宽偏差来自 PDF 水平缩放
    `Tz`，是每个字变宽，用字间距补会补成「字与字之间的空隙」），但指标退步
    ——全量严格对齐 0.8734 → 0.8562。原因是 `w:w` 的效果依赖目标字体的精确宽度，
    而渲染时 SimSun 常被替换成本机同族字体，缩放把替换带来的宽度偏差一起放大；
    `w:spacing` 只补差额、不依赖字体宽度，更鲁棒。精度优先，保留字间距方案。
    """
    spans = line.get("spans") or []
    text = "".join(str(span.get("text") or "") for span in spans)
    compact = "".join(char for char in text if not char.isspace())
    if len(compact) < 2:
        # 单字符数学扩展符号（LaTeX 分段括号/花括号）没有字间空隙可补，
        # 只能按源 bbox / 目标字形宽度做一次水平缩放；仅限数学符号，普通单字不动。
        if (
            len(compact) == 1
            and len(spans) == 1
            and (_is_math_symbol(compact) or "lmmat" in str(spans[0].get("font") or "").lower())
            and not _is_wide_char(compact, False)
        ):
            span = spans[0]
            width = float(line["bbox"][2]) - float(line["bbox"][0])
            size = max(float(span.get("size") or 0.0), 1.0)
            segments = _span_segments(span)
            if segments and width > 1.0:
                name = segments[0][1]
                natural = _safe_measure_text(name, False, compact, max(1.0, round(size * 2) / 2))
                if natural > 0:
                    ratio = width / natural
                    if 0.6 <= ratio <= 2.0 and abs(ratio - 1.0) > 0.03:
                        return 0, max(50, min(200, round(ratio * 100)))
        return 0, 0
    size = max((float(span.get("size") or 10.0) for span in spans), default=10.0)
    width = float(line["bbox"][2]) - float(line["bbox"][0])
    if width <= 1.0 or size <= 1.0:
        return 0, 0
    has_cjk = any(
        0x4E00 <= ord(char) <= 0x9FFF or 0x3000 <= ord(char) <= 0x303F for char in compact
    )
    ascii_letters = sum(char.isascii() and char.isalpha() for char in compact)
    if not has_cjk and ascii_letters >= 3 and len(compact) <= 16 and len(spans) == 1:
        # 短西文标签（如封面“(51)Int.Cl.”）若字体度量与源 bbox 明显不符
        # （>20%），通常是替换字体字宽异常；按源 bbox 落位不补字距。纯数字/
        # 符号行（如“[40]”“149943.9”）仍走常规补偿，避免固定版式宽度失真；
        # 段号“[0031]”这类度量偏差仅约 9%，同样走常规补偿。
        bbox = spans[0].get("bbox")
        if bbox and float(bbox[2]) > float(bbox[0]):
            span = spans[0]
            measured = _safe_measure_text(
                str(span.get("font") or ""),
                bool(span.get("flags", 0) & 16),
                "".join(char for char in str(span.get("text") or "") if not char.isspace()),
                float(span.get("size") or size),
                cjk_metrics=True,
            )
            if measured > 0 and width / measured > 1.20:
                return 0, 0
    if exclude_gaps and has_cjk:
        # 流式重写会把大段水平空档改写成 w:tab（如专利段号 [0060] 与正文），
        # 空档宽度不计入字符间距补偿，否则整行会被误判为过窄而加正字距撑宽。
        gap_total = 0.0
        previous_x1: float | None = None
        previous_size = size
        previous_text = ""
        for span in spans:
            visible = str(span.get("text") or "").strip()
            bbox = span.get("bbox")
            if not bbox:
                continue
            x0 = float(bbox[0])
            x1 = float(bbox[2])
            if not visible:
                if previous_x1 is not None:
                    previous_x1 = max(previous_x1, x1)
                continue
            span_size = float(span.get("size") or size)
            if previous_x1 is not None and previous_text:
                threshold = max(8.0, max(previous_size, span_size) * 0.65)
                gap = x0 - previous_x1
                if gap >= threshold:
                    gap_total += gap
            previous_x1 = x1
            previous_size = span_size
            previous_text = visible
        width -= gap_total
        if width <= 1.0:
            return 0, 0
    natural = 0.0
    total_chars = 0
    wide_chars = 0
    for span in spans:
        span_size = float(span.get("size") or size)
        bold = bool(span.get("flags", 0) & 16)
        raw_text = str(span.get("text") or "")
        if has_cjk and raw_text and span.get("bbox"):
            visible_chars = [char for char in raw_text if not char.isspace()]
            # 中文语境里由西文字体输出的通用标点（“ ” … —）在 PDF 中实际是全角
            # 字宽，但 map_font 会把 MS-Mincho 等映射到 Arial 等西文字体，按
            # Helvetica 表算只有 0.33em，导致整行被错误加上正字距后撑宽折行。
            # 这类纯标点 span 直接用源 PDF 的 span bbox 宽度作为自然宽度。
            if visible_chars and all(0x2000 <= ord(char) <= 0x206F for char in visible_chars):
                bbox = span["bbox"]
                span_width = float(bbox[2]) - float(bbox[0])
                if span_width > 0:
                    natural += span_width
                    total_chars += len(raw_text)
                    wide_chars += len(visible_chars)
                    continue
            # 中文行里的纯 ASCII span（如 cellId、power、42.04}）同样直接用源 bbox 宽度：
            # map_font 会把 SimSun 的西文字体度量落到 Helvetica 表，偏窄约 10%，
            # 补偿出的正字距会把行末最后一个汉字挤出折行（专利页 8 的孤立“的”）。
            if (
                visible_chars
                and not any(_is_wide_char(char, True) for char in visible_chars)
                and float(span["bbox"][2]) > float(span["bbox"][0])
            ):
                bbox = span["bbox"]
                bbox_width = float(bbox[2]) - float(bbox[0])
                # 纯 ASCII span 有时在源 PDF 里被两端对齐强行拉开字距（如整行
                # 代码标识符 queryCellpower 比自然宽度宽 45%）；若照搬 bbox 会
                # 把源字距算进自然宽度、少补 tracking，整行偏窄。只有 bbox 与
                # 字体度量偏差在 25% 内才视作正常西文字宽。
                measured_width = sum(
                    _safe_measure_text(
                        seg_font,
                        bold,
                        "".join(
                            char
                            for char in seg_text
                            if not _is_wide_char(char, _is_cjk_font(seg_font))
                        ),
                        span_size,
                    )
                    for seg_text, seg_font in _span_segments(span)
                )
                if measured_width <= 0 or bbox_width / measured_width <= 1.25:
                    natural += bbox_width
                    total_chars += len(raw_text)
                    wide_chars += 0
                    continue
        for seg_text, seg_font in _span_segments(span):
            # 中文行里的凯体/宋体 run 会直接承载 ASCII 括号、数字（如脚注
            # `[23]见注释[11]。`），其西文宽度来自真实 CJK 字体文件，比 Helvetica
            # 表宽约 20%；若拿 Helvetica 估自然宽，字距补偿会少补约 7pt。
            # DOCX 字号只支持半磅：8.82pt 实际会落成 18 半磅（9pt），自然宽必须按
            # 实际渲染字号计算，否则会高估整行差额、把所有字符都多撑 1%–2%。
            rendered_size = round(span_size * 2) / 2
            measure = _measure_font(
                seg_font, bold, cjk_metrics=_is_cjk_font(seg_font) or not has_cjk
            )
            cjk = _is_cjk_font(seg_font)
            wide = _wide_char_count(seg_text, cjk)
            latin = "".join(char for char in seg_text if not _is_wide_char(char, cjk))
            try:
                natural += measure.text_length(latin, fontsize=rendered_size)
            except Exception:  # 度量表缺失时退回不补偿
                return 0, 0
            natural += wide * rendered_size
            total_chars += len(seg_text)
            wide_chars += wide
    if not total_chars or natural <= 1.0:
        return 0, 0
    extra = (width - natural) / total_chars
    # 两个方向都补：负差额（目标字比源宽，常见于标题字/图内小字落 Arial）同样让行末偏。
    # 超过阈值视为字体判错，不补——补了会把一行字挤成一团。中文 PDF 两端对齐常把
    # 代码/英文行整体撑到满行宽（实测可达 0.23 em），因此中文行放宽到 0.35 em，
    # 西文行仍保持 0.20 em。
    # 阈值按**每字符偏差 vs 字号**判，不是整体比例：公式行整行差 20% 以上很常见，
    # 按比例判会把这些行全放过（实测严格对齐会从 0.873 掉到 0.854）。
    if abs(extra) > size * (0.35 if has_cjk else 0.20):
        return 0, 0
    # `w:spacing` 作用在相邻字符间隙上，PDF 字形包围盒不含末字符后的空白；
    # 所以总宽度差要摊到 total_chars-1 个间隙，短行（如“亿吨”“[40]”）
    # 才不会只补一半宽度。
    return round((width - natural) / max(1, total_chars - 1) * TWIPS_PER_PT), 0


# 兼容既有调用方与测试的旧私有名。
_line_compensation = line_compensation


def _line_paragraph_xml(line) -> str:
    """框内唯一一段：行距 exact = 行框高，缩进归零（位置由外框决定）。"""
    height = _line_box_height(line)
    tracking, scale = line_compensation(line)
    # 不再用 distribute：它和字距补偿是同一件事的两个做法，同时开会互相覆盖——
    # distribute 强制撑满框宽，把按度量算出来的字距抹掉，图内小字还会被拉散。
    baseline = _line_baseline(line)
    main_size = max(
        (float(span.get("size") or 10.0) for span in line.get("spans", [])), default=10.0
    )
    runs = "".join(
        _run_xml(span, tracking, _span_position(span, baseline, main_size), scale)
        for span in line.get("spans", [])
    )
    if not runs:
        return ""
    return (
        "<w:p><w:pPr>"
        '<w:snapToGrid w:val="0"/>'
        '<w:autoSpaceDE w:val="0"/>'
        '<w:autoSpaceDN w:val="0"/>'
        f'<w:spacing w:before="0" w:after="0" w:line="{max(round(height * TWIPS_PER_PT), 20)}" '
        'w:lineRule="exact"/>'
        '<w:ind w:left="0" w:right="0" w:firstLine="0"/>'
        "</w:pPr>"
        f"{runs}</w:p>"
    )


def _is_vertical(line) -> bool:
    """文字方向是否竖直（arXiv 侧边水印、图内竖排标签）。"""
    direction = line.get("dir") or (1.0, 0.0)
    return abs(float(direction[1])) >= 0.5


def _trim_line_padding_spaces(blocks: list[dict], raw_blocks: list[dict]) -> None:
    """去掉文本行首尾的填充空白，并把可见边界落到真实字形范围。

    PDF 行首/行尾的空白常常只是排版填充（表单缩进、两端对齐），实际渲染时
    不同办公套件会把行首空格压窄或从 PDF 文本层丢弃；若继续把空白当正文写进
    文本框，行宽补偿会按含空白的 bbox 把正字距摊到可见字符上，整行被撑宽且
    可见起点偏移（统计指标解释 P0/P65/P15 行目标左移约 10pt、行宽多约 7%）。
    这里用 rawdict 字符坐标求出首个/末个可见字形的 x 范围，裁掉首尾空白并
    收缩行 bbox；空白的视觉缩进改由文本框左边界承担，行内补偿只看可见文字。
    """
    for block, raw_block in zip(blocks, raw_blocks, strict=False):
        if block.get("type") != 0 or raw_block.get("type") != 0:
            continue
        for line, raw_line in zip(block.get("lines", []), raw_block.get("lines", []), strict=False):
            spans = line.get("spans") or []
            raw_spans = raw_line.get("spans") or []
            dict_text = "".join(str(span.get("text") or "") for span in spans)
            raw_text = "".join(
                str(char.get("c") or "") for span in raw_spans for char in span.get("chars") or []
            )
            if not dict_text or raw_text != dict_text:
                continue
            chars = [char for span in raw_spans for char in span.get("chars") or []]
            visible = [
                char for char in chars if str(char.get("c") or "").strip() and char.get("bbox")
            ]
            if not visible or not visible[0].get("origin"):
                continue
            left = min(float(char["bbox"][0]) for char in visible)
            right = max(float(char["bbox"][2]) for char in visible)
            if right <= left:
                continue
            first_index = next(
                (index for index, span in enumerate(spans) if str(span.get("text") or "").strip()),
                None,
            )
            last_index = next(
                (
                    index
                    for index in range(len(spans) - 1, -1, -1)
                    if str(spans[index].get("text") or "").strip()
                ),
                None,
            )
            if first_index is None or last_index is None:
                continue
            new_spans: list[dict] = []
            for index in range(first_index, last_index + 1):
                span = dict(spans[index])
                text = str(span.get("text") or "")
                bbox = list(span.get("bbox") or (left, line["bbox"][1], right, line["bbox"][3]))
                if index == first_index:
                    stripped = text.lstrip()
                    if len(stripped) != len(text):
                        text = stripped
                        bbox[0] = left
                if index == last_index:
                    stripped = text.rstrip()
                    if len(stripped) != len(text):
                        text = stripped
                        bbox[2] = right
                if not text:
                    continue
                span["text"] = text
                span["bbox"] = tuple(bbox)
                new_spans.append(span)
            if not new_spans:
                continue
            line["spans"] = new_spans
            line["bbox"] = (
                left,
                float(line["bbox"][1]),
                right,
                float(line["bbox"][3]),
            )


def _box_xml(line, *, shape_id: int, page_width: float, page_height: float) -> str:
    """把一个 PDF 文本行写成锚定页面坐标的浮动文本框。

    一行一个框：框内只有一段，行距 exact 取自行高。框顶按**基线**反推
    （`origin_y - 行高 + 降部`），这样字体被替换、行高变化都不会累积成竖直漂移；
    框宽只包住本行（`wrap=none`，文字不折行也不裁切），避免挤压相邻单元格——
    宽度给到页边会让左右相邻的框互相覆盖，回转后文本块被合并成巨块。
    """
    left = max(float(line["bbox"][0]), 0.0)
    right = min(float(line["bbox"][2]), page_width)
    width = max(right - left + _BOX_PADDING, 4.0)
    # 框高只由字号推（见 `_line_box_height`），不再吃 PDF 的 bbox 高度。
    height = _line_box_height(line)
    size = max((float(span.get("size") or 10.0) for span in line.get("spans", [])), default=10.0)
    origin = next(
        (
            float(span["origin"][1])
            for span in line.get("spans", [])
            if span.get("origin") and abs(float(span.get("size") or 0) - size) < 0.01
        ),
        None,
    )
    height = _line_box_height(line)
    top = (
        origin - height + size * _ASCENT_TRIM
        if origin is not None
        else max(float(line["bbox"][1]), 0.0)
    )
    top = max(top, 0.0)
    inner = _line_paragraph_xml(line)
    if not inner:
        return ""
    cx = int(width * EMU_PER_PT)
    cy = int(height * EMU_PER_PT)
    return (
        f"<w:r {nsdecls('w', 'wp', 'a')} {_SHAPE_NS}><w:drawing>"
        '<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" '
        f'relativeHeight="{251658240 + shape_id}" behindDoc="0" locked="0" '
        'layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="page"><wp:posOffset>{int(left * EMU_PER_PT)}</wp:posOffset></wp:positionH>'
        f'<wp:positionV relativeFrom="page"><wp:posOffset>{int(top * EMU_PER_PT)}</wp:posOffset></wp:positionV>'
        f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'
        "<wp:wrapNone/>"
        f'<wp:docPr id="{shape_id}" name="TextBox {shape_id}"/><wp:cNvGraphicFramePr/>'
        '<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
        f'<wps:wsp><wps:cNvPr id="{shape_id}" name="TextBox {shape_id}"/><wps:cNvSpPr txBox="1"/>'
        "<wps:spPr>"
        f'<a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/>'
        '<a:ln w="0"><a:noFill/></a:ln></wps:spPr>'
        f"<wps:txbx><w:txbxContent>{inner}</w:txbxContent></wps:txbx>"
        '<wps:bodyPr rot="0" vert="horz" wrap="none" lIns="0" tIns="0" rIns="0" bIns="0" '
        'anchor="t" anchorCtr="0"><a:noAutofit/></wps:bodyPr>'
        "</wps:wsp></a:graphicData></a:graphic></wp:anchor></w:drawing></w:r>"
    )


def _anchorize(drawing, *, x: float, y: float, behind: bool, order: int) -> None:
    """把 inline 图片改成锚定页面坐标的浮动图片（浮动对象不推进正文分页）。"""
    inline = drawing.find(f"{{{_WP}}}inline")
    if inline is None:  # pragma: no cover - 防御
        return
    anchor = OxmlElement("wp:anchor")
    for key, value in (
        ("distT", "0"),
        ("distB", "0"),
        ("distL", "0"),
        ("distR", "0"),
        ("simplePos", "0"),
        ("relativeHeight", str(251657000 + order)),
        ("behindDoc", "1" if behind else "0"),
        ("locked", "0"),
        ("layoutInCell", "1"),
        ("allowOverlap", "1"),
    ):
        anchor.set(key, value)
    simple = OxmlElement("wp:simplePos")
    simple.set("x", "0")
    simple.set("y", "0")
    anchor.append(simple)
    for tag, position in (("wp:positionH", x), ("wp:positionV", y)):
        node = OxmlElement(tag)
        node.set("relativeFrom", "page")
        offset = OxmlElement("wp:posOffset")
        offset.text = str(int(position * EMU_PER_PT))
        node.append(offset)
        anchor.append(node)
    for tag in ("extent", "effectExtent"):
        child = inline.find(f"{{{_WP}}}{tag}")
        if child is not None:
            anchor.append(child)
    anchor.append(OxmlElement("wp:wrapNone"))
    for tag in ("docPr", "cNvGraphicFramePr"):
        child = inline.find(f"{{{_WP}}}{tag}")
        if child is not None:
            anchor.append(child)
    graphic = inline.find(f"{{{_A}}}graphic")
    if graphic is not None:
        anchor.append(graphic)
    drawing.remove(inline)
    drawing.append(anchor)


def _normalized_png(blob: bytes) -> bytes | None:
    """把任意图片字节转成 Word 能识别的格式（PNG/JPEG）。

    已经是 RGB/灰度 PNG 或 JPEG 时原样返回，避免每张图都解像素再重压一遍
    （54 页 arXiv 的 97 张 PNG + 13 张 JPEG 实测可省约 4 秒）；CMYK JPEG、JPX
    等 python-docx 不认的格式仍统一转 PNG。
    """
    try:
        from PIL import Image

        with Image.open(io.BytesIO(blob)) as image:
            if image.format in {"PNG", "JPEG"} and image.mode in {"RGB", "L"}:
                try:
                    # 有些灰度 JPEG 没有 JFIF/Exif 头，python-docx 会拒收；只读文件头校验，
                    # 通过才直通，否则走下面的 PIL 重编码兜底。
                    DocxImage.from_file(io.BytesIO(blob))
                    return blob
                except Exception:
                    pass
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
        logger.debug("图片字节转 PNG 全部兜底失败，跳过该图", exc_info=True)
        return None


class _ImageParts:
    """固定版式专用图片部件缓存。

    python-docx 的 `Package.get_or_add_image_part` 为了去重，会对已有每个图片部件重算
    SHA1（`ImagePart.sha1` 每次重算整块 blob），图片多时是 O(n²) 字节哈希。这里只在
    新图入库时算一次摘要，后续命中字典；partname 也顺带递增分配，避开全表扫描。
    """

    def __init__(self, part) -> None:
        self._part = part
        self._by_digest: dict[str, ImagePart] = {}
        self._used = {str(item.partname) for item in part.package.image_parts}
        self._next_index = 1

    def add(self, blob: bytes) -> tuple[str, DocxImage]:
        digest = hashlib.sha1(blob).hexdigest()
        image_part = self._by_digest.get(digest)
        if image_part is None:
            image = DocxImage.from_file(io.BytesIO(blob))
            while True:
                partname = PackURI(f"/word/media/image{self._next_index}.{image.ext}")
                self._next_index += 1
                if str(partname) not in self._used:
                    break
            image_part = ImagePart.from_image(image, partname)
            self._part.package.image_parts.append(image_part)
            self._by_digest[digest] = image_part
            self._used.add(str(partname))
        rId = self._part.relate_to(image_part, RT.IMAGE)
        return rId, image_part.image


def _add_picture_run(
    paragraph,
    png: bytes,
    width_emu: int,
    height_emu: int,
    shape_id: int,
    images: _ImageParts,
):
    """插入图片并返回所在的 run。

    不走 `run.add_picture`：python-docx 每次都会用 `//@id` 扫整份文档取最大 id，
    图片/裁图多时是 O(n²)（54 页 arXiv 实测 284 张图光这一项就 21.7 秒）。
    固定版式里所有浮动对象由本模块自己生成，shape_id 用递增的 order 即可保证唯一。
    """
    rId, image = images.add(png)
    cx, cy = image.scaled_dimensions(Emu(width_emu), Emu(height_emu))
    inline = CT_Inline.new_pic_inline(shape_id, rId, image.filename, cx, cy)
    run = paragraph.add_run()
    run._r.add_drawing(inline)
    return run


def _write_picture(
    paragraph,
    blob: bytes,
    rect,
    order: int,
    *,
    images: _ImageParts,
    shape_id: int | None = None,
    behind: bool = False,
) -> None:
    png = _normalized_png(blob)
    if png is None:
        return
    run = _add_picture_run(
        paragraph,
        png,
        int(rect.width * EMU_PER_PT),
        int(rect.height * EMU_PER_PT),
        shape_id if shape_id is not None else order,
        images,
    )
    drawing = run._r.find(qn("w:drawing"))
    if drawing is None:  # pragma: no cover - 防御
        return
    _anchorize(drawing, x=rect.x0, y=rect.y0, behind=behind, order=order)


def _write_text_crop(
    paragraph,
    page,
    box: Sequence[float],
    order: int,
    text: str = "",
    *,
    images: _ImageParts,
) -> None:
    """竖排/斜排文字裁图落版。

    Word 的文本框只能整体旋转，`a:xfrm rot` 与 `bodyPr vert` 两条路都试过：
    前者在 Word 里不显示，后者会把框挪到页面中部（实测），都无法稳定落位。
    arXiv 侧边水印这类文字数量极少，直接按原坐标裁一张透明 PNG 贴回去，
    位置与字形 100% 一致，代价是这几行不可编辑。
    """
    pymupdf = load_pymupdf()
    clip = pymupdf.Rect(box[0] - 0.6, box[1] - 0.6, box[2] + 0.6, box[3] + 0.6) & page.rect
    if clip.width < 1 or clip.height < 1:  # pragma: no cover - 防御
        return
    pixmap = page.get_pixmap(clip=clip, dpi=int(_ROTATED_DPI), alpha=True)
    run = _add_picture_run(
        paragraph,
        pixmap.tobytes("png"),
        int(clip.width * EMU_PER_PT),
        int(clip.height * EMU_PER_PT),
        order,
        images,
    )
    drawing = run._r.find(qn("w:drawing"))
    if drawing is None:  # pragma: no cover - 防御
        return
    _anchorize(drawing, x=clip.x0, y=clip.y0, behind=False, order=order)
    if text:
        # 竖排/斜排文字视觉上保留原裁图；同时写入隐藏文本节点，保证复制/检索/字符召回不丢字。
        fallback = paragraph.add_run()
        rpr = fallback._r.get_or_add_rPr()
        rpr.append(OxmlElement("w:vanish"))
        size = OxmlElement("w:sz")
        size.set(qn("w:val"), "2")
        rpr.append(size)
        node = OxmlElement("w:t")
        node.set(qn("xml:space"), "preserve")
        node.text = xml_safe(text)
        fallback._r.append(node)


def render_vector_graphics(
    page, clip: tuple[float, float, float, float] | None = None, dpi: int = 200
) -> bytes | None:
    """把页面（或指定矩形区域）的矢量图形渲染成透明/白底 PNG（不含文字与位图）。"""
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
        options: dict = {"dpi": int(dpi), "alpha": False}
        if clip is not None:
            options["clip"] = pymupdf.Rect(*clip)
        pixmap = target.get_pixmap(**options)
        return pixmap.tobytes("png")
    except Exception:  # 背景图只是视觉补充，失败不影响文字
        logger.debug("固定版式矢量背景渲染失败，跳过该页背景", exc_info=True)
        return None
    finally:
        if copy is not None:
            copy.close()


def render_page_region(
    page, clip: tuple[float, float, float, float] | None = None, dpi: int = 200
) -> bytes | None:
    """把页面（或指定矩形区域）按原图渲染成白底 PNG，用于未定区域/缺失位图局部兜底。"""
    pymupdf = load_pymupdf()
    try:
        options: dict = {"dpi": int(dpi), "alpha": False}
        if clip is not None:
            options["clip"] = pymupdf.Rect(*clip)
        return page.get_pixmap(**options).tobytes("png")
    except Exception:  # 局部原图兜底失败不影响其余区域重排
        logger.debug("页面局部原图渲染失败，跳过该区域", exc_info=True)
        return None


def _graphics_only_png(page) -> bytes | None:
    """把页面上的矢量图形渲染成一张背景图（文字与位图已在别处落版）。"""
    return render_vector_graphics(page, dpi=int(_BACKGROUND_DPI))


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
    text_cache: dict[int, list[dict]] | None = None,
) -> None:
    """按页面坐标重建 DOCX；`background` 控制是否渲染矢量图形底图。"""
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(source))
    try:
        if getattr(document, "needs_pass", False):
            raise ValueError("该 PDF 已加密，无法直接转换")
        docx = Document()
        images = _ImageParts(docx.part)
        total = document.page_count or 1
        order = 0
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

            holder = docx.add_paragraph()
            _shrink(holder)
            if background and _has_vector_art(page):
                png = _graphics_only_png(page)
                if png:
                    order += 1
                    _write_picture(holder, png, page.rect, order, behind=True, images=images)

            blocks = page.get_text("dict").get("blocks", [])
            if any(
                str(span.get("text") or "") != str(span.get("text") or "").strip()
                for block in blocks
                if block.get("type") == 0
                for line in block.get("lines", [])
                for span in line.get("spans", [])
            ):
                raw_blocks = page.get_text("rawdict").get("blocks", [])
                _trim_line_padding_spaces(blocks, raw_blocks)
            if text_cache is not None:
                text_cache[index] = blocks
            for block in blocks:
                if block.get("type") == 1:
                    blob = block.get("image")
                    if not blob:
                        continue
                    rect = pymupdf.Rect(block["bbox"]) & page.rect
                    if rect.width > 1 and rect.height > 1:
                        order += 1
                        _write_picture(holder, blob, rect, order, images=images)
                    continue
                for line in block.get("lines", []):
                    if not line.get("spans"):
                        continue
                    order += 1
                    if _is_vertical(line):
                        text = "".join(
                            str(span.get("text") or "") for span in line.get("spans", [])
                        )
                        _write_text_crop(holder, page, line["bbox"], order, text, images=images)
                        continue
                    xml = _box_xml(line, shape_id=order, page_width=width_pt, page_height=height_pt)
                    if xml:
                        holder._p.append(parse_xml(xml))
            if progress is not None:
                progress(int((index + 1) * 100 / total))
        stream = io.BytesIO()
        docx.save(stream)
        target.write_bytes(stream.getvalue())
    finally:
        document.close()


def build_page_image_docx(
    source: Path,
    target: Path,
    dpi: int = int(_BACKGROUND_DPI),
    progress: Callable[[int], None] | None = None,
    should_abort: Callable[[], bool] | None = None,
) -> None:
    """整页原图落版：每页一张按原页面尺寸锚定的图片，页数严格 1:1。

    这是页数守护的最后一级兜底：当流式重排和固定版式都无法保证页数一致，
    或不值得继续解析的页面，直接保留 PDF 原始页面外观，避免丢页/多页。
    """
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(source))
    try:
        if getattr(document, "needs_pass", False):
            raise ValueError("该 PDF 已加密，无法直接转换")
        docx = Document()
        images = _ImageParts(docx.part)
        total = document.page_count or 1
        order = 0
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
            holder = docx.add_paragraph()
            _shrink(holder)
            pixmap = page.get_pixmap(dpi=dpi, alpha=False)
            order += 1
            _write_picture(
                holder,
                pixmap.tobytes("png"),
                page.rect,
                order,
                behind=True,
                images=images,
            )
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


__all__: Sequence[str] = ("build_fixed_layout", "build_page_image_docx", "is_enabled")
