"""固定版式引擎（原始版式）测试：页数严格对齐、文字可检索、坐标锚定、字体落回。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_pdf(path: Path, pages: int = 2) -> None:
    import pymupdf

    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page(width=400, height=500)
        page.insert_text((40, 80), f"Page {index + 1} heading", fontsize=18)
        page.insert_text((40, 120), "Body text line", fontsize=11)
        page.draw_rect(pymupdf.Rect(40, 140, 360, 200), color=(1, 0, 0), width=1)
    document.save(str(path))
    document.close()


def _all_text(document) -> str:
    from docx.oxml.ns import qn

    return "\n".join(node.text or "" for node in document.element.body.iter(qn("w:t")))


def test_fixed_layout_keeps_page_count_and_text(tmp_path):
    from docx import Document

    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_fixed_layout

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "out.docx"
    build_fixed_layout(pdf, target)

    document = Document(str(target))
    assert len(document.sections) == 2
    text = _all_text(document)
    assert "Page 1 heading" in text
    assert "Page 2 heading" in text
    assert "Body text line" in text
    # 页面尺寸照抄 PDF（400x500 pt）
    section = document.sections[0]
    assert abs(section.page_width.pt - 400) < 1
    assert abs(section.page_height.pt - 500) < 1


def test_fixed_layout_uses_floating_boxes(tmp_path):
    """每行一个浮动文本框：锚定页面坐标，且正文流不因此推进分页。"""
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_fixed_layout

    pdf = tmp_path / "one.pdf"
    _make_pdf(pdf, pages=1)
    target = tmp_path / "out.docx"
    build_fixed_layout(pdf, target)

    document = Document(str(target))
    anchored = list(document.element.body.iter(qn("wp:anchor")))
    text_anchors = [node for node in anchored if node.find(".//" + qn("w:txbxContent")) is not None]
    assert len(text_anchors) >= 2, "每个文本行应写成一个浮动文本框"
    offsets = [
        int(node.find(".//" + qn("wp:positionV") + "/" + qn("wp:posOffset")).text)
        for node in text_anchors
    ]
    assert all(offset >= 0 for offset in offsets)
    # 标题基线在 y=80 附近，行高 18pt：框顶应落在 60~85pt
    top_pt = min(offsets) / 12700
    assert 55 <= top_pt <= 90
    # 文本必须是真文字（在 txbxContent 里），不是图片
    assert list(document.element.body.iter(qn("w:txbxContent")))


def test_fixed_layout_picture_shape_ids_unique(tmp_path):
    """多张锚定图片的 docPr id 必须唯一，且不能走 python-docx 的整文 XPath 取号。"""
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_fixed_layout

    pdf = tmp_path / "pictures.pdf"
    _make_pdf(pdf, pages=3)
    target = tmp_path / "out.docx"
    build_fixed_layout(pdf, target)

    document = Document(str(target))
    ids = [node.get("id") for node in document.element.body.iter(qn("wp:docPr"))]
    assert len(ids) >= 3, "每页矢量图形应落成一张锚定背景图"
    assert len(ids) == len(set(ids))


def test_fixed_layout_renders_vector_art_background(tmp_path):
    """固定版式必须把矢量框线/底图落成背景图；否则表格只剩飘着的文字、看起来没保留版式。"""
    import zipfile

    import pymupdf
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_fixed_layout

    pdf = tmp_path / "vector.pdf"
    source = pymupdf.open()
    page = source.new_page(width=300, height=400)
    page.insert_text((40, 60), "Table cell", fontsize=12)
    page.draw_rect(pymupdf.Rect(30, 40, 270, 120), color=(0, 0, 0), width=1)
    assert not page.get_images(full=True), "样本只有矢量图形，没有位图"
    source.save(str(pdf))
    source.close()

    target = tmp_path / "out.docx"
    build_fixed_layout(pdf, target)

    with zipfile.ZipFile(target) as archive:
        media = [name for name in archive.namelist() if name.startswith("word/media/")]
    assert media, "矢量框线页必须写入一张背景图"
    document = Document(str(target))
    assert len(list(document.element.body.iter(qn("a:blip")))) >= 1
    assert "Table cell" in _all_text(document)


def test_normalized_png_keeps_standard_png_unchanged():
    """内存中的标准 RGB PNG 不再解像素重压，避免大图反复编码拖慢固定版式。"""
    import io

    from PIL import Image

    from convert_tool.infrastructure.converters.pdf_fixed_layout import _normalized_png

    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(buffer, format="PNG")
    blob = buffer.getvalue()
    assert _normalized_png(blob) is blob


def test_normalized_png_reencodes_jpeg_docx_cannot_parse():
    """没有 JFIF 头的灰度 JPEG（PDF 里常见）python-docx 会拒收，必须转成可识别的 PNG。"""
    import io

    from docx.image.exceptions import UnrecognizedImageError
    from docx.image.image import Image as DocxImage
    from PIL import Image

    from convert_tool.infrastructure.converters.pdf_fixed_layout import _normalized_png

    buffer = io.BytesIO()
    Image.new("L", (8, 8), 128).save(buffer, format="JPEG")
    blob = buffer.getvalue()
    assert blob[2:4] == b"\xff\xe0"
    segment_length = int.from_bytes(blob[4:6], "big")
    without_jfif = blob[:2] + blob[4 + segment_length :]
    with pytest.raises(UnrecognizedImageError):
        DocxImage.from_file(io.BytesIO(without_jfif))

    normalized = _normalized_png(without_jfif)
    assert normalized is not None
    assert normalized.startswith(b"\x89PNG")
    DocxImage.from_file(io.BytesIO(normalized))


def test_fixed_layout_toggle_reads_env(monkeypatch):
    from convert_tool.infrastructure.converters.pdf_fixed_layout import is_enabled

    monkeypatch.delenv("CONVERT_PDF_FIXED_LAYOUT", raising=False)
    assert is_enabled() is False
    monkeypatch.setenv("CONVERT_PDF_FIXED_LAYOUT", "1")
    assert is_enabled() is True
    monkeypatch.setenv("CONVERT_PDF_FIXED_LAYOUT", "off")
    assert is_enabled() is False


def test_converter_uses_fixed_layout_when_enabled(tmp_path, monkeypatch):
    """开关打开时，转换链路走固定版式：2 页进、2 页出。"""
    from docx import Document

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "out.docx"
    monkeypatch.setenv("CONVERT_PDF_FIXED_LAYOUT", "1")

    converter = PdfToDocxConverter(scanned_fallback=None, max_pages=50)
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    converter.convert(ConversionContext(key=key, source_path=pdf, target_path=target))

    document = Document(str(target))
    assert len(document.sections) == 2
    assert "Page 2 heading" in _all_text(document)


@pytest.mark.parametrize("pages", [1])
def test_fixed_layout_single_page_stays_single_page(tmp_path, pages):
    """回归：pdf2docx 会把 1 页挤成 2 页，固定版式必须保持 1 页。"""
    from docx import Document

    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_fixed_layout

    pdf = tmp_path / "one.pdf"
    _make_pdf(pdf, pages=pages)
    target = tmp_path / "out.docx"
    build_fixed_layout(pdf, target)
    assert len(Document(str(target)).sections) == pages


def test_fixed_layout_maps_embedded_font_names(tmp_path):
    """内嵌字体名（子集前缀 + 怪名字）必须落回系统字体，不能原样写进 DOCX。"""
    import pymupdf
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_fixed_layout

    pdf = tmp_path / "font.pdf"
    document = pymupdf.open()
    page = document.new_page(width=300, height=200)
    page.insert_text((20, 60), "subset font sample", fontsize=10, fontname="tiro")
    document.save(str(pdf))
    document.close()

    target = tmp_path / "out.docx"
    build_fixed_layout(pdf, target)
    fonts = {
        node.get(qn("w:ascii")) for node in Document(str(target)).element.body.iter(qn("w:rFonts"))
    }
    assert fonts
    assert fonts <= {
        "Arial",
        "Times New Roman",
        "Courier New",
        "Cambria Math",
        "Calibri",
        "Cambria",
        "Segoe UI Symbol",
        "SimSun",
        "Microsoft YaHei",
    }


def _span(text: str, font: str = "NimbusRomNo9L-Regu", size: float = 10.0) -> dict:
    return {"text": text, "font": font, "size": size, "flags": 0, "color": 0}


def test_span_segments_splits_math_symbols_times_lacks():
    """Times 没有 `∥ ∈ ↦` 的字形，要单独切成 Cambria Math，避免 Word 自行 fallback。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import (
        _MATH_FALLBACK,
        _span_segments,
    )

    segments = _span_segments(_span("ab∥cd"))
    assert [text for text, _ in segments] == ["ab", "∥", "cd"]
    assert segments[1][1] == _MATH_FALLBACK
    assert segments[0][1] == "Times New Roman"


