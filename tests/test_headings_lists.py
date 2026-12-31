"""P1-06 标题层级与列表识别单元测试。"""

from __future__ import annotations

from convert_tool.infrastructure.document_ir.headings_lists import (
    OutlineItem,
    build_structure_context,
    classify_document_headings_lists,
    classify_page_headings_lists,
    extract_toc_entries,
    is_toc_page,
    list_blocks_on_page,
    outline_items_from_toc,
)
from convert_tool.infrastructure.document_ir.model import (
    Box,
    CharBox,
    DocumentModel,
    Evidence,
    Line,
    ListBlock,
    Page,
    Paragraph,
    ParagraphRole,
    Region,
    RegionType,
    Source,
    model_from_dict,
    model_to_dict,
)

_BOLD_FONT = "TimesNewRomanPS-BoldMT"
_REG_FONT = "TimesNewRomanPSMT"
_HEI_FONT = "SimHei"
_SONG_FONT = "SimSun"


def _make_line(
    text: str,
    x0: float,
    y0: float,
    x1: float,
    *,
    size: float = 10.5,
    font: str = _SONG_FONT,
    pitch: float = 16.0,
) -> Line:
    n = max(1, len(text))
    w = (x1 - x0) / n
    by = y0 + size * 0.9
    chars = tuple(
        CharBox(
            text=ch,
            box=Box(x0 + i * w, y0, x0 + (i + 1) * w, y0 + size * 1.2),
            origin=(x0 + i * w, by),
            source=Source.TEXT_LAYER,
            font=font,
            size=size,
            confidence=None,
            size_is_estimated=False,
        )
        for i, ch in enumerate(text)
    )
    return Line(chars=chars)


def _region(lines: list[Line], rtype: RegionType = RegionType.BODY) -> Region:
    box = lines[0].box
    assert box is not None
    for ln in lines[1:]:
        assert ln.box is not None
        box = box.union(ln.box)
    return Region(
        type=rtype,
        box=box,
        evidence=Evidence.RULE,
        confidence=0.8,
        reasons=("test_fixture",),
        lines=tuple(lines),
    )


def _page(lines: list[Line], rtype: RegionType = RegionType.BODY, index: int = 0) -> Page:
    return Page(index=index, width=595.0, height=842.0, regions=(_region(lines, rtype),))


def _body_run(y: float, prefix: str = "", x1: float = 545.0) -> list[Line]:
    """生成足够撑起正文中位字号统计的正文行。"""

    txt = prefix + "这是一段普通正文文字用来提供稳定的正文中位字号参考基准，"
    return [
        _make_line(txt, 50, y, x1, size=10.5, font=_SONG_FONT),
        _make_line("正文第二行继续排列到满宽度用于模拟真实段落。", 50, y + 16, 545, size=10.5),
    ]


def _all_paras(page: Page) -> list[Paragraph]:
    out: list[Paragraph] = []
    for reg in page.regions:
        if isinstance(reg.block, Paragraph):
            out.append(reg.block)
    return out


def _find_para(page: Page, needle: str) -> Paragraph:
    hits = [p for p in _all_paras(page) if needle in p.text]
    assert len(hits) == 1, f"{needle!r} 命中 {len(hits)} 次: {[p.text for p in hits]}"
    return hits[0]


def test_arabic_dotted_levels_and_not_decimal() -> None:
    lines = [
        _make_line("1 引言", 50, 100, 180, size=14, font=_HEI_FONT),
        *_body_run(124),
        _make_line("1.1 研究背景与意义", 50, 170, 260, size=12, font=_HEI_FONT),
        *_body_run(194),
        _make_line("1.1.1 国内外研究现状", 50, 240, 250, size=10.5, font=_HEI_FONT),
        *_body_run(264),
        # 小数开头正文不应被当作多级编号标题
        _make_line("1.5 个百分点以上的增速反映出需求持续扩张，", 50, 310, 545, size=10.5),
    ]
    page = classify_page_headings_lists(
        _page(lines), context=build_structure_context([_page(lines)])
    )
    assert _find_para(page, "1 引言").level == 1
    assert _find_para(page, "1.1 研究背景").level == 2
    assert _find_para(page, "1.1.1 国内外").level == 3
    assert _find_para(page, "1.5 个百分点").role is ParagraphRole.BODY


