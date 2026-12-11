"""统一保真架构契约：页面画像 → 引擎选择 → 共享保真链。

这些断言锁住「架构不退化成两条互不相干的路径」：
* 判定基于逐页几何，而不是整份文档关键词；
* 两引擎的选择结果由画像决定且可解释；
* 字体 pass 对两引擎都声明适用（通用路径不能再缺字体保真）；
* 保真链遇到异常 pass 会跳过而不毁掉产物。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from convert_tool.infrastructure.converters.fidelity import (
    DocumentIR,
    EngineKind,
    FidelityChain,
    FidelityContext,
    FidelityPass,
    PageIR,
    PageKind,
    choose_engine,
    profile_document,
)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def test_page_profile_uses_geometry_not_keywords(tmp_path):
    """同样有「发票」二字，没框线也不能判成表单页。"""
    import pymupdf

    path = tmp_path / "no_rules.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 80), "电子发票说明文档", fontsize=12)
    document.save(str(path))
    document.close()

    ir = profile_document(path)
    assert len(ir.pages) == 1
    assert ir.pages[0].kind is not PageKind.FORM
    assert choose_engine(ir).engine is EngineKind.PDF2DOCX


def test_mixed_document_is_not_sent_to_coordinate_engine(tmp_path):
    """混合型文档必须走通用引擎，避免正文被坐标重建吞掉。"""

    pages = (
        PageIR(0, 595, 396, PageKind.FORM, 1.0, 20, 9, 2, 0.6, 8, ()),
        PageIR(1, 595, 842, PageKind.BODY, 0.1, 20, 0, 0, 0.0, 1, ()),
    )
    ir = DocumentIR(source=tmp_path / "mixed.pdf", pages=pages)
    choice = choose_engine(ir)
    assert choice.engine is EngineKind.PDF2DOCX
    assert "非全表单页" in choice.reason


def test_font_pass_applies_to_both_engines():
    """字体是共享 pass：坐标引擎空操作，通用引擎补样式。"""
    chain = FidelityChain()
    font_pass = next(pass_ for pass_ in chain._passes if pass_.name == "font")
    assert font_pass.engines == frozenset(EngineKind)


def test_chain_skips_failing_pass_without_raising(tmp_path):
    """单个 pass 抛异常只记 skipped，不影响后续 pass。"""
    calls: list[str] = []

    def boom(_context):
        raise RuntimeError("broken pass")

    def ok(_context):
        calls.append("ok")
        return 3

    chain = FidelityChain(
        (
            FidelityPass("boom", frozenset(EngineKind), frozenset(PageKind), boom),
            FidelityPass("ok", frozenset(EngineKind), frozenset(PageKind), ok),
        )
    )
    ir = DocumentIR(
        source=tmp_path / "a.pdf",
        pages=(PageIR(0, 595, 842, PageKind.BODY, 0.0, 1, 0, 0, 0.0, 1, ()),),
    )
    context = FidelityContext(tmp_path / "a.docx", ir.source, ir, EngineKind.PDF2DOCX)
    results = chain.run(context)
    assert results[0].ok is False
    assert results[0].skipped == "pass 执行失败"
    assert results[1].changed == 3
    assert calls == ["ok"]


@pytest.mark.skipif(
    not Path("tests/测试文件/电子发票 (6).pdf").is_file(),
    reason="缺少电子发票样本",
)
def test_invoice_profile_and_engine(tmp_path):
    """真实票据应被画像判为表单型并选择坐标重建。"""
    source = Path("tests/测试文件/电子发票 (6).pdf")
    ir = profile_document(source)
    assert ir.all_form
    assert choose_engine(ir).engine is EngineKind.COORDINATE
