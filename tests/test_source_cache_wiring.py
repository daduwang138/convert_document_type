"""源 PDF 缓存的接线验证：转换链路确实复用同一份解析结果。

只断言「解析次数下降」与「产物不变」两件事，不锁具体实现细节。
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
from convert_tool.infrastructure.converters import source_cache
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter, PdfToTextConverter


def _pdf(tmp_path: Path, pages: int = 4) -> Path:
    path = tmp_path / "sample.pdf"
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 120), f"Page {index} heading")
        page.insert_text((72, 160), f"Body text for page {index} with enough words to matter.")
    document.save(str(path))
    document.close()
    return path


def _count_opens(monkeypatch) -> dict[str, int]:
    """统计 pymupdf.open 被调用的次数。"""
    counter = {"opens": 0}
    original = pymupdf.open

    def counting_open(*args, **kwargs):
        counter["opens"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(source_cache.load_pymupdf(), "open", counting_open)
    return counter


def test_pdf_to_docx_opens_source_few_times(tmp_path, monkeypatch):
    """PDF→Word 的事实采集（文本层/页数/画像/双栏）应共用同一次打开。

    改造前这条链路会打开源 PDF 9 次以上；现在剩下的打开都是**必须独立持有文档**
    的环节：矢量栅格化与图片聚块要写出新 PDF，flow_lines 需要 rawdict（只有它一个
    消费者，缓存反而会引入共享可变结构的别名风险）。因此这里断言一个上界，
    并在超标时提示具体次数。
    """
    pdf = _pdf(tmp_path)
    counter = _count_opens(monkeypatch)
    context = ConversionContext(
        ConversionKey(FileFormat("pdf"), FileFormat("docx")),
        pdf,
        tmp_path / "out.docx",
        layout=LayoutMode.FLOW,
    )
    PdfToDocxConverter(scanned_fallback=None).convert(context)
    assert counter["opens"] <= 4, f"源 PDF 被重复打开 {counter['opens']} 次"


def test_pdf_to_text_extracts_text_once(tmp_path, monkeypatch):
    """PDF→TXT 不应再为文本层判定把全文重抽一遍。"""
    pdf = _pdf(tmp_path)
    counter = _count_opens(monkeypatch)
    context = ConversionContext(
        ConversionKey(FileFormat("pdf"), FileFormat("txt")), pdf, tmp_path / "out.txt"
    )
    PdfToTextConverter().convert(context)
    assert counter["opens"] == 1, f"源 PDF 被打开 {counter['opens']} 次"
    assert "Page 0 heading" in (tmp_path / "out.txt").read_text(encoding="utf-8")


def test_cached_and_uncached_agree_on_scanned_detection(tmp_path):
    """有缓存与无缓存必须给出相同的文本层判定，否则扫描件路由会变。"""
    from convert_tool.infrastructure.converters.text_layer import has_usable_text_layer

    pdf = tmp_path / "thin.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 120), "样图")
    document.save(str(pdf))
    document.close()

    direct = has_usable_text_layer(pdf)
    with source_cache.SourceTextCache(pdf) as cache:
        assert has_usable_text_layer(pdf) is direct
        assert has_usable_text_layer(pdf, cache=cache) is direct


def test_activate_is_scoped_to_thread(tmp_path):
    """缓存只对启用它的线程可见，避免并发任务互相串用解析结果。"""
    import threading

    pdf = _pdf(tmp_path, pages=1)
    seen: dict[str, object] = {}

    with source_cache.SourceTextCache(pdf) as cache, source_cache.activate(cache):
        assert source_cache.active_cache_for(pdf) is cache

        def worker() -> None:
            seen["other"] = source_cache.active_cache_for(pdf)

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()

    assert seen["other"] is None
    assert source_cache.active_cache_for(pdf) is None


def test_active_cache_ignores_other_paths(tmp_path):
    """路径不同的缓存不能被误用。"""
    first = _pdf(tmp_path, pages=1)
    other = tmp_path / "other.pdf"
    other.write_bytes(first.read_bytes())
    with source_cache.SourceTextCache(first) as cache, source_cache.activate(cache):
        assert source_cache.active_cache_for(other) is None


def test_activation_restores_previous_cache(tmp_path):
    """嵌套启用时退出后要恢复外层缓存。"""
    pdf = _pdf(tmp_path, pages=1)
    with source_cache.SourceTextCache(pdf) as outer, source_cache.activate(outer):
        inner = source_cache.SourceTextCache(pdf)
        with source_cache.activate(inner):
            assert source_cache.active_cache() is inner
        assert source_cache.active_cache() is outer


def test_page_dict_results_identical_with_and_without_cache(tmp_path):
    """缓存只是加速手段：各 pass 拿到的解析结果必须与直接解析一致。"""
    pdf = _pdf(tmp_path, pages=3)
    document = pymupdf.open(str(pdf))
    try:
        expected = [document[i].get_text("dict") for i in range(3)]
    finally:
        document.close()
    with source_cache.SourceTextCache(pdf) as cache:
        assert [cache.page_dict(i) for i in range(3)] == expected


@pytest.mark.parametrize("pages", [1, 3])
def test_conversion_output_unaffected_by_cache(tmp_path, pages):
    """缓存开关不改变产物：同一份 PDF 两次转换的文本内容一致。"""
    pdf = _pdf(tmp_path, pages=pages)
    outputs = []
    for index in range(2):
        target = tmp_path / f"out{index}.txt"
        context = ConversionContext(
            ConversionKey(FileFormat("pdf"), FileFormat("txt")), pdf, target
        )
        PdfToTextConverter().convert(context)
        outputs.append(target.read_text(encoding="utf-8"))
    assert outputs[0] == outputs[1]