def test_outline_takes_priority_over_local_font_size_and_requires_proximity() -> None:
    # 大纲把“Methodology Overview”定为 3 级，虽然该行字号只与正文相近；
    # 页眉同名文字离书签目标坐标很远，不应被当成标题。
    l_head = _make_line("Methodology Overview", 50, 200, 230, size=10.5, font=_BOLD_FONT)
    l_hdr = _make_line("Methodology Overview", 50, 30, 230, size=9, font=_REG_FONT)
    lines = [l_hdr, *_body_run(100), l_head, *_body_run(230)]
    outline = [OutlineItem(level=3, title="Methodology Overview", page_index=0, y=209.0)]
    ctx = build_structure_context([_page(lines)], outline=outline)
    page = classify_page_headings_lists(_page(lines), context=ctx)
    heads = [p for p in _all_paras(page) if p.role is ParagraphRole.HEADING]
    assert len(heads) == 1 and abs(heads[0].provenance.box.y0 - 200) < 2 and heads[0].level == 3

    # raw_toc 纯数据接口（PyMuPDF 返回格式）
    class _Pt:
        y = 209.0

    raw = [[3, "Methodology Overview", 1, {"to": _Pt()}]]
    items = outline_items_from_toc(raw)
    assert items[0].level == 3 and items[0].page_index == 0 and items[0].y == 209.0


def test_toc_page_extraction_and_entry_matching() -> None:
    toc_lines = [
        _make_line("目 录", 260, 70, 335, size=16, font=_HEI_FONT),
        _make_line(
            "第一章 总则 ........................ 1", 60, 120, 540, size=12, font=_SONG_FONT
        ),
        _make_line(
            "一、适用范围 .......................... 2", 82, 146, 540, size=11, font=_SONG_FONT
        ),
        _make_line(
            "二、基本原则 .......................... 3", 82, 172, 540, size=11, font=_SONG_FONT
        ),
        _make_line(
            "第二章 实施要求 ...................... 8", 60, 198, 540, size=12, font=_SONG_FONT
        ),
    ]
    assert is_toc_page(toc_lines, 2) is True
    entries = extract_toc_entries(toc_lines, page_number=2)
    assert len(entries) == 4
    by_title = {e.title: e for e in entries}
    assert by_title["第一章 总则"].level == 1
    assert by_title["一、适用范围"].level == 2
    assert by_title["二、基本原则"].page_num == 3

    # 目录页上的点线条目行本身不应被误判成带前导数字的标题或列表项（“目录”二字本身作为标题合理）
    toc_page = classify_page_headings_lists(
        _page(toc_lines, RegionType.BODY, index=1),
        context=build_structure_context([_page(toc_lines)]),
    )
    for p in _all_paras(toc_page):
        if "......" in p.text:
            assert p.role is ParagraphRole.BODY and p.level == 0
        assert p.role is not ParagraphRole.LIST_ITEM

    # 正文中匹配目录条目的标题继承目录层级
    body_lines = [
        _make_line("二、基本原则", 60, 100, 180, size=10.5, font=_SONG_FONT),
        *_body_run(126),
    ]
    p2 = _page(body_lines, index=3)
    ctx = build_structure_context([p2], toc_entries=entries)
    out = classify_page_headings_lists(p2, context=ctx)
    hp = _find_para(out, "二、基本原则")
    assert hp.role is ParagraphRole.HEADING and hp.level == by_title["二、基本原则"].level


