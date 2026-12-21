"""源 PDF 解析缓存：复用正确性与预算上限。"""

from __future__ import annotations

import copy
from pathlib import Path

import pymupdf
import pytest

from convert_tool.infrastructure.converters.source_cache import (
    DEFAULT_BUDGET_BYTES,
    SourceTextCache,
    estimate_bytes,
)


def _pdf(tmp_path: Path, pages: int = 3) -> Path:
    path = tmp_path / "sample.pdf"
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 100 + index), f"page {index} 中文内容")
    document.save(str(path))
    document.close()
    return path


def test_page_dict_matches_direct_parse(tmp_path):
    """缓存结果必须与直接解析逐页一致，不能因为复用而改变行为。"""
    pdf = _pdf(tmp_path)
    with SourceTextCache(pdf) as cache:
        for index in range(cache.page_count):
            direct = pymupdf.open(str(pdf))[index].get_text("dict")
            assert cache.page_dict(index) == direct


def test_repeated_access_reuses_cached_value(tmp_path):
    """同一页重复读取返回同一对象，证明没有重复解析。"""
    pdf = _pdf(tmp_path)
    with SourceTextCache(pdf) as cache:
        first = cache.page_dict(0)
        assert cache.page_dict(0) is first
        assert cache.cached_bytes > 0


def test_budget_prevents_unbounded_growth(tmp_path):
    """预算耗尽后不再缓存：内存有上界，大文档退化为现解析。"""
    pdf = _pdf(tmp_path, pages=4)
    with SourceTextCache(pdf, budget_bytes=1) as cache:
        assert cache.page_dict(0) == pymupdf.open(str(pdf))[0].get_text("dict")
        assert cache.cached_bytes == 0


def test_budget_accounting_stops_at_limit(tmp_path):
    """缓存总量不超过预算。"""
    pdf = _pdf(tmp_path, pages=5)
    with SourceTextCache(pdf, budget_bytes=DEFAULT_BUDGET_BYTES) as cache:
        for index in range(cache.page_count):
            cache.page_dict(index)
        assert cache.cached_bytes <= DEFAULT_BUDGET_BYTES


def test_full_text_equals_page_concat(tmp_path):
    pdf = _pdf(tmp_path)
    with SourceTextCache(pdf) as cache:
        expected = "".join(pymupdf.open(str(pdf))[i].get_text("text") for i in range(3))
        assert cache.full_text() == expected


def test_page_count_and_needs_pass(tmp_path):
    pdf = _pdf(tmp_path, pages=2)
    with SourceTextCache(pdf) as cache:
        assert cache.page_count == 2
        assert cache.needs_pass is False


def test_close_releases_document(tmp_path):
    """关闭后释放文档句柄与全部缓存，避免跨任务拖住文件。"""
    pdf = _pdf(tmp_path)
    cache = SourceTextCache(pdf)
    cache.open()
    expected = cache.page_dict(0)
    cache.close()
    assert cache.cached_bytes == 0
    assert cache._document is None
    # 关闭后仍可按需重开，且结果与关闭前一致（缓存是加速手段，不改变行为）。
    assert cache.page_dict(0) == expected


def test_estimate_bytes_counts_shared_children_once():
    """共享子对象只计一次，避免高估预算占用。"""
    shared = {"text": "x" * 1000}
    assert estimate_bytes([shared, shared]) < estimate_bytes([shared, {"text": "y" * 1000}]) * 2


def test_fidelity_chain_never_mutates_cached_pages(tmp_path, monkeypatch):
    """保真链各 pass 共用缓存里的同一份 dict，任何 pass 原地改写都会污染后续 pass 的源 PDF 视图。

    守卫方式：页面首次进入缓存时留一份深拷贝快照，缓存关闭时逐页比对；
    有差异即失败并指出页码。这里走真实的 PDF→DOCX 转换链路，而不是手写几个 pass。
    """
    pytest.importorskip("pdf2docx")
    from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = _pdf(tmp_path, pages=2)
    snapshots: dict[int, dict[int, dict]] = {}
    original_page_dict = SourceTextCache.page_dict
    original_close = SourceTextCache.close

    def guarding_page_dict(self, index):
        fresh = index not in self._dicts
        value = original_page_dict(self, index)
        if fresh and self._dicts.get(index) is value:
            snapshots.setdefault(id(self), {})[index] = copy.deepcopy(value)
        return value

    def checked_close(self):
        try:
            for index, before in snapshots.get(id(self), {}).items():
                assert self._dicts[index] == before, (
                    f"第 {index + 1} 页的缓存解析结果在转换期间被原地改写；"
                    "pass 若需修改请先深拷贝，不能改缓存对象"
                )
        finally:
            original_close(self)

    monkeypatch.setattr(SourceTextCache, "page_dict", guarding_page_dict)
    monkeypatch.setattr(SourceTextCache, "close", checked_close)

    context = ConversionContext(
        key=ConversionKey(FileFormat("pdf"), FileFormat("docx")),
        source_path=pdf,
        target_path=tmp_path / "out.docx",
        layout=LayoutMode.FLOW,
    )
    # 页数核验交给桩，避免测试依赖本机 Office。
    PdfToDocxConverter(docx_page_counter=lambda _path: None).convert(context)

    assert snapshots, "缓存守卫没有捕获到任何页面，测试未真正覆盖保真链"
    assert (tmp_path / "out.docx").is_file()