def test_span_segments_keeps_chinese_and_decorations():
    """中文与装饰方块不参与切分：它们的度量表是近似值，切了只会让行宽偏离。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _span_segments

    for text in ("中文正文", "■ 项目符号", "“引号”——破折号"):
        segments = _span_segments(_span(text, font="SimSun"))
        assert len(segments) == 1
        assert segments[0][0] == text


def test_span_segments_leaves_text_with_full_glyph_coverage():
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _span_segments

    segments = _span_segments(_span("f(x)=x+1"))
    assert len(segments) == 1
    assert segments[0][1] == "Times New Roman"


@pytest.mark.parametrize(
    ("text", "cjk", "expected"),
    [
        ("中文正文", True, 4),
        ("“十五五”", True, 5),  # 中文语境下引号是全角，这是中文报告行宽偏差的主因
        ("“十五五”", False, 3),  # 西文 span 里引号仍是半角
        ("（上接1版）", True, 5),  # 两个全角括号 + 三个汉字，数字不算
        ("共4.7%", True, 1),
        ("。、〈〉", True, 4),
        ("test 123", True, 0),
    ],
)
def test_wide_char_count(text, cjk, expected):
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _wide_char_count

    assert _wide_char_count(text, cjk) == expected


def _line(spans: list[dict]) -> dict:
    return {"spans": spans, "bbox": (72.0, 72.0, 300.0, 86.0), "dir": (1.0, 0.0)}


def test_span_position_reads_superscript_offset():
    """上标按「行基线 − span 基线」写成 w:position，单位 half-points。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import (
        _line_baseline,
        _span_position,
    )

    main = _span("E = mc", size=12.0)
    main["origin"] = (72.0, 84.0)
    sup = _span("2", size=8.6)
    sup["origin"] = (110.0, 78.0)  # 比正文基线高 6 pt
    line = _line([main, sup])

    assert _line_baseline(line) == 84.0
    assert _span_position(sup, 84.0, 12.0) == 12  # 6 pt → 12 half-points
    assert _span_position(main, 84.0, 12.0) is None