def test_chinese_gongwen_and_chapter_numbering() -> None:
    lines = [
        _make_line("一、总体要求", 50, 100, 170, size=14, font=_HEI_FONT),
        *_body_run(126),
        _make_line("（一）基本原则", 70, 172, 190, size=12, font=_HEI_FONT),
        *_body_run(198),
        _make_line(
            "（二）适用范围应当涵盖所有相关单位与部门。", 70, 244, 545, size=10.5, font=_SONG_FONT
        ),
        _make_line(
            "这是（一）与（二）条目的正文补充说明行内容。", 50, 260, 545, size=10.5, font=_SONG_FONT
        ),
    ]
    page = classify_page_headings_lists(
        _page(lines), context=build_structure_context([_page(lines)])
    )
    assert _find_para(page, "一、总体要求").level == 1
    assert _find_para(page, "（一）基本原则").level == 2
    # 以句号结尾、正文字号且续行的（二）按条目/正文处理而非公文短标题
    assert _find_para(page, "（二）适用范围应当涵盖").role is not ParagraphRole.HEADING


def test_arabic_dotted_under_chapters_levels() -> None:
    lines = [
        _make_line("第1章 绪论", 200, 80, 320, size=16, font=_HEI_FONT),
        _make_line("1.1 背景", 50, 130, 120, size=13, font=_HEI_FONT),
        *_body_run(156),
        _make_line("1.1.1 细节", 50, 200, 130, size=11, font=_HEI_FONT),
    ]
    page = classify_page_headings_lists(
        _page(lines), context=build_structure_context([_page(lines)])
    )
    assert _find_para(page, "第1章 绪论").level == 1
    assert _find_para(page, "1.1 背景").level == 2
    assert _find_para(page, "1.1.1 细节").level == 3


def test_run_in_bold_lead_caption_and_reference_are_not_headings() -> None:
    # 模拟学术正文：粗体短语引导后接常规字体满行，字体整体非粗体
    mixed: list[CharBox] = []
    s1 = "Reconstruction through refraction. "
    s2 = "Refraction breaks the ideal silhouette and produces bright caustics on surrounding surfaces. "
    full = s1 + s2
    for i, ch in enumerate(full):
        mixed.append(
            CharBox(
                text=ch,
                box=Box(50 + i * 3.5, 100, 50 + (i + 1) * 3.5, 112),
                origin=(50 + i * 3.5, 110),
                source=Source.TEXT_LAYER,
                font=_BOLD_FONT if i < len(s1) else _REG_FONT,
                size=10,
                confidence=None,
            )
        )
    lines = [
        _make_line("图 3  光照折射效果对比示意图", 120, 60, 420, size=9, font=_SONG_FONT),
        _make_line(
            "Table 2 | Ablation study on synthetic scenes", 50, 80, 420, size=9, font=_REG_FONT
        ),
        Line(chars=tuple(mixed)),
        _make_line(
            "[12] Smith J, Doe A. A survey on rendering. 2024.",
            50,
            140,
            545,
            size=9.5,
            font=_REG_FONT,
        ),
    ]
    page = classify_page_headings_lists(
        _page(lines), context=build_structure_context([_page(lines)])
    )
    assert all(p.role is not ParagraphRole.HEADING for p in _all_paras(page))
    assert all(p.role is not ParagraphRole.LIST_ITEM for p in _all_paras(page))
    assert "Refraction breaks" in _find_para(page, "Reconstruction").text


