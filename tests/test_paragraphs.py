"""P1-05 段落合并库模块与段落切分 F1 指标单元测试。"""

from __future__ import annotations

from pathlib import Path

from convert_tool.infrastructure.document_ir.model import (
    Box,
    CharBox,
    DocumentModel,
    Evidence,
    Line,
    Page,
    Paragraph,
    ParagraphRole,
    Region,
    RegionType,
    Source,
    model_from_dict,
    model_to_dict,
)
from convert_tool.infrastructure.document_ir.paragraphs import (
    group_line_indices,
    group_lines_into_paragraphs,
    lines_to_paragraph,
    merge_document_paragraphs,
    merge_page_paragraphs,
)
from tools.eval_paragraphs import (
    _write_paragraphs_docx,
    extract_page_pseudo_gt,
    paragraph_f1,
)


def _make_line(
    text: str,
    x0: float,
    y0: float,
    x1: float,
    *,
    baseline: float | None = None,
    size: float = 10.0,
    font: str = "TimesNewRomanPSMT",
    source: Source = Source.TEXT_LAYER,
    size_is_estimated: bool = False,
) -> Line:
    n = max(1, len(text))
    w = (x1 - x0) / n
    by = baseline if baseline is not None else y0 + size
    chars = tuple(
        CharBox(
            text=ch,
            box=Box(x0 + i * w, y0, x0 + (i + 1) * w, y0 + size * 1.2),
            origin=(x0 + i * w, by),
            source=source,
            font=font,
            size=size,
            confidence=0.95 if source is Source.OCR else None,
            size_is_estimated=size_is_estimated,
        )
        for i, ch in enumerate(text)
    )
    return Line(chars=chars)


def test_full_line_and_short_last_line_merge_without_newline() -> None:
    # 栏左缘 50，右缘 450，宽 400；第 1 行满宽，第 2 行为段末短行。
    lines = [
        _make_line("这是一个完整的正文段落第一行文字内容排列紧凑", 50, 100, 450, baseline=112),
        _make_line("第二行只写到一半就结束。", 50, 116, 190, baseline=128),
        _make_line("　　新的段落从这里缩进开始接着写正文", 70, 132, 450, baseline=144),
        _make_line("新的段落第二行继续排列到满宽度四百点左右位置", 50, 148, 450, baseline=160),
    ]
    groups = group_line_indices(lines, role=ParagraphRole.BODY)
    assert groups == [[0, 1], [2, 3]]

    p = lines_to_paragraph(lines[:2], page=0, body_left=50.0)
    assert "\n" not in p.text and "\r" not in p.text
    assert p.text == "这是一个完整的正文段落第一行文字内容排列紧凑第二行只写到一半就结束。"
    assert all("\n" not in r.text and "\r" not in r.text for r in p.runs)
    assert p.role is ParagraphRole.BODY and p.level == 0
    assert p.provenance.evidence is Evidence.RULE and p.provenance.page == 0


def test_english_wrap_hyphenation_and_cjk_latin_spacing() -> None:
    l1 = _make_line("Machine learning trans-", 50, 100, 450, baseline=112)
    l2 = _make_line("formation powers 人工智能", 50, 116, 450, baseline=128)
    l3 = _make_line("技术 using Python 3.12", 50, 132, 200, baseline=144)
    p = lines_to_paragraph([l1, l2, l3], page=0)
    assert p.text == "Machine learning transformation powers 人工智能技术 using Python 3.12"
    assert "\n" not in p.text


def test_hard_breaks_for_font_size_gap_and_baseline_order() -> None:
    # 基线间距正常但字号突变
    l1 = _make_line("普通正文的字号是十点整左右保持不变", 50, 100, 450, baseline=112)
    l2 = _make_line("下一行突然变成更大字号标题", 50, 118, 250, baseline=131, size=15)
    # 行距远大于典型行距
    l3 = _make_line("大间距之后的独立说明文字内容", 50, 170, 300, baseline=184)
    # 基线倒置/重叠
    l4 = _make_line("重叠在上一行上的文字碎片", 50, 180, 250, baseline=172)
    groups = group_line_indices([l1, l2, l3, l4])
    assert len(groups) == 4


