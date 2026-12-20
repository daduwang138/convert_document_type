"""P0 剩余格式组合评测：图片互转、图片↔PDF、文本互通、数据表格互通。

与 `eval_conversion`（→DOCX）互补，覆盖 P0 其他方向。口径：
- 图片无损方向用像素精确比对；有损方向用尺寸比对
- 文本类转换用「内容词元不丢失」判定（跨结构变化稳健，纯结构差异不算丢失）
- 数据互换用单元格/字段值精确比对
- LibreOffice 依赖项缺失时标 unavailable，不计失败

用法：py -3.12 -m tools.eval_p0_formats
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pymupdf

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.markup import html_to_text

SAMPLES = {
    "name": "Name Qty Price",
    "rows": "Apple 12 3.5 Pear 7 4.2",
    "free": "自由文本内容 Hello World 2026",
}
TOKENS = [token for text in SAMPLES.values() for token in text.split()]


def registry():
    return build_converter_registry()


def convert(fmt_from: str, fmt_to: str, source: Path, target: Path) -> None:
    key = ConversionKey(FileFormat(fmt_from), FileFormat(fmt_to))
    registry().resolve(key).convert(ConversionContext(key, source, target))


def make_png(path: Path) -> None:
    from PIL import Image

    image = Image.new("RGB", (40, 30))
    for x in range(40):
        for y in range(30):
            image.putpixel((x, y), (x * 6 % 256, y * 8 % 256, (x + y) * 4 % 256))
    image.save(path)


def make_source_pdf(path: Path, pages: int = 2) -> None:
    document = pymupdf.open()
    for _ in range(pages):
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 100), SAMPLES["name"], fontsize=12)
        page.insert_text((72, 130), SAMPLES["rows"], fontsize=12)
        page.insert_text((72, 160), SAMPLES["free"], fontsize=12, fontname="china-s")
    document.save(str(path))
    document.close()


def make_docx(path: Path) -> None:
    from docx import Document

    document = Document()
    document.add_paragraph(SAMPLES["name"])
    document.add_paragraph(SAMPLES["rows"])
    document.add_paragraph(SAMPLES["free"])
    document.save(str(path))


def make_source_xlsx(path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    for row in (("Name", "Qty", "Price"), ("Apple", 12, 3.5), ("Pear", 7, 4.2)):
        sheet.append(list(row))
    workbook.save(path)


def pixels(path: Path):
    from PIL import Image

    with Image.open(path) as image:
        return image.convert("RGB").size, image.convert("RGB").tobytes()


def output_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".txt", ".md"):
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix in (".html", ".htm"):
        return html_to_text(path.read_text(encoding="utf-8", errors="replace"))
    if suffix == ".pdf":
        document = pymupdf.open(str(path))
        try:
            return "".join(page.get_text("text") for page in document)
        finally:
            document.close()
    if suffix == ".pptx":
        from pptx import Presentation

        parts: list[str] = []
        for slide in Presentation(str(path)).slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    parts.append(shape.text_frame.text)
        return "\n".join(parts)
    return ""


def missing_tokens(actual: str, expected: list[str]) -> list[str]:
    """内容词元是否都在。Word 导出 PDF 时中英混排可能不插入空格，
    所以再用"去掉全部空白"的文本兜一次，避免把排版差异当成内容丢失。"""
    present = set(re.split(r"\s+", actual))
    compact = re.sub(r"\s+", "", actual)
    return [token for token in expected if token not in present and token not in compact]


def check(name: str, passed: bool, **extra) -> dict:
    return {"scenario": name, "status": "ok" if passed else "fail", **extra}


_ENV_UNAVAILABLE = re.compile(r"未检测到|安装后重新启动|80040154|没有注册类|REGDB_E_CLASSNOTREG")


@contextmanager
def scenario(results: list[dict], name: str):
    """场景级隔离：环境依赖缺失标 unavailable（不计失败），真实失败标 fail，
    不让单个场景中断整轮评测。仅识别已知环境错误标记，其余异常照常上抛。"""
    try:
        yield
    except ConversionError as error:
        if _ENV_UNAVAILABLE.search(str(error)):
            results.append({"scenario": name, "status": "unavailable", "reason": str(error)})
        else:
            results.append({"scenario": name, "status": "fail", "reason": str(error)})


def run(workdir: Path) -> list[dict]:
    results: list[dict] = []
    png = workdir / "source.png"
    make_png(png)

    # 1. PNG → BMP 无损：像素一致
    with scenario(results, "png_to_bmp_lossless"):
        bmp = workdir / "out.bmp"
        convert("png", "bmp", png, bmp)
        results.append(check("png_to_bmp_lossless", pixels(png) == pixels(bmp)))

    # 2. BMP → TIFF 无损：像素一致
    with scenario(results, "bmp_to_tiff_lossless"):
        tiff = workdir / "out.tiff"
        convert("bmp", "tiff", bmp, tiff)
        results.append(check("bmp_to_tiff_lossless", pixels(bmp) == pixels(tiff)))

    # 3. PNG → JPG 有损：尺寸一致
    jpg = workdir / "out.jpg"
    with scenario(results, "png_to_jpg_dimensions"):
        convert("png", "jpg", png, jpg)
        results.append(check("png_to_jpg_dimensions", pixels(png)[0] == pixels(jpg)[0]))

    # 4. JPG → PNG：解码像素一致
    with scenario(results, "jpg_to_png_pixels"):
        png_from_jpg = workdir / "from_jpg.png"
        convert("jpg", "png", jpg, png_from_jpg)
        results.append(check("jpg_to_png_pixels", pixels(jpg) == pixels(png_from_jpg)))

    # 5. 图片 → PDF：单图一页
    with scenario(results, "image_to_pdf_single_page"):
        one_pdf = workdir / "one.pdf"
        convert("png", "pdf", png, one_pdf)
        document = pymupdf.open(str(one_pdf))
        try:
            page_count = document.page_count
        finally:
            document.close()
        results.append(check("image_to_pdf_single_page", page_count == 1))

    # 6. PDF → PNG 多页：返回 ZIP 且含 2 个文件
    source_pdf = workdir / "source.pdf"
    make_source_pdf(source_pdf, pages=2)
    with scenario(results, "pdf_to_png_zip"):
        out_png = workdir / "pages.png"
        png_key = ConversionKey(FileFormat("pdf"), FileFormat("png"))
        result_suffix = (
            registry().resolve(png_key).convert(ConversionContext(png_key, source_pdf, out_png))
        )
        with zipfile.ZipFile(out_png) as archive:
            names = archive.namelist()
        results.append(check("pdf_to_png_zip", result_suffix == ".zip" and len(names) == 2))

    # 7. PDF → TIFF 多页：帧数 2
    with scenario(results, "pdf_to_tiff_frames"):
        out_tiff = workdir / "pages.tiff"
        convert("pdf", "tiff", source_pdf, out_tiff)
        from PIL import Image

        with Image.open(out_tiff) as image:
            frames = getattr(image, "n_frames", 1)
        results.append(check("pdf_to_tiff_frames", frames == 2))

    # 8-10. DOCX → TXT / MD / HTML：内容词元不丢失
    docx = workdir / "source.docx"
    make_docx(docx)
    for target, name in (("txt", "docx_to_txt"), ("md", "docx_to_md"), ("html", "docx_to_html")):
        with scenario(results, name):
            out = workdir / f"docx.{target}"
            convert("docx", target, docx, out)
            results.append(check(name, not missing_tokens(output_text(out), TOKENS)))

    # 11-12. PDF → TXT / MD：内容词元不丢失
    for target, name in (("txt", "pdf_to_txt"), ("md", "pdf_to_md")):
        with scenario(results, name):
            out = workdir / f"pdf.{target}"
            convert("pdf", target, source_pdf, out)
            results.append(check(name, not missing_tokens(output_text(out), TOKENS)))

    # 13. PDF → PPTX：内容词元不丢失
    with scenario(results, "pdf_to_pptx"):
        out_pptx = workdir / "pdf.pptx"
        convert("pdf", "pptx", source_pdf, out_pptx)
        results.append(check("pdf_to_pptx", not missing_tokens(output_text(out_pptx), TOKENS)))

    # 14-15. DOCX → PDF / MD → PDF：PDF 文本含全部词元
    with scenario(results, "docx_to_pdf"):
        docx_pdf = workdir / "docx.pdf"
        convert("docx", "pdf", docx, docx_pdf)
        results.append(check("docx_to_pdf", not missing_tokens(output_text(docx_pdf), TOKENS)))

    md = workdir / "source.md"
    md.write_text("\n".join(SAMPLES.values()), encoding="utf-8")
    with scenario(results, "md_to_pdf"):
        md_pdf = workdir / "md.pdf"
        convert("md", "pdf", md, md_pdf)
        results.append(check("md_to_pdf", not missing_tokens(output_text(md_pdf), TOKENS)))

    # 15b. HTML → PDF / TXT → PDF：纯 Python 兜底可出且文本完整
    html = workdir / "source.html"
    html.write_text("<h1>Report</h1><p>Hello HTML 2026</p>", encoding="utf-8")
    with scenario(results, "html_to_pdf"):
        html_pdf = workdir / "html.pdf"
        convert("html", "pdf", html, html_pdf)
        html_tokens = ["Report", "Hello", "HTML", "2026"]
        results.append(check("html_to_pdf", not missing_tokens(output_text(html_pdf), html_tokens)))

    plain = workdir / "source.txt"
    plain.write_text("Plain line one\nLine two 2026", encoding="utf-8")
    with scenario(results, "txt_to_pdf"):
        txt_pdf = workdir / "txt.pdf"
        convert("txt", "pdf", plain, txt_pdf)
        txt_tokens = ["Plain", "line", "one", "Line", "two", "2026"]
        results.append(check("txt_to_pdf", not missing_tokens(output_text(txt_pdf), txt_tokens)))

    # 16. XLSX → CSV：值精确一致
    xlsx = workdir / "source.xlsx"
    make_source_xlsx(xlsx)
    with scenario(results, "xlsx_to_csv"):
        csv_out = workdir / "sheet.csv"
        convert("xlsx", "csv", xlsx, csv_out)
        rows = [line.split(",") for line in csv_out.read_text(encoding="utf-8-sig").splitlines()]
        expected = [["Name", "Qty", "Price"], ["Apple", "12", "3.5"], ["Pear", "7", "4.2"]]
        results.append(check("xlsx_to_csv", rows == expected))

    # 17. CSV → JSON：首行表头 → 字典数组，值精确一致
    with scenario(results, "csv_to_json"):
        json_out = workdir / "sheet.json"
        convert("csv", "json", csv_out, json_out)
        data = json.loads(json_out.read_text(encoding="utf-8"))
        expected_json = [
            {"Name": "Apple", "Qty": "12", "Price": "3.5"},
            {"Name": "Pear", "Qty": "7", "Price": "4.2"},
        ]
        results.append(check("csv_to_json", data == expected_json))

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.output is not None:
        workdir = Path("eval_p0_out")
        workdir.mkdir(exist_ok=True)
        results = run(workdir)
    else:
        with tempfile.TemporaryDirectory(prefix="eval-p0-") as temp:
            results = run(Path(temp))

    passed = sum(row["status"] == "ok" for row in results)
    failed = [row for row in results if row["status"] == "fail"]
    payload = {
        "tool": "eval_p0_formats",
        "standard": "100% — 图片像素/尺寸、文本词元、数据值全部一致",
        "summary": {"total": len(results), "passed": passed, "failed": len(failed)},
        "scenarios": results,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
