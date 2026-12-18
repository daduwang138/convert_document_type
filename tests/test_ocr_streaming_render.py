"""OCR 逐页流式渲染：长扫描件不应一次性持有全部页面位图。"""

from __future__ import annotations

import fitz

from convert_tool.infrastructure.ocr.engines import iter_render_pages, render_pages


def _pdf_with_pages(path, count: int = 3) -> None:
    document = fitz.open()
    for index in range(count):
        page = document.new_page(width=200, height=200)
        page.insert_text((40, 100), f"page {index}", fontsize=24)
    document.save(path)
    document.close()


def test_iter_render_pages_yields_one_png_per_page(tmp_path) -> None:
    source = tmp_path / "three.pdf"
    _pdf_with_pages(source)

    stream = iter_render_pages(source, zoom=1.0)
    first = next(stream)
    assert first.startswith(b"\x89PNG")
    remaining = list(stream)
    assert len(remaining) == 2
    assert all(item.startswith(b"\x89PNG") for item in remaining)


def test_render_pages_matches_streaming(tmp_path) -> None:
    source = tmp_path / "three.pdf"
    _pdf_with_pages(source)

    assert render_pages(source, zoom=1.0) == list(iter_render_pages(source, zoom=1.0))


def test_stream_is_lazy_and_closes_document(tmp_path, monkeypatch) -> None:
    """生成器未消费完时不渲染后续页；耗尽后关闭 PDF 文档。"""
    import convert_tool.infrastructure.ocr.engines as engines

    source = tmp_path / "three.pdf"
    _pdf_with_pages(source)

    opened: list[fitz.Document] = []
    original_open = fitz.open

    def tracking_open(*args, **kwargs):
        document = original_open(*args, **kwargs)
        opened.append(document)
        return document

    monkeypatch.setattr(engines._pymupdf(), "open", tracking_open)

    stream = iter_render_pages(source, zoom=1.0)
    next(stream)
    assert len(opened) == 1
    assert opened[0].page_count == 3
    # 只取一页就丢弃生成器：关闭由生成器 finalize 触发（close 后不再可读）。
    stream.close()
    assert opened[0].is_closed