def test_list_hanging_indent_and_new_bullet_items() -> None:
    # 悬挂缩进列表：首行从 x=50 开始带符号，正文续行从 x=70 开始，与首行文字对齐
    lines = [
        _make_line("• 第一条列表项目的完整说明文字写到这里才", 50, 100, 450, baseline=112),
        _make_line("接近右侧边界但还没有结束需要继续换行", 70, 116, 450, baseline=128),
        _make_line("到这里结束。", 70, 132, 140, baseline=144),
        _make_line("• 第二条列表项目从头开始编号独立成段", 50, 148, 450, baseline=160),
        _make_line("第二条的续行同样向左缩进到悬挂位置写下去", 70, 164, 450, baseline=176),
    ]
    groups = group_line_indices(lines, role=ParagraphRole.BODY)
    assert groups == [[0, 1, 2], [3, 4]]


def test_ocr_estimated_size_tolerance_merges_same_paragraph() -> None:
    # OCR 字号估算抖动 1.4pt 不应像文本层那样轻易切碎同一段落
    l1 = _make_line(
        "扫描件第一行估算字号十点一左右内容很多",
        50,
        100,
        450,
        baseline=112,
        size=10.1,
        source=Source.OCR,
        size_is_estimated=True,
    )
    l2 = _make_line(
        "扫描件第二行估算字号十一点五接着上面写",
        50,
        116,
        450,
        baseline=128,
        size=11.5,
        source=Source.OCR,
        size_is_estimated=True,
    )
    l3 = _make_line(
        "扫描件段末短行到此为止。",
        50,
        132,
        180,
        baseline=144,
        size=10.4,
        source=Source.OCR,
        size_is_estimated=True,
    )
    groups = group_line_indices([l1, l2, l3], role=ParagraphRole.BODY)
    assert groups == [[0, 1, 2]]


def test_run_styles_are_preserved_and_coalesced() -> None:
    font_bold = "TimesNewRomanPS-BoldMT"
    l1 = Line(
        chars=_make_line("BoldPart ", 50, 100, 260, baseline=112, font=font_bold).chars
        + _make_line("plain", 260, 100, 450, baseline=112).chars
    )
    l2 = Line(
        chars=_make_line("MoreBold", 50, 116, 200, baseline=128, font=font_bold).chars
        + _make_line(" tail", 200, 116, 360, baseline=128).chars
    )
    p = lines_to_paragraph([l1, l2], page=2)
    assert p.text == "BoldPart plain MoreBold tail"
    assert [r.text for r in p.runs] == ["BoldPart ", "plain ", "MoreBold", " tail"]
    assert [r.bold for r in p.runs] == [True, False, True, False]

    # 整行都是同一样式时跨行合并成一个 run（连接处无空格时直接拼接）。
    s1 = _make_line("首行粗体文字全部加粗样式", 50, 100, 450, baseline=112, font=font_bold)
    s2 = _make_line("次行同样粗体样式内容", 50, 116, 200, baseline=128, font=font_bold)
    ps = lines_to_paragraph([s1, s2], page=2)
    assert len(ps.runs) == 1 and ps.runs[0].bold
    assert ps.runs[0].text == "首行粗体文字全部加粗样式次行同样粗体样式内容"


