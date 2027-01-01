"""P2-07 扫描件加速：DirectML 回退、超宽拼图保护、页面流水线顺序。"""

from __future__ import annotations

import io
import threading

from PIL import Image, ImageDraw

from convert_tool.domain.value_objects import ConversionKey, FileFormat, OcrLine
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.ocr import engines
from convert_tool.infrastructure.tables import ruling_grid


def test_load_rapidocr_prefers_dml_and_falls_back_to_cpu(monkeypatch):
    calls: list[dict[str, bool]] = []

    class FakeRapidOCR:
        def __init__(self, **kwargs):
            calls.append(kwargs)
            if kwargs:
                raise RuntimeError("DML 初始化失败")

    import rapidocr_onnxruntime

    monkeypatch.setattr(rapidocr_onnxruntime, "RapidOCR", FakeRapidOCR)
    monkeypatch.setattr(
        engines,
        "_rapidocr_provider_kwargs",
        lambda: {"det_use_dml": True, "cls_use_dml": True, "rec_use_dml": True},
    )

    engine = engines._load_rapidocr()

    assert isinstance(engine, FakeRapidOCR)
    assert calls[0] == {"det_use_dml": True, "cls_use_dml": True, "rec_use_dml": True}
    assert calls[1] == {}


def test_rapidocr_provider_kwargs_can_be_disabled(monkeypatch):
    monkeypatch.setenv("CONVERT_OCR_DISABLE_DML", "1")
    assert engines._rapidocr_provider_kwargs() == {}


def test_refine_matrix_skips_oversized_strip_without_calling_ocr(monkeypatch):
    image = Image.new("RGB", (900, 300), "white")
    drawer = ImageDraw.Draw(image)
    for x in (20, 300, 580, 860):
        drawer.line((x, 20, x, 280), fill="black", width=2)
    for y in (20, 110, 200, 280):
        drawer.line((20, y, 860, y), fill="black", width=2)
    grid = ruling_grid.detect_grid(image)
    assert grid is not None
    cells = [
        ruling_grid.CellText("甲", (40, 40, 260, 90)),
        ruling_grid.CellText("乙", (320, 40, 540, 90)),
    ]

    class SpyOcr:
        def recognize_image_boxes(self, data: bytes):
            raise AssertionError("超宽拼图不应触发 OCR")

    monkeypatch.setattr(ruling_grid, "MAX_REFINE_STRIP_WIDTH", 10)
    assert ruling_grid.refine_matrix(image, grid, cells, SpyOcr()) == []


def test_aligned_reocr_rejects_text_loss(monkeypatch):
    straightened = Image.new("RGB", (100, 100), "white")
    cells = [ruling_grid.CellText("一二三四五六七八九十", (0, 0, 10, 10))]
    monkeypatch.setattr(
        ruling_grid,
        "_recognize",
        lambda ocr, image: [ruling_grid.CellText("一二三", (0, 0, 10, 10))],
    )
    assert ruling_grid._aligned_reocr(cells, straightened, object()) is None

    verbose = [ruling_grid.CellText("一二三四五六七八九十", (0, 0, 10, 10))]
    monkeypatch.setattr(ruling_grid, "_recognize", lambda ocr, image: verbose)
    assert ruling_grid._aligned_reocr(cells, straightened, object()) == verbose


def test_has_grid_candidate_skips_fake_grid_with_too_few_cells(monkeypatch):
    image = Image.new("L", (100, 100), "white")
    cells = [
        ruling_grid.CellText("甲", (1, 1, 10, 10)),
        ruling_grid.CellText("乙", (20, 1, 30, 10)),
    ]
    monkeypatch.setattr(ruling_grid, "detect_grid", lambda *a, **k: object())
    monkeypatch.setattr(ruling_grid, "_occupied_roots", lambda grid, items: ({1}, {}))
    monkeypatch.setattr(ruling_grid, "detect_grids", lambda *a, **k: [])
    assert ruling_grid._has_grid_candidate(image, cells) is False

    # 初始 OCR 几乎没认到字时仍允许整页重认抢救，不能因占用少而跳过。
    assert ruling_grid._has_grid_candidate(image, cells[:1]) is True


def test_scanned_pdf_pages_are_written_in_source_order(tmp_path, monkeypatch):
    """页面级流水线并行分析，但 Word 段落必须严格按源页顺序落版。"""
    from convert_tool.infrastructure.converters import scanned_table as module
    from convert_tool.infrastructure.converters.pdf import _pymupdf

    source = tmp_path / "pages.pdf"
    document = _pymupdf().open()
    widths = [200, 240, 280]
    for width in widths:
        document.new_page(width=width, height=300)
    document.save(source)
    document.close()

    class WidthEngine:
        def __init__(self) -> None:
            self.seen: list[int] = []
            self.lock = threading.Lock()

        def recognize_image_boxes(self, image_bytes: bytes):
            with Image.open(io.BytesIO(image_bytes)) as image:
                width = image.width
            with self.lock:
                self.seen.append(width)
            return (OcrLine(text=f"page-{width}", bbox=(1.0, 1.0, float(width - 1), 30.0)),)

    engine = WidthEngine()
    original = module.render_document_images

    def forbidden(*args, **kwargs):
        raise AssertionError("PDF 路径不应一次性渲染整本图片")

    monkeypatch.setattr(module, "render_document_images", forbidden)
    progress: list[float] = []
    target = tmp_path / "out.docx"
    context = ConversionContext(
        ConversionKey(FileFormat("pdf"), FileFormat("docx")),
        source,
        target,
        report_progress=progress.append,
    )
    module.OcrTableDocxFallback(engine).convert(context)
    monkeypatch.setattr(module, "render_document_images", original)

    from docx import Document

    texts = [p.text for p in Document(str(target)).paragraphs if p.text.strip()]
    assert len(engine.seen) == 3
    assert len(texts) == 3
    # 渲染分辨率由 200dpi 缩放决定，页面宽度越大渲染图越宽，顺序必须与源页一致。
    sizes = [int(text.split("-")[1]) for text in texts]
    assert sizes == sorted(sizes)
    assert sizes[0] < sizes[1] < sizes[2]
    assert progress[-1] == 100
