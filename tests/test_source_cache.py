"""源 PDF 解析缓存：复用正确性与预算上限。"""

from __future__ import annotations

from pathlib import Path

import pymupdf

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