def test_merge_page_keeps_non_text_regions_and_one_block_per_region() -> None:
    r_body = Region(
        type=RegionType.BODY,
        box=Box(50, 100, 450, 180),
        evidence=Evidence.RULE,
        confidence=0.9,
        reasons=("geometry body",),
        lines=(
            _make_line("第一段的满宽度第一行文字内容从这里开始排列", 50, 100, 450, baseline=112),
            _make_line("第一段结尾短行。", 50, 116, 160, baseline=128),
            _make_line("　　第二段首行缩进两个汉字宽度再写正文内容", 70, 132, 450, baseline=144),
            _make_line("第二段第二行满宽写到最右侧边界为止", 50, 148, 450, baseline=160),
        ),
    )
    r_table = Region(
        type=RegionType.TABLE,
        box=Box(50, 200, 450, 320),
        evidence=Evidence.RULE,
        confidence=0.8,
        lines=(_make_line("表格内单元格文字", 60, 210, 120),),
    )
    r_formula = Region(
        type=RegionType.FORMULA,
        box=Box(100, 340, 300, 370),
        evidence=Evidence.RULE,
        confidence=0.85,
        lines=(_make_line("E = mc^2", 150, 345, 250),),
    )
    page = Page(index=3, width=595, height=842, regions=(r_body, r_table, r_formula))
    merged = merge_page_paragraphs(page, merge_cross_region=False)
    # 原页未被修改
    assert page.regions[0].block is None and len(page.regions) == 3
    # group_lines_into_paragraphs 与 merge_document_paragraphs 公共接口同样可用
    assert group_lines_into_paragraphs(page.regions[0].lines) == [
        list(page.regions[0].lines[:2]),
        list(page.regions[0].lines[2:]),
    ]
    d_merged = merge_document_paragraphs(DocumentModel(pages=(page,)), merge_cross_region=False)
    assert d_merged.pages[0].regions[0].block is not None and page.regions[0].block is None

    types = [r.type for r in merged.regions]
    assert types == [RegionType.BODY, RegionType.BODY, RegionType.TABLE, RegionType.FORMULA]
    assert isinstance(merged.regions[0].block, Paragraph)
    assert isinstance(merged.regions[1].block, Paragraph)
    assert (
        merged.regions[0].block.text == "第一段的满宽度第一行文字内容从这里开始排列第一段结尾短行。"
    )
    assert (
        merged.regions[1].block.text
        == "　　第二段首行缩进两个汉字宽度再写正文内容第二段第二行满宽写到最右侧边界为止"
        or merged.regions[1].block.text.startswith("第二段首行缩进")
    )
    assert merged.regions[2] is r_table
    assert merged.regions[3].block is not None and hasattr(merged.regions[3].block, "text")

    # 模型往返序列化不丢失段落块与行
    doc = DocumentModel(pages=(merged,))
    doc2 = model_from_dict(model_to_dict(doc))
    assert doc2 == doc


def test_cross_region_merge_heals_split_paragraph() -> None:
    r1 = Region(
        type=RegionType.BODY,
        box=Box(50, 100, 450, 128),
        evidence=Evidence.RULE,
        confidence=0.9,
        lines=(
            _make_line("被几何区域误切开的同一句话前半截写在这里", 50, 100, 450, baseline=112),
            _make_line("后半截接着第一行继续写到接近最右侧", 50, 116, 450, baseline=128),
        ),
    )
    r2 = Region(
        type=RegionType.BODY,
        box=Box(50, 132, 450, 160),
        evidence=Evidence.RULE,
        confidence=0.9,
        lines=(_make_line("剩余的段末文字只有短短一截内容结束", 50, 132, 230, baseline=144),),
    )
    merged = merge_page_paragraphs(Page(index=0, width=595, height=842, regions=(r1, r2)))
    body_paras = [r.block for r in merged.regions if r.type is RegionType.BODY]
    assert len(body_paras) == 1 and isinstance(body_paras[0], Paragraph)


def test_heading_multiline_merge_and_docx_forced_break_ratio(tmp_path: Path) -> None:
    t1 = _make_line("基于多栏几何切分的复杂版面", 150, 60, 445, baseline=80, size=16, font="SimHei")
    t2 = _make_line("文档语义结构还原方法研究", 165, 88, 430, baseline=108, size=16, font="SimHei")
    assert group_line_indices([t1, t2], role=ParagraphRole.HEADING) == [[0, 1]]
    ps = [lines_to_paragraph([t1, t2], page=0, role=ParagraphRole.HEADING)]
    out_docx = tmp_path / "paras.docx"
    info = _write_paragraphs_docx(ps, out_docx)
    assert out_docx.exists()
    assert info["body_paragraphs"] == 1
    assert info["body_paragraphs_with_forced_break"] == 0
    assert info["forced_break_ratio"] == 0.0 and info["pass_lt_010"]


