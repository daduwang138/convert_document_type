"""P0 剩余格式组合 100% 评测门禁。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _tools():
    from tools import eval_p0_formats

    return eval_p0_formats


def test_p0_formats_meet_100_percent(tmp_path):
    results = _tools().run(tmp_path)
    assert {row["scenario"] for row in results} == {
        "png_to_bmp_lossless",
        "bmp_to_tiff_lossless",
        "png_to_jpg_dimensions",
        "jpg_to_png_pixels",
        "image_to_pdf_single_page",
        "pdf_to_png_zip",
        "pdf_to_tiff_frames",
        "docx_to_txt",
        "docx_to_md",
        "docx_to_html",
        "pdf_to_txt",
        "pdf_to_md",
        "pdf_to_pptx",
        "docx_to_pdf",
        "md_to_pdf",
        "html_to_pdf",
        "txt_to_pdf",
        "xlsx_to_csv",
        "csv_to_json",
    }
    failures = [row for row in results if row["status"] == "fail"]
    assert not failures, f"P0 格式未达 100%: {failures}"