def test_bullet_and_numbered_list_items_with_nested_indent() -> None:
    lines = [
        _make_line("•  第一项要点内容简短明了", 50, 100, 260, size=10.5),
        _make_line("•  第二项要点跨行书写后半部分继续补充细节说明内容", 50, 118, 545, size=10.5),
        _make_line("接上一项的悬挂缩进续行内容补充到这里结束。", 70, 136, 545, size=10.5),
        _make_line("（1）嵌套子要点甲", 74, 158, 220, size=10.5),
        _make_line("（2）嵌套子要点乙", 74, 176, 220, size=10.5),
        _make_line("（二）不属于列表", 50, 220, 170, size=13, font=_HEI_FONT),
    ]
    p = _page(lines)
    page = classify_page_headings_lists(p, context=build_structure_context([p]))
    item1 = _find_para(page, "第一项要点")
    item2 = _find_para(page, "第二项要点")
    sub1 = _find_para(page, "（1）嵌套")
    assert item1.role is ParagraphRole.LIST_ITEM and item1.list_level == 0
    assert item2.role is ParagraphRole.LIST_ITEM and item2.list_level == 0
    assert "悬挂缩进续行" in item2.text and "\n" not in item2.text
    assert sub1.role is ParagraphRole.LIST_ITEM and sub1.list_level == 1

    # 只读 ListBlock 聚合：圆点子项与编号子项分块，ordered 属性正确，Region.block 不变
    lbs = list_blocks_on_page(page)
    assert len(lbs) == 2
    assert isinstance(lbs[0], ListBlock) and lbs[0].ordered is False and len(lbs[0].items) == 2
    assert lbs[1].ordered is True and [x.list_level for x in lbs[1].items] == [1, 1]
    for reg in page.regions:
        if reg.type is RegionType.LIST:
            assert isinstance(reg.block, Paragraph)


def test_paragraph_level_list_item_sentences_vs_short_numbered_heading() -> None:
    # 1. We introduce... 长句正文与 1. Introduction 短标题的区分
    lines = [
        _make_line("1. Introduction", 50, 100, 180, size=12, font=_BOLD_FONT),
        _make_line(
            "1. We introduce a new framework that reconstructs scenes from sparse views efficiently.",
            50,
            130,
            545,
            size=10.5,
            font=_REG_FONT,
        ),
        _make_line(
            "2. We evaluate our method on multiple benchmarks and achieve strong results overall.",
            50,
            148,
            545,
            size=10.5,
            font=_REG_FONT,
        ),
    ]
    page = classify_page_headings_lists(
        _page(lines), context=build_structure_context([_page(lines)])
    )
    assert _find_para(page, "1. Introduction").role is ParagraphRole.HEADING
    assert _find_para(page, "1. We introduce").role is ParagraphRole.LIST_ITEM
    assert _find_para(page, "2. We evaluate").role is ParagraphRole.LIST_ITEM


def test_ieee_roman_alpha_numbering_levels() -> None:
    lines = [
        _make_line("I. INTRODUCTION", 200, 80, 360, size=11, font=_REG_FONT),
        *_body_run(108),
        _make_line("A. Motivation and Overview", 50, 152, 230, size=10.5, font=_BOLD_FONT),
        *_body_run(176),
        _make_line("C. Cost", 50, 220, 100, size=10.5, font=_BOLD_FONT),
    ]
    page = classify_page_headings_lists(
        _page(lines), context=build_structure_context([_page(lines)])
    )
    assert _find_para(page, "I. INTRODUCTION").level == 1
    assert _find_para(page, "A. Motivation").level == 2
    assert _find_para(page, "C. Cost").level == 2


def test_author_initial_reference_lines_are_not_lettered_list_items() -> None:
    lines = [
        _make_line(
            "[18] Y. Bai, A. Jones, K. Ndousse, A. Askell, A. Chen, N. DasSarma, D. Drain",
            50,
            100,
            520,
            size=11,
        ),
        _make_line(
            "Z. Hatfield-Dodds, D. Hernandez, T. Hume, S. Johnston, S. Kravec, L. Lovitt",
            50,
            114,
            520,
            size=11,
        ),
        _make_line(
            "C. Olsson, D. Amodei, T. Brown, J. Clark, S. McCandlish", 50, 128, 520, size=11
        ),
    ]
    page = _page(lines)
    out = classify_page_headings_lists(page, context=build_structure_context([page]))
    for para in out.regions:
        block = para.block
        if isinstance(block, Paragraph) and ("Hatfield" in block.text or "Olsson" in block.text):
            assert block.role is not ParagraphRole.LIST_ITEM


