"""P6 专业格式评测：邮件（EML）、电子书（EPUB）、漫画包（CBZ）。

按 100% 标准校验：主题/正文/章节顺序/页数精确，DRM 与空包明确报错。
全部零外部依赖（标准库 + 已有 PyMuPDF/Pillow）。

用法：py -3.12 -m tools.eval_p6_formats
"""

from __future__ import annotations

import argparse
import json
import tempfile
import zipfile
from pathlib import Path

import pymupdf

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry

SUBJECT = "Hello World 2026"
BODY_LINES = ("Body line one", "Body line two")


def convert(fmt_from: str, fmt_to: str, source: Path, target: Path) -> None:
    key = ConversionKey(FileFormat(fmt_from), FileFormat(fmt_to))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, target))


def make_eml(path: Path, html_body: bool = False) -> None:
    if html_body:
        content_type = "text/html; charset=utf-8"
        body = "<p>Body line one</p><p>Body line two</p>"
    else:
        content_type = "text/plain; charset=utf-8"
        body = "\n".join(BODY_LINES)
    path.write_text(
        f"From: alice@example.com\nTo: bob@example.com\nSubject: {SUBJECT}\n"
        f"Content-Type: {content_type}\n\n{body}",
        encoding="utf-8",
    )


def make_epub(path: Path, chapters: int = 2, drm: bool = False) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        )
        items = "".join(
            f'<item id="c{index}" href="c{index}.xhtml" media-type="application/xhtml+xml"/>'
            for index in range(1, chapters + 1)
        )
        refs = "".join(f'<itemref idref="c{index}"/>' for index in range(1, chapters + 1))
        archive.writestr(
            "OEBPS/content.opf",
            '<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
            f"{items}</manifest><spine>{refs}</spine></package>",
        )
        for index in range(1, chapters + 1):
            archive.writestr(
                f"OEBPS/c{index}.xhtml",
                f"<html><body><h1>Chapter {index}</h1><p>Content {index} body</p></body></html>",
            )
        if drm:
            archive.writestr("META-INF/encryption.xml", "<encryption/>")


def make_cbz(path: Path, pages: int = 2) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for index in range(1, pages + 1):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 60))
            pix.set_rect(pix.irect, (index * 80 % 256, 120, 200))
            archive.writestr(f"{index:03d}.png", pix.tobytes("png"))


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def check(name: str, passed: bool, **extra) -> dict:
    return {"scenario": name, "status": "ok" if passed else "fail", **extra}


def run(workdir: Path) -> list[dict]:
    results: list[dict] = []

    eml = workdir / "mail.eml"
    make_eml(eml)
    for target in ("txt", "md", "html"):
        out = workdir / f"mail.{target}"
        convert("eml", target, eml, out)
        text = read(out)
        ok = SUBJECT in text and all(line in text for line in BODY_LINES)
        results.append(check(f"eml_to_{target}", ok))

    eml_html = workdir / "mail_html.eml"
    make_eml(eml_html, html_body=True)
    out = workdir / "mail_html.txt"
    convert("eml", "txt", eml_html, out)
    text = read(out)
    results.append(check("eml_html_body", all(line in text for line in BODY_LINES)))

    epub = workdir / "book.epub"
    make_epub(epub, chapters=2)
    for target in ("txt", "md", "html"):
        out = workdir / f"book.{target}"
        convert("epub", target, epub, out)
        text = read(out)
        ok = (
            "Chapter 1" in text
            and "Chapter 2" in text
            and "Content 1 body" in text
            and "Content 2 body" in text
            and text.index("Chapter 1") < text.index("Chapter 2")
        )
        results.append(check(f"epub_to_{target}", ok))

    drm_epub = workdir / "drm.epub"
    make_epub(drm_epub, drm=True)
    try:
        convert("epub", "txt", drm_epub, workdir / "drm.txt")
        drm_status = False
    except ConversionError:
        drm_status = True
    results.append(check("epub_drm_rejects", drm_status))

    cbz = workdir / "comic.cbz"
    make_cbz(cbz, pages=2)
    out = workdir / "comic.pdf"
    convert("cbz", "pdf", cbz, out)
    document = pymupdf.open(str(out))
    try:
        pages = document.page_count
    finally:
        document.close()
    results.append(check("cbz_to_pdf", pages == 2))

    empty = workdir / "empty.cbz"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("readme.txt", "no images")
    try:
        convert("cbz", "pdf", empty, workdir / "empty.pdf")
        empty_status = False
    except ConversionError:
        empty_status = True
    results.append(check("cbz_empty_rejects", empty_status))

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.output is not None:
        workdir = Path("eval_p6_out")
        workdir.mkdir(exist_ok=True)
        results = run(workdir)
    else:
        with tempfile.TemporaryDirectory(prefix="eval-p6-") as temp:
            results = run(Path(temp))

    passed = sum(row["status"] == "ok" for row in results)
    payload = {
        "tool": "eval_p6_formats",
        "standard": "100% — 主题/正文/章节顺序/页数精确，DRM 与空包报错",
        "summary": {"total": len(results), "passed": passed},
        "scenarios": results,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