def test_decimal_number_not_misread_as_section_heading() -> None:
    # “25.0%”中的 25.0 是小数而非章节编号 1.2，不能触发新段切分。
    l1 = _make_line(
        "全年一般公共预算收入增长5.2%，其中税收收入增长4.8%，非税收入占比",
        50,
        100,
        450,
        baseline=112,
    )
    l2 = _make_line("25.0%，较差的占0.6%，总体结构保持稳定合理发展。", 50, 116, 450, baseline=128)
    assert group_line_indices([l1, l2]) == [[0, 1]]
    # 真正的章节编号（编号后有空格）仍独立成段
    h = _make_line("3.2 段落合并方法", 50, 100, 210, baseline=112)
    assert group_line_indices([l1, h]) == [[0], [1]]


def test_chinese_first_line_indented_footnote_continues_flush_left() -> None:
    # 中文首行缩进脚注（[3] 起行缩进 2 字符，续行回到栏左缘）不能被当成悬挂列表结束而切错。
    lines = [
        _make_line(
            "国民总收入是指一个国家或地区所有常住单位在一定时期收入", 72, 100, 450, baseline=112
        ),
        _make_line(
            "之和，等于国内生产总值加上来自国外的初次分配收入净额。", 50, 116, 450, baseline=128
        ),
        _make_line(
            "　　[3]国民总收入原称国民生产总值，是反映整体经济的指标", 70, 132, 450, baseline=144
        ),
        _make_line(
            "用于分析国民经济运行态势和居民收入分配变化的基本状况", 50, 148, 450, baseline=160
        ),
    ]
    groups = group_line_indices(lines)
    # 前两行是一段（首行缩进、续行满宽回左）；[3] 行因缩进且上一行句末结束另起新段，最后一行续接不切。
    assert groups == [[0, 1], [2, 3]]


def _gt_lines_of_paras(paras: list[str]) -> list[Line]:
    out: list[Line] = []
    y = 100.0
    for p in paras:
        out.append(_make_line(p, 50, y, 450, baseline=y + 10, size=10.0))
        y += 15.0
    return out


def test_gt_crossfilter_merges_broken_nonterminal_paragraph_fragments() -> None:
    # Acrobat 把同一段从句中劈成两个 <w:p>：前段不以终止标点结尾，后段以小写字母紧接 -> GT 合并为一段。
    l0 = "Alpha beta gamma delta data"  # 25 compact chars，无句号
    l1 = "sets for training models."  # 小写 sets 开头
    l2 = "Second independent paragraph alpha beta gamma."
    l3 = "Second paragraph continuation line here."
    l4 = "Third independent paragraph gamma delta epsilon."
    l5 = "Third paragraph continuation line here."
    l6 = "Fourth independent paragraph zeta theta iota."
    l7 = "Fourth paragraph continuation text here."
    l8 = "Fifth independent paragraph kappa lambda mu."
    l9 = "Fifth paragraph continuation text here."
    lines = _gt_lines_of_paras([l0, l1, l2, l3, l4, l5, l6, l7, l8, l9])
    from tools.eval_paragraphs import _norm_compact

    acro = [
        (_norm_compact(l0), False),
        (_norm_compact(l1), False),  # 被 C1 合并进 l0，不产生 l0->l1 切点
        (_norm_compact(l2 + " " + l3), False),
        (_norm_compact(l4 + " " + l5), False),
        (_norm_compact(l6 + " " + l7), False),
        (_norm_compact(l8 + " " + l9), False),
    ]
    rec, _ = extract_page_pseudo_gt([lines], acro, 0)
    assert rec is not None
    assert 0 in rec["non_breaks"] and 0 not in rec["gt_breaks"]
    assert 1 in rec["gt_breaks"] and 3 in rec["gt_breaks"]