def test_span_position_reads_subscript_and_ignores_noise():
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _span_position

    sub = _span("i", size=8.4)
    sub["origin"] = (110.0, 86.8)  # 低于基线 2.8 pt
    assert _span_position(sub, 84.0, 12.0) == -6

    # 偏移不到 0.08 em：属基线抖动，不写
    tiny = _span("x", size=8.4)
    tiny["origin"] = (110.0, 84.6)
    assert _span_position(tiny, 84.0, 12.0) is None

    # 与主字号相当：这一行本来就是小字第（脚注行/图内标签），不是上下标
    same = _span("note", size=11.8)
    same["origin"] = (110.0, 78.0)
    assert _span_position(same, 84.0, 12.0) is None


def test_line_paragraph_disables_autospace_at_cjk_latin_boundaries():
    """固定版式文本框关闭中英自动间距，避免回转渲染时行宽被多撑出空格。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _line_paragraph_xml

    xml = _line_paragraph_xml(_line([_span("2023年提高5.5个百分点。", font="FZBSK--GBK1-0")]))
    assert '<w:autoSpaceDE w:val="0"/>' in xml
    assert '<w:autoSpaceDN w:val="0"/>' in xml


@pytest.mark.skipif(
    not Path(r"C:\Windows\Fonts\simkai.ttf").exists(),
    reason="需要本机 KaiTi 字体文件才能度量凯体西文宽度",
)
def test_cjk_font_ascii_width_compensates_footnote_tracking():
    """凯体/宋体 run 内的ASCII括号和数字按真实字体宽度补字距，避免脚注行宽 +11%。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _line_compensation

    line = {
        "bbox": (290.2, 1038.5, 354.3, 1048.1),
        "spans": [
            {
                "text": "[23]见注释[11]。",
                "font": "FZKTJW--GB1-0",
                "size": 8.82,
                "flags": 0,
                "color": 0,
                "bbox": (290.2, 1038.5, 354.3, 1048.1),
            }
        ],
    }
    tracking, _scale = _line_compensation(line)
    assert tracking <= -8
    assert tracking >= -36


