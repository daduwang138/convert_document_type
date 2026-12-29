"""P1-04 几何区域划分与任意栏数阅读顺序的单元/回归测试（纯数据构造，不依赖外部样本）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from convert_tool.domain.value_objects import (
    CoordinateSpace,
    OcrGeometry,
    OcrLine,
    OcrPage,
)
from convert_tool.infrastructure.document_ir import (
    Box,
    CharBox,
    DocumentModel,
    Evidence,
    Line,
    Page,
    Region,
    RegionType,
    Source,
    build_document_layout,
    chars_from_ocr_line,
    extract_page_layout,
    kendall_tau,
    max_columns_in_bands,
    model_from_dict,
    model_to_dict,
    order_boxes,
    segment_page,
    visual_line_groups,
)
from convert_tool.infrastructure.document_ir.regions import (
    _CN_SECTION_RE,
    _NUM_SUBSECTION_RE,
    _assemble_toc_rows,
    _consolidate_figure_clusters,
    _header_footer,
    _is_caption_line,
    _is_cn_paren_heading,
    _is_formula_line,
    _is_title_like,
    _line_metrics,
    _merge_baseline_fragments,
    _postprocess_formulas,
)


def _make_line(
    text: str,
    x0: float,
    y0: float,
    *,
    char_w: float = 6.0,
    height: float = 12.0,
    size: float = 10.5,
    font: str = "NimbusRomNo9L-Regu",
) -> Line:
    chars = tuple(
        CharBox(
            text=ch,
            box=Box(x0 + i * char_w, y0, x0 + (i + 1) * char_w, y0 + height),
            origin=(x0 + i * char_w, y0 + height - 2.0),
            source=Source.TEXT_LAYER,
            font=font,
            size=size,
        )
        for i, ch in enumerate(text)
    )
    return Line(chars=chars)


def _typed(text: str, x0: float, y0: float, **kw):
    m = _line_metrics(_make_line(text, x0, y0, **kw))
    assert m is not None
    return m


def _region(rtype: RegionType, box: tuple[float, float, float, float], text: str = "") -> Region:
    ln = _make_line(text or "x", box[0], box[1]) if text else None
    return Region(
        type=rtype,
        box=Box(*box),
        evidence=Evidence.RULE,
        confidence=0.9,
        lines=(ln,) if ln else (),
    )


# ---------------------------------------------------------------------------
# 阅读顺序：任意栏数递归 XY-cut、通栏分割、Kendall τ、栏数估计、视觉行归组
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ncols", [2, 3, 4, 5])
def test_order_boxes_ncols_with_spanning_title_and_footer(ncols: int):
    page_w = 200.0 * ncols + 40.0
    boxes: list[Box] = [Box(40, 30, page_w - 40, 55)]  # 0: 通栏标题
    expected: list[int] = [0]
    per_col = 6
    col_boxes: dict[int, list[int]] = {c: [] for c in range(ncols)}
    idx = 1
    for y_row in range(per_col):
        for c in range(ncols):
            x0 = 40 + c * 200 + 8
            # 故意按行交错放入列表，考察栏级重排能力。
            boxes.append(Box(x0, 80 + y_row * 25, x0 + 150, 92 + y_row * 25))
            col_boxes[c].append(idx)
            idx += 1
    for c in range(ncols):
        expected.extend(col_boxes[c])
    boxes.append(Box(250, page_w + 300, 270, page_w + 314))  # 底部页码（远离正文的页脚坐标）
    boxes[-1] = Box(280, 400 + per_col * 25, 300, 412 + per_col * 25)
    expected.append(len(boxes) - 1)

    ordered = order_boxes(boxes, page_width=page_w, page_height=800)
    assert sorted(ordered) == list(range(len(boxes)))
    assert kendall_tau(list(ordered), expected) == 1.0
    assert max_columns_in_bands(boxes[1:-1]) == ncols


def test_order_boxes_peels_isolated_margin_pagenumbers():
    boxes = [Box(290, 10, 302, 22)]  # 孤立页顶页码，远离下方正文
    expected = [0]
    for c in range(2):
        for r in range(5):
            x0 = 50 if c == 0 else 330
            boxes.append(Box(x0, 90 + r * 30, x0 + 200, 104 + r * 30))
    expected.extend(range(1, 6))  # 左栏 5 行
    expected.extend(range(6, 11))  # 右栏 5 行
    ordered = list(order_boxes(boxes, 600, 800))
    assert kendall_tau(ordered, expected) == 1.0


def test_visual_line_groups_orders_subscripts_and_fragments():
    boxes = [
        Box(100, 100, 160, 114),  # 0 主式左
        Box(165, 108, 172, 118),  # 1 下标 k（y 下移仍在同一视觉行）
        Box(178, 100, 260, 114),  # 2 主式右
        Box(100, 150, 260, 164),  # 3 下一行
    ]
    groups = visual_line_groups(boxes)
    flat = [i for g in groups for i in g]
    assert sorted(flat) == [0, 1, 2, 3]
    assert groups[0] == [0, 1, 2]
    assert kendall_tau(flat, [0, 1, 2, 3]) == 1.0


def test_kendall_tau_identity_and_reverse():
    assert kendall_tau([1, 2, 3], [1, 2, 3]) == 1.0
    assert kendall_tau([3, 2, 1], [1, 2, 3]) == -1.0
    with pytest.raises(ValueError):
        kendall_tau([1, 2], [1])


# ---------------------------------------------------------------------------
# 基线碎片合并：跨栏锚点保护、极短碎片、表内不拼
# ---------------------------------------------------------------------------


def test_merge_baseline_fragments_does_not_cross_column_anchor():
    # 右栏 5 行共享 x0=320 形成列起点锚点；左栏右端碎片 x1=300 靠近右栏 x0=320。
    lines = [_make_line(f"左栏第{i}行正文内容", 50, 100 + i * 20, char_w=8) for i in range(5)]
    right_lines = [
        _make_line(f"右栏第{i}行正文内容", 320, 100 + i * 20, char_w=8) for i in range(5)
    ]
    # 在左栏最后一行右端 8pt 处放右栏起点短词（跨锚点时不应拼到左栏）。
    tail = _make_line("right", 312, 180, char_w=6)
    merged = _merge_baseline_fragments([*lines, *right_lines, tail], [])
    texts = [ln.text for ln in merged]
    assert "right" in texts
    assert not any("第4行正文内容right" in t for t in texts)


def test_merge_baseline_fragments_keeps_tall_vertical_lines_separate():
    # 21 行序号堆成的窄竖框（高宽比极大）不应横向/纵向拼进普通正文行。
    tall_chars = tuple(
        CharBox(
            text=str(i % 10),
            box=Box(330, 100 + i * 10, 336, 110 + i * 10),
            origin=(330, 110 + i * 10),
            source=Source.TEXT_LAYER,
            size=9.0,
        )
        for i in range(21)
    )
    tall_line = Line(chars=tall_chars)
    body = _make_line("同一高度的正文行内容", 50, 100, char_w=8)
    merged = _merge_baseline_fragments([tall_line, body], [])
    assert len(merged) == 2


# ---------------------------------------------------------------------------
# 标题、公式、图注、页眉页脚规则（含 P1-04 根因修复回归）
# ---------------------------------------------------------------------------


def test_bold_font_recognizes_medium_and_cmbx_and_titles():
    m = _typed("4.4. Generation Quality and Beyond", 50, 100, font="NimbusRomNo9L-Medi", size=10.5)
    assert m.bold is True
    ok, reason = _is_title_like(m, 10.5)
    assert ok and reason
    m2 = _line_metrics(_make_line("A", 0, 0, font="cmbx10"))
    assert m2 is not None and m2.bold


def test_num_subsection_rejects_chart_tick_5k_and_accepts_cjk_section():
    assert _NUM_SUBSECTION_RE.match("5文档头规范")
    assert not _NUM_SUBSECTION_RE.match("5k ADM")
    assert not _CN_SECTION_RE.match("4.183 舰舰名为珠海舰")
    # 5k ADM 不应被 _is_title_like 当作一级数字标题（字号接近正文且非居中粗体规则）。
    tick = _typed("5k ADM", 430, 330, size=10.0, font="NimbusRomNo9L-Regu")
    ok, _ = _is_title_like(tick, 10.5, page_width=612)
    assert not ok


def test_abstract_and_uppercase_titles():
    assert _is_title_like(_typed("Abstract", 50, 100), 10.5)[0]
    assert _is_title_like(_typed("INVERSE SCATTERING IN MEDIA", 60, 80, size=11), 10.5)[0]


def test_caption_continued_size_limit_1_35_and_colon_table_caption():
    m = _typed("表3 (续)", 218, 44, size=12.6, char_w=12)
    assert _is_caption_line(m, [], [Box(10, 69, 471, 200)], 10.36) is not None
    # 字号超 1.35 倍上限仍不算图注/表题。
    big = _typed("表3 (续)", 218, 44, size=15.0, char_w=12)
    assert _is_caption_line(big, [], [Box(10, 69, 471, 200)], 10.36) is None
    # 带冒号短表题不依赖表框检出。
    colon = _typed("Table 1: Model architecture.", 395, 585, size=9.0)
    assert _is_caption_line(colon, [], [], 10.0) is not None


def test_header_footer_footnote_rules_do_not_swallow_body_or_section_headings():
    # 页底小字脚注 → footer
    foot = _typed("注：本表数据来源于行业抽样调查统计。", 60, 700, size=8.0, char_w=7)
    hf = _header_footer(foot, 792, 10.5, {})
    assert hf is not None and hf[0] is RegionType.FOOTER
    # 页底加粗/编号节标题不能被脚注规则吞掉。
    heading = _typed("3.1 WORLD-MODEL GENERATION", 60, 690, size=9.0, char_w=6, font="cmbx10")
    assert _header_footer(heading, 792, 10.5, {}) is None
    # 页底正文完整句（以 。 收尾且字号接近正文）不判页脚。
    sent = _typed("文档活动类元素组成及其对应关系见表 2。", 32, 698, size=10.5, char_w=10)
    assert _header_footer(sent, 734, 10.5, {}) is None
    # 跨页重复页眉页脚。
    assert _header_footer(_typed("学报 2024", 250, 30), 792, 10.5, {"#": "top"}) is not None


def test_formula_condition_fragments_recognized():
    item = _typed("if G ⊂ A,", 180, 100, font="cmmi10", size=10.5)
    ok, _ = _is_formula_line(item)
    assert ok


def test_postprocess_formulas_merges_tag_and_absorbs_short_math_piece():
    regions = [
        _region(RegionType.FORMULA, (180, 200, 320, 215), "x = a + b"),
        _region(RegionType.FORMULA, (495, 201, 515, 214), "(1)"),
        _region(RegionType.UNDETERMINED, (326, 207, 333, 216), "k"),
        _region(RegionType.BODY, (60, 200, 140, 214), "普通正文词"),  # 远离公式且超宽不吸收
    ]
    out = _postprocess_formulas(regions, body_size=10.5, width=595)
    formulas = [r for r in out if r.type is RegionType.FORMULA]
    assert len(formulas) == 1
    assert formulas[0].box.x1 >= 515 and formulas[0].box.x0 <= 180
    assert any(r.type is RegionType.BODY and r.box.x1 == 140 for r in out)
    assert formulas[0].reasons


# ---------------------------------------------------------------------------
# 目录装配、（一）小节标题、图簇合并、区域端到端划分与持久化
# ---------------------------------------------------------------------------


def test_assemble_toc_rows_on_strong_toc_and_no_false_positive_on_body():
    toc_lines: list[Line] = []
    for i in range(5):
        y = 200 + i * 22
        toc_lines += [
            _make_line(f"{i + 1}.1", 70, y, char_w=5, size=11),
            _make_line(f"章节标题{i + 1}", 130, y, char_w=11, size=11),
            _make_line("." * 30, 230, y, char_w=3, size=11),
            _make_line(f"{i + 3}", 480, y, char_w=6, size=11),
        ]
    merged_lines, toc_boxes = _assemble_toc_rows(toc_lines, [], 800, 595)
    assert len(toc_boxes) == 5
    assert len(merged_lines) == 5
    page = segment_page(index=0, width=595, height=800, lines=toc_lines)
    lists = [r for r in page.regions if r.type is RegionType.LIST]
    assert len(lists) == 5
    # 单行目录区域应横向覆盖标题到页码（含右端页码）。
    assert all(r.box.x1 > 470 for r in lists)

    # 普通正文页（无点线、非编号+右页码结构）不触发目录装配。
    body_lines = [_make_line("普通正文句子内容", 70, 200 + i * 20) for i in range(10)]
    same_lines, boxes2 = _assemble_toc_rows(body_lines, [], 800, 595)
    assert len(boxes2) == 0
    assert len(same_lines) == len(body_lines)


def test_is_cn_paren_heading_distinguishes_heading_from_dense_list():
    heading = _typed("（一）全国掀起空间热潮", 111, 300, size=11, char_w=11, font="cmbx10")
    body_next = _typed(
        "我国可信数据空间蓬勃发展，各地方持续加大政策布局，推动建设。", 111, 320, size=11, char_w=11
    )
    assert _is_cn_paren_heading(heading, [heading, body_next], 11, 595, 842, {}) is True

    dense2 = _typed("（二）第二项具体措施内容", 111, 320, size=11, char_w=11)
    assert _is_cn_paren_heading(heading, [heading, dense2], 11, 595, 842, {}) is False


def test_consolidate_figure_clusters_merges_panels_but_not_across_caption():
    f1 = Box(60, 100, 260, 250)
    f2 = Box(285, 100, 485, 250)
    cap = _typed("Figure 1: Example caption text", 150, 265, size=10)
    merged_same, _ = _consolidate_figure_clusters([f1, f2], [], 10.5, {}, 800)
    assert len(merged_same) == 1  # 面板间距 25pt 且无图注阻隔 → 合并

    mid_cap_box = [Box(60, 100, 200, 180), Box(60, 240, 200, 320)]
    cap_line = _typed("图1 示意图标题", 70, 205, size=10)
    merged_sep, _ = _consolidate_figure_clusters(mid_cap_box, [cap_line], 10.5, {}, 800)
    assert len(merged_sep) == 2
    assert cap.text


def test_segment_page_type_table_preserve_and_seal_priority_and_reasons():
    # 表格框 + 表内文字行不被正文合并吞掉；印章框优先于重叠矢量图框。
    table_box = Box(50, 200, 500, 400)
    cell_lines = [_make_line("单元格文字", 70, 220 + r * 25, char_w=10) for r in range(4)]
    seal_box = Box(380, 560, 470, 650)
    vector_overlap = Box(375, 555, 475, 655)
    page = segment_page(
        index=0,
        width=595,
        height=842,
        lines=cell_lines,
        table_boxes=[table_box],
        vector_figure_boxes=[vector_overlap],
        seal_boxes=[seal_box],
    )
    types = [r.type for r in page.regions]
    assert RegionType.TABLE in types
    assert RegionType.SEAL in types
    assert RegionType.FIGURE not in types  # 重叠小矢量框不覆盖印章
    assert all(r.reasons for r in page.regions)
    # TABLE 区域吸收表内行
    treg = next(r for r in page.regions if r.type is RegionType.TABLE)
    assert len(treg.lines) >= 4


def test_segment_page_tall_vertical_line_undetermined_and_formula_tag_merge():
    # 构造一根细长竖排文字行（15 个字符纵向堆叠，高宽比 > 4.5 且高度 > 60）
    vertical = Line(
        chars=tuple(
            CharBox(
                text=str(i % 10),
                box=Box(25, 200 + i * 11, 33, 211 + i * 11),
                origin=(25, 211 + i * 11),
                source=Source.TEXT_LAYER,
                size=9,
                font="Arial",
            )
            for i in range(15)
        )
    )
    body = [
        _make_line("正文段落内容第一行用于测试布局", 60, 100 + i * 18, char_w=10) for i in range(6)
    ]
    page = segment_page(index=0, width=612, height=792, lines=[*body, vertical])
    assert any(
        r.type is RegionType.UNDETERMINED and r.box.height > r.box.width * 4 for r in page.regions
    )

    # 公式主体与右侧编号合并到同一个 FORMULA 区域
    f_lines = [
        _make_line("x", 200, 300, font="cmmi10", size=11),
        _make_line("= y + 1", 212, 300, font="cmmi10", char_w=7, size=11),
        _make_line("(1)", 490, 300, char_w=5, size=10.5),
    ]
    f_page = segment_page(index=0, width=612, height=792, lines=f_lines)
    f_regs = [r for r in f_page.regions if r.type is RegionType.FORMULA]
    assert len(f_regs) == 1
    assert f_regs[0].box.x1 >= 505


def test_model_round_trip_preserves_columns_reasons_and_lines():
    ln = _make_line("正文内容", 50, 100)
    doc = DocumentModel(
        pages=(
            Page(
                index=0,
                width=595.0,
                height=842.0,
                regions=(
                    Region(
                        RegionType.BODY,
                        Box(50, 100, 200, 114),
                        Evidence.RULE,
                        0.88,
                        reasons=("测试判定理由",),
                        lines=(ln,),
                    ),
                ),
                columns=2,
            ),
        ),
    )
    payload = model_to_dict(doc)
    restored = model_from_dict(payload)
    assert isinstance(restored, DocumentModel)
    assert restored.pages[0].columns == 2
    assert restored.pages[0].regions[0].reasons == ("测试判定理由",)
    assert restored.pages[0].regions[0].lines[0].text == "正文内容"


# ---------------------------------------------------------------------------
# OCR 字符单元与真实 PyMuPDF 页集成冒烟
# ---------------------------------------------------------------------------


def test_chars_from_ocr_line_and_extract_page_layout_ocr(tmp_path):
    import pymupdf

    pdf = tmp_path / "scan_like.pdf"
    doc = pymupdf.open()
    doc.new_page(width=595, height=842)
    doc.save(pdf)
    doc.close()

    d = pymupdf.open(pdf)
    geom = OcrGeometry(render_zoom=2.0, space=CoordinateSpace.PDF_POINT)
    ocr_page = OcrPage(
        page=0,
        boxes=(
            OcrLine("Abstract", (100, 60, 180, 78)),
            OcrLine("这是第一行扫描正文内容用于测试字符单元", (60, 120, 460, 134)),
            OcrLine("这是第二行扫描正文内容用于测试阅读顺序", (60, 146, 460, 160)),
            OcrLine("12", (290, 790, 305, 804)),
        ),
        geometry=geom,
    )
    chars = chars_from_ocr_line(ocr_page.boxes[0], geom)
    assert chars and all(ch.source is Source.OCR and ch.size_is_estimated for ch in chars)

    p = extract_page_layout(d[0], 0, ocr_page=ocr_page)
    assert any(r.type is RegionType.FOOTER for r in p.regions)
    ocr_regions = [r for r in p.regions if r.lines]
    assert ocr_regions
    assert all(all(ch.source is Source.OCR for ch in r.lines[0].chars) for r in ocr_regions)
    assert all(r.reasons for r in ocr_regions)
    d.close()


def test_build_document_layout_smoke_on_generated_pdf(tmp_path: Path):
    import pymupdf

    pdf = tmp_path / "mini.pdf"
    doc = pymupdf.open()
    for pno in range(2):
        page = doc.new_page(width=595, height=842)
        page.insert_text((180, 70), f"Chapter {pno + 1} Title", fontsize=18)
        for i in range(6):
            page.insert_text(
                (60, 130 + i * 20), f"Body line {i + 1} of sample page {pno + 1}.", fontsize=11
            )
        page.insert_text((295, 810), str(pno + 1), fontsize=10)
    doc.save(pdf)
    doc.close()

    model = build_document_layout(pdf)
    assert len(model.pages) == 2
    assert all(isinstance(p, Page) and p.columns >= 1 for p in model.pages)
    assert all(r.reasons for p in model.pages for r in p.regions if r.type is not RegionType.FIGURE)


# ---------------------------------------------------------------------------
# 评测计分工具 score_labels 的口径与边界
# ---------------------------------------------------------------------------


def test_score_labels_threshold_and_missing_labels():
    from tools.eval_regions import score_labels

    sample = [
        {
            "audit_id": i,
            "predicted_type": "body" if i < 90 else "title",
            "region_id": f"r{i}",
            "text": "t",
        }
        for i in range(100)
    ]
    labels_90 = [
        {"audit_id": i, "true_type": "body" if i < 90 else "title", "position_ok": i < 90}
        for i in range(100)
    ]
    res = score_labels(sample, labels_90)
    assert res["count"] == 100 and res["both_accuracy"] == 0.9 and res["pass_90"] is True

    labels_89 = [dict(row) for row in labels_90]
    labels_89[0] = {"audit_id": 0, "true_type": "body", "position_ok": False}
    assert score_labels(sample, labels_89)["pass_90"] is False

    with pytest.raises(ValueError, match="缺少"):
        score_labels(sample, labels_90[:-1])


def test_consolidate_figures_by_caption_multi_group_index_shift() -> None:
    """回归：两个合并组夹一个非候选框时按快照一次性重建，旧 pop(i) 会越界或误删无关框。"""
    from convert_tool.infrastructure.document_ir.regions import (
        _consolidate_figures_by_caption,
        _TypedLine,
    )

    cap_box = Box(0, 700, 600, 712)
    m = _TypedLine(
        line=None, box=cap_box, text="图1 综合示意图", size=10.0, bold=False, math_ratio=0.0
    )
    # cand_idx 排序后为 [0,1]（组1）与 [3,4]（组2），索引 2 是不进入 cand_idx 的无关框 U。
    u_box = Box(280, 20, 330, 40)
    figs = [
        Box(10, 607, 60, 617),
        Box(10, 619, 60, 629),
        u_box,
        Box(500, 690, 560, 700),
        Box(500, 702, 560, 712),
    ]
    out = _consolidate_figures_by_caption(figs, [m], 10.0)
    assert u_box in out
    assert Box(10, 607, 60, 629) in out
    assert Box(500, 690, 560, 712) in out
    assert len(out) == 3
