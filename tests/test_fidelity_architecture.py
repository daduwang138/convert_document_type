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


def test_table_header_pass_applies_to_both_engines():
    """坐标/表单引擎生成的规则明细表也必须能标记跨页重复表头。"""
    chain = FidelityChain()
    header_pass = next(pass_ for pass_ in chain._passes if pass_.name == "table_header")
    assert header_pass.engines == frozenset(EngineKind)


def test_formula_pass_runs_after_text_rescue():
    """被 overlap 丢掉的公式先由文字兜底补回，再转 OMML。"""
    names = [pass_.name for pass_ in FidelityChain()._passes]
    assert names.index("text_rescue") < names.index("formula")


def test_formula_ocr_pass_runs_after_heuristic_formula_pass():
    """OCR 兜底只处理启发式没命中的公式，必须排在 formula 之后。"""
    names = [pass_.name for pass_ in FidelityChain()._passes]
    assert names.index("formula") < names.index("formula_ocr")


def test_deferred_pass_runs_only_when_requested(tmp_path):
    """公式 OCR 可以推迟：先跑其余 pass，之后再单独补跑；一次跑完的结果相同。"""
    calls: list[str] = []

    def record(name: str):
        def apply(_context, _document=None):
            calls.append(name)
            return 0

        return apply

    chain = FidelityChain(
        (
            FidelityPass("formula", frozenset(EngineKind), frozenset(PageKind), record("formula")),
            FidelityPass(
                "formula_ocr", frozenset(EngineKind), frozenset(PageKind), record("formula_ocr")
            ),
        )
    )
    ir = DocumentIR(
        source=tmp_path / "a.pdf",
        pages=(PageIR(0, 595, 842, PageKind.BODY, 0.0, 1, 0, 0, 0.0, 1, ()),),
    )
    context = FidelityContext(tmp_path / "a.docx", ir.source, ir, EngineKind.PDF2DOCX)

    assert [r.pass_name for r in chain.run(context, include_deferred=False)] == ["formula"]
    assert [r.pass_name for r in chain.run_deferred(context)] == ["formula_ocr"]
    assert calls == ["formula", "formula_ocr"]

    calls.clear()
    assert [r.pass_name for r in chain.run(context)] == ["formula", "formula_ocr"]
    assert calls == ["formula", "formula_ocr"]


def test_chain_skips_failing_pass_without_raising(tmp_path):
    """单个 pass 抛异常只记 skipped，不影响后续 pass。"""
    calls: list[str] = []

    def boom(_context, _document=None):
        raise RuntimeError("broken pass")

    def ok(_context, _document=None):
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


def test_chain_saves_once_after_all_passes(tmp_path, monkeypatch):
    """共享会话：多个 pass 的改动共用一次落盘，且都留在产物里。

    这锁住的是性能口径——11 个 pass 各开/存一次 DOCX，25 MB 产物的解包重打包
    就要 7 秒以上；一旦有人把某个 pass 改回「自己 Document(path) + save(path)」，
    save 次数会变多、前序 pass 的改动也可能被后一次加载覆盖掉。
    """
    from docx import Document
    from docx.document import Document as DocumentObject

    path = tmp_path / "shared.docx"
    created = Document()
    created.add_paragraph("原始段落")
    created.save(str(path))

    saves: list[str] = []
    original_save = DocumentObject.save

    def counting_save(self, target):  # noqa: ANN001 - 与 python-docx 签名一致
        saves.append(str(target))
        return original_save(self, target)

    monkeypatch.setattr(DocumentObject, "save", counting_save)

    def add_first(_context, document=None):
        document.add_paragraph("第一处改动")
        return 1

    def add_second(_context, document=None):
        document.add_paragraph("第二处改动")
        return 1

    chain = FidelityChain(
        (
            FidelityPass("first", frozenset(EngineKind), frozenset(PageKind), add_first),
            FidelityPass("second", frozenset(EngineKind), frozenset(PageKind), add_second),
        )
    )
    ir = DocumentIR(
        source=path,
        pages=(PageIR(0, 595, 842, PageKind.BODY, 0.0, 1, 0, 0, 0.0, 1, ()),),
    )
    results = chain.run(FidelityContext(path, path, ir, EngineKind.PDF2DOCX))

    assert [result.changed for result in results] == [1, 1]
    assert len(saves) == 1, "多个 pass 应只落盘一次"
    texts = [paragraph.text for paragraph in Document(str(path)).paragraphs]
    assert texts == ["原始段落", "第一处改动", "第二处改动"]


def test_pass_without_changes_does_not_touch_file(tmp_path):
    """全部 pass 都没改动时不应写盘（避免无意义地重打包大文件）。"""
    from docx import Document

    path = tmp_path / "untouched.docx"
    Document().save(str(path))
    before = path.stat().st_mtime_ns

    chain = FidelityChain(
        (FidelityPass("noop", frozenset(EngineKind), frozenset(PageKind), lambda _c, _d=None: 0),)
    )
    ir = DocumentIR(
        source=path,
        pages=(PageIR(0, 595, 842, PageKind.BODY, 0.0, 1, 0, 0, 0.0, 1, ()),),
    )
    chain.run(FidelityContext(path, path, ir, EngineKind.PDF2DOCX))
    assert path.stat().st_mtime_ns == before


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