def test_gt_crossfilter_drops_nobreak_on_internal_bracket_items_and_numeric_labels() -> None:
    f1a = "Footnote three text explaining first statistic value."
    f1b = "continues on second line here."
    f2a = "[4]Footnote four text explaining second statistic value."
    f2b = "continues on next line here."
    p3a = "Normal paragraph alpha beta gamma delta epsilon."
    p3b = "Normal paragraph continuation line here."
    p4a = "Another independent paragraph with enough chars."
    p4b = "Another paragraph continuation line here."
    p5a = "Fifth paragraph independent content starts here."
    p5b = "Fifth paragraph continuation line text here."
    p6a = "Sixth paragraph independent content starts here."
    p6b = "Sixth paragraph continuation line text here."
    lines = _gt_lines_of_paras([f1a, f1b, f2a, f2b, "45", p3a, p3b, p4a, p4b, p5a, p5b, p6a, p6b])
    from tools.eval_paragraphs import _norm_compact

    acro = [
        (_norm_compact(f1a + f1b + f2a + f2b), False),  # 一个 <w:p> 内混了多条 [n] 脚注
        (_norm_compact("45"), False),
        (_norm_compact(p3a + " " + p3b), False),
        (_norm_compact(p4a + " " + p4b), False),
        (_norm_compact(p5a + " " + p5b), False),
        (_norm_compact(p6a + " " + p6b), False),
    ]
    rec, _ = extract_page_pseudo_gt([lines], acro, 0)
    assert rec is not None
    # [4] 起行（下标 2）与其上一行的边界在大 <w:p> 内部产生 nobreak 冲突 -> 不评分
    assert 1 not in rec["valid"] and 1 not in rec["non_breaks"]
    # 纯数字刻度行 45（下标 4）两侧边界（3、4）不评分
    assert 3 not in rec["valid"] and 4 not in rec["valid"]


def test_paragraph_f1_metric_and_valid_mask() -> None:
    # pred 在不可评分位置 2 切了段，valid={0,1} 时不计 FP
    m = paragraph_f1({0, 2}, {0}, valid={0, 1})
    assert m["tp"] == 1 and m["fp"] == 0 and m["fn"] == 0
    assert m["precision"] == 1.0 and m["recall"] == 1.0 and m["f1"] == 1.0

    m2 = paragraph_f1({1}, {0, 1}, valid={0, 1, 2})
    assert m2["tp"] == 1 and m2["fp"] == 0 and m2["fn"] == 1
    assert m2["precision"] == 1.0 and m2["recall"] == 0.5
    assert abs(m2["f1"] - 2 / 3) < 0.001


def test_reference_hanging_continuation_with_font_switch_stays_one_paragraph() -> None:
    # 参考文献首行方括号编号、续行悬挂缩进；续行换斜体字（字体族变化）不应拆段。
    lines = [
        _make_line(
            "[1] A. Author, Some long title of the reference continues here",
            50,
            100,
            450,
            baseline=112,
        ),
        _make_line(
            "Journal of Testing, 2024.",
            70,
            116,
            230,
            baseline=128,
            font="TimesNewRomanPS-ItalicMT",
        ),
    ]
    assert group_line_indices(lines, role=ParagraphRole.BODY) == [[0, 1]]


def test_monospace_code_block_lines_stay_one_paragraph() -> None:
    # 等宽字体的代码/JSON 块中，短行与缩进变化是硬换行，不按正文短行切段。
    lines = [
        _make_line("algorithm {", 70, 100, 180, baseline=112, font="LiberationMono"),
        _make_line("let x = inputs.span / 2;", 70, 114, 230, baseline=126, font="LiberationMono"),
        _make_line("rib.span = inputs.span;", 70, 128, 200, baseline=140, font="LiberationMono"),
    ]
    assert group_line_indices(lines, role=ParagraphRole.BODY) == [[0, 1, 2]]