def test_wingdings_symbol_bullets_are_list_items() -> None:
    lines = [
        _make_line("\uf0b7  第一项 Wingdings 圆点要点说明", 50, 100, 300, size=11),
        _make_line("\uf06c  第二项实心圆要点说明", 50, 122, 300, size=11),
        _make_line("\uf0b7  第三项圆点要点说明", 50, 144, 300, size=11),
    ]
    p = _page(lines)
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    for t in ("Wingdings 圆点", "第二项实心圆", "第三项圆点"):
        assert _find_para(out, t).role is ParagraphRole.LIST_ITEM


def test_multiline_heading_with_short_trailing_line_merges() -> None:
    # “（一）…成发展”折行到短末行“重点”：即使末行左起点略有偏差也应并成一个完整标题
    lines = [
        _make_line(
            "（一）各国持续深化云计算战略，安全和智能化成发展",
            78,
            100,
            560,
            size=14,
            font=_HEI_FONT,
        ),
        _make_line("重点", 62, 126, 105, size=14, font=_HEI_FONT),
        *_body_run(160),
    ]
    p = _page(lines)
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    h = _find_para(out, "各国持续深化")
    assert h.role is ParagraphRole.HEADING and "重点" in h.text
    # 整页只有一个标题块
    assert sum(1 for x in _all_paras(out) if x.role is ParagraphRole.HEADING) == 1


def test_bare_number_space_english_sentence_start_not_list() -> None:
    lines = [
        _make_line(
            "16 (Tables 4 and 12). At matched head size it achieves lower NLL than",
            50,
            100,
            545,
            size=10.5,
            font=_REG_FONT,
        ),
        _make_line(
            "the posterior mixture and similar tuned FID across benchmarks.",
            50,
            116,
            545,
            size=10.5,
            font=_REG_FONT,
        ),
    ]
    p = _page(lines)
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    assert all(x.role is not ParagraphRole.LIST_ITEM for x in _all_paras(out))
    assert all(x.role is not ParagraphRole.HEADING for x in _all_paras(out))


def test_document_model_serialization_preserves_roles_and_levels() -> None:
    lines = [
        _make_line("2.1 模型结构", 50, 80, 160, size=12, font=_HEI_FONT),
        *_body_run(110),
        _make_line("•  要点甲", 50, 160, 150, size=10.5),
    ]
    p = _page(lines, RegionType.BODY)
    doc = DocumentModel(pages=(p,), source_name="unit.pdf")
    out = classify_document_headings_lists(doc)
    data = model_to_dict(out)
    restored = model_from_dict(data)
    assert isinstance(restored, DocumentModel)
    paras = _all_paras(restored.pages[0])
    assert any(p.role is ParagraphRole.HEADING and p.level == 2 for p in paras)
    assert any(p.role is ParagraphRole.LIST_ITEM for p in paras)
    # 序列化到 JSON 字符串再读回也应完全等价
    import json

    again = model_from_dict(json.loads(json.dumps(data, ensure_ascii=False)))
    assert model_to_dict(again) == data


def _b9(y: float, text: str = "普通正文内容行用于建立稳定的正文中位字号基准九磅字") -> list[Line]:
    return [_make_line(text, 40, y, 540, size=9.0, font=_SONG_FONT)]


def _one_line_region(
    text: str, x0: float, y0: float, x1: float, *, size: float, bold: bool = False
) -> Region:
    return _region(
        [_make_line(text, x0, y0, x1, size=size, font=_HEI_FONT if bold else _SONG_FONT)]
    )


def test_zero_dot_and_date_and_unit_prefix_lines_stay_body() -> None:
    probes = [
        "0. As a result the final average ELOs are quite low.",
        "11 月1 日至15 日期间开展专项调查工作。",
        "8.07 mm on the three Controlled cylinders against 2.63 mm.",
        "95 亿人次",
    ]
    lines = (
        _b9(80)
        + _b9(110)
        + _b9(140)
        + [
            _make_line(t, 40, 170 + i * 26, 480, size=9.0, font=_SONG_FONT)
            for i, t in enumerate(probes)
        ]
        + _b9(300)
        + _b9(330)
    )
    p = _page(lines)
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    for t in probes:
        para = _find_para(out, t[:8])
        assert para.role is ParagraphRole.BODY, f"{t!r} 误判为 {para.role}"