def test_line_compensation_uses_half_point_rounded_render_size():
    """8.82pt 在 DOCX 里会落成 9pt（18 半磅），自然宽按 9pt 算，不能多补 7tw。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _line_compensation

    line = {
        "bbox": (0.0, 0.0, 18.0, 10.0),
        "spans": [
            {
                "text": "汉字",
                "font": "FZKTJW--GB1-0",
                "size": 8.82,
                "flags": 0,
                "bbox": (0.0, 0.0, 18.0, 10.0),
            }
        ],
    }
    assert _line_compensation(line) == (0, 0)


def test_span_segments_splits_latex_extension_delimiters():
    """LaTeX 可伸缩花括号/方括号分段属于杂项技术符号，也要切到 Cambria Math。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import (
        _MATH_FALLBACK,
        _span_segments,
    )

    segments = _span_segments(_span("⎫", font="LMMathExtension10-Regular", size=9.96))
    assert segments == [("⎫", _MATH_FALLBACK)]


def test_line_compensation_scales_single_lmmat_letter():
    """LMMathItalic 单字母按源 bbox 做水平缩放，避免 t/j/i 行宽短 25%–38%。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _line_compensation

    line = {
        "bbox": (260.0, 152.4, 263.1, 160.0),
        "spans": [
            {
                "text": "t",
                "font": "LMMathItalic8-Regular",
                "size": 7.97,
                "flags": 0,
                "color": 0,
            }
        ],
    }
    tracking, scale = _line_compensation(line)
    assert tracking == 0
    assert 130 <= scale <= 145


@pytest.mark.skipif(
    not Path(r"C:\Windows\Fonts\cambria.ttc").exists(),
    reason="需要本机 Cambria Math 字体文件才能度量花括号分段宽度",
)
def test_line_compensation_scales_single_math_delimiter():
    """单字符数学扩展花括号没有字间空隙，按源 bbox/字体宽度做水平缩放。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _line_compensation

    line = {
        "bbox": (276.7, 403.3, 285.5, 413.3),
        "spans": [
            {
                "text": "⎫",
                "font": "LMMathExtension10-Regular",
                "size": 9.96,
                "flags": 0,
                "color": 0,
            }
        ],
    }
    tracking, scale = _line_compensation(line)
    assert tracking == 0
    assert 120 <= scale <= 140


@pytest.mark.skipif(
    not Path(r"C:\Windows\Fonts\times.ttf").exists(),
    reason="需要本机 Times New Roman 字体文件才能验证符号真实度量",
)
def test_measure_font_uses_real_times_symbol_metrics():
    """base14 Times 把 ≥/≤ 度量退化成 1 em，必须读真实 Times New Roman 字体文件。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _measure_font

    width = _measure_font("Times New Roman").text_length("≥", fontsize=10)
    assert 5.0 < width < 6.0


def test_trim_line_padding_spaces_uses_rawdict_visible_bounds():
    """行首/行尾填充空格裁掉，文本框与行宽收缩到可见字形范围。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import (
        _trim_line_padding_spaces,
    )

    blocks = [
        {
            "type": 0,
            "lines": [
                {
                    "bbox": (100.0, 0.0, 130.0, 10.0),
                    "spans": [
                        {
                            "text": "  甲乙  ",
                            "font": "SimSun",
                            "size": 10.0,
                            "flags": 0,
                            "bbox": (100.0, 0.0, 130.0, 10.0),
                        }
                    ],
                }
            ],
        }
    ]
    raw_blocks = [
        {
            "type": 0,
            "lines": [
                {
                    "spans": [
                        {
                            "chars": [
                                {
                                    "c": " ",
                                    "bbox": (100.0, 0.0, 103.0, 10.0),
                                    "origin": (100.0, 8.0),
                                },
                                {
                                    "c": " ",
                                    "bbox": (103.0, 0.0, 106.0, 10.0),
                                    "origin": (103.0, 8.0),
                                },
                                {
                                    "c": "甲",
                                    "bbox": (106.0, 0.0, 116.0, 10.0),
                                    "origin": (106.0, 8.0),
                                },
                                {
                                    "c": "乙",
                                    "bbox": (116.0, 0.0, 126.0, 10.0),
                                    "origin": (116.0, 8.0),
                                },
                                {
                                    "c": " ",
                                    "bbox": (126.0, 0.0, 128.0, 10.0),
                                    "origin": (126.0, 8.0),
                                },
                                {
                                    "c": " ",
                                    "bbox": (128.0, 0.0, 130.0, 10.0),
                                    "origin": (128.0, 8.0),
                                },
                            ]
                        }
                    ]
                }
            ],
        }
    ]
    _trim_line_padding_spaces(blocks, raw_blocks)
    line = blocks[0]["lines"][0]
    assert line["spans"][0]["text"] == "甲乙"
    assert line["bbox"] == (106.0, 0.0, 126.0, 10.0)
    assert line["spans"][0]["bbox"] == (106.0, 0.0, 126.0, 10.0)