def test_reporter_byline_masthead_appendix_and_footnote_label_stay_body() -> None:
    specs = [
        ("■本报记者 张三", 400, 245, 530, 10.5, True),
        ("CHINA INFORMATION NEWS", 120, 275, 460, 13.0, True),
        ("Appendix", 250, 305, 330, 11.0, True),
        ("Core contributors11", 40, 330, 200, 9.0, True),
        ("国家统计局主管", 40, 355, 200, 10.5, True),
        ("国家统计局主管中国信息报社主办/出版", 40, 380, 320, 10.5, False),
    ]
    lines = (
        _b9(80)
        + _b9(110)
        + _b9(140)
        + [
            _make_line(t, x0, y, x1, size=sz, font=_HEI_FONT if b else _SONG_FONT)
            for t, x0, y, x1, sz, b in specs
        ]
        + _b9(410)
    )
    p = _page(lines)
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    for t, *_ in specs:
        assert _find_para(out, t[:6]).role is ParagraphRole.BODY


def test_dash_subtitle_without_sentence_end_stays_body_while_list_markers_kept() -> None:
    lines = (
        [
            _make_line("深化统计改革重点任务", 40, 60, 300, size=16.0, font=_HEI_FONT),
            _make_line("——新时代统计工作的实践与思考", 60, 85, 420, size=12.0, font=_SONG_FONT),
            _make_line("• 第一项任务要点；", 40, 140, 400, size=9.0, font=_SONG_FONT),
            _make_line("— 第二项补充说明事项；", 40, 170, 400, size=9.0, font=_SONG_FONT),
        ]
        + _b9(230)
        + _b9(260)
    )
    p = _page(lines)
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    assert _find_para(out, "深化统计改革").role is ParagraphRole.HEADING
    assert _find_para(out, "新时代统计工作").role is ParagraphRole.BODY
    assert _find_para(out, "第一项任务").role is ParagraphRole.LIST_ITEM
    assert _find_para(out, "第二项补充").role is ParagraphRole.LIST_ITEM


def test_cn_dunhao_exempt_from_multicolumn_row_suppression() -> None:
    lines = (
        [
            _make_line("一、总体要求", 40, 80, 180, size=10.5, font=_HEI_FONT),
            _make_line("二、重点任务", 220, 80, 360, size=10.5, font=_HEI_FONT),
            _make_line("三、保障措施", 400, 80, 540, size=10.5, font=_HEI_FONT),
        ]
        + _b9(120)
        + _b9(150)
    )
    p = _page(lines)
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    for txt in ("一、总体要求", "二、重点任务", "三、保障措施"):
        assert _find_para(out, txt).role is ParagraphRole.HEADING


def test_medium_big_cjk_nonbold_phrase_promoted_with_digit_and_language_limits() -> None:
    lines = (
        [
            _make_line("研究范围与数据来源说明", 40, 80, 250, size=11.2, font=_SONG_FONT),
            _make_line(
                "2026 年 12 月工作进展报告摘要 2026", 40, 115, 280, size=11.2, font=_SONG_FONT
            ),
            _make_line(
                "English Medium Big Heading Without Number",
                40,
                150,
                340,
                size=11.2,
                font=_SONG_FONT,
            ),
        ]
        + _b9(200)
        + _b9(230)
        + _b9(260)
    )
    p = _page(lines)
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    assert _find_para(out, "研究范围与数据来源说明").role is ParagraphRole.HEADING
    assert _find_para(out, "工作进展报告摘要").role is ParagraphRole.BODY
    assert _find_para(out, "English Medium").role is ParagraphRole.BODY


def test_ladder_matched_bold_big_title_promoted() -> None:
    lines = (
        [
            _make_line("一、顶层章节", 40, 50, 200, size=14.0, font=_HEI_FONT),
            _make_line("（一）次级标题", 40, 85, 180, size=12.0, font=_HEI_FONT),
            _make_line("重要研究结论汇总分析", 40, 120, 220, size=14.0, font=_HEI_FONT),
        ]
        + _b9(170)
        + _b9(200)
        + _b9(230)
    )
    p = _page(lines)
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    para = _find_para(out, "重要研究结论汇总分析")
    assert para.role is ParagraphRole.HEADING


def test_hanging_indent_colon_list_continuation_absorbed_and_readonly_list_block_view() -> None:
    lines = (
        [
            _make_line("• 第一项要点概述如下：", 40, 80, 280, size=9.0, font=_SONG_FONT),
            _make_line("补充细节在下一行继续展开说明", 52, 96, 330, size=9.0, font=_SONG_FONT),
            _make_line("• 第二项要点", 40, 125, 280, size=9.0, font=_SONG_FONT),
        ]
        + _b9(165)
        + _b9(195)
    )
    p = _page(lines)
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    first = _find_para(out, "第一项要点")
    assert first.role is ParagraphRole.LIST_ITEM
    assert "补充细节" in first.text
    before_ids = tuple(id(r.block) for r in out.regions)
    lbs = list_blocks_on_page(out)
    assert len(lbs) == 1 and len(lbs[0].items) == 2 and not lbs[0].ordered
    assert tuple(id(r.block) for r in out.regions) == before_ids
    # Region.block 仍是 Paragraph，未被改写为 ListBlock
    assert all(isinstance(r.block, Paragraph) for r in out.regions if r.block is not None)


def test_cross_region_tight_wrap_tail_demoted_to_body_without_losing_text() -> None:
    r1 = _one_line_region(
        "研究编制十五五时期统计改革发展规划重点方向", 40, 80, 330, size=10.2, bold=True
    )
    # 紧贴上方行框底（y1=92.24）0.86pt 的同字号短尾行
    r2 = _one_line_region("与发展路径分析", 40, 93.1, 195, size=10.2, bold=False)
    bodies = [_region([ln]) for ln in (_b9(130) + _b9(160) + _b9(190))]
    p = Page(index=0, width=595.0, height=842.0, regions=(r1, r2, *bodies))
    out = classify_page_headings_lists(p, context=build_structure_context([p]))
    assert _find_para(out, "研究编制十五五").role is ParagraphRole.HEADING
    tail = _find_para(out, "与发展路径分析")
    assert tail.role is ParagraphRole.BODY
    # 原始字符仍保留在页内段落中，没有因角色改写丢行
    joined = "".join(par.text for par in _all_paras(out))
    assert "与发展路径分析" in joined


def test_dense_title_figure_page_guard_forces_body_without_outline() -> None:
    regs = [
        _one_line_region(
            f"AxisLabel{i}",
            40 + (i % 5) * 100,
            60 + (i // 5) * 30,
            120 + (i % 5) * 100,
            size=9.5,
            bold=True,
        )
        for i in range(32)
    ]
    regs.append(_one_line_region("图中大标签", 40, 40, 160, size=13.0, bold=True))
    for r in regs:
        # 上游把图形页大量文本区标为 TITLE
        object.__setattr__(r, "type", RegionType.TITLE)
    p = Page(index=0, width=595.0, height=842.0, regions=tuple(regs))
    out = classify_page_headings_lists(p, context=build_structure_context([p], outline=()))
    assert not [x for x in _all_paras(out) if x.role is ParagraphRole.HEADING]


def test_wrapped_line_with_number_and_closing_paren_is_not_list_marker() -> None:
    from convert_tool.infrastructure.document_ir.headings_lists import _parse_marker

    assert _parse_marker("4 Argon) to 225 (Claude Opus 4.8).").kind == "none"
    assert _parse_marker("3 Methods").kind == "arabic_space"
