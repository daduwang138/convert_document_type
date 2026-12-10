"""PDF 自动大纲评测：按 100% 标准精确校验层级、标题与页码。

构造已知字号结构的 PDF，跑真实 `generate_outline`，把 Markdown 解析成
(层级, 标题, 页码) 三元组与期望逐项精确比对；另校验无文本层/无标题时的报错。

用法：py -3.12 -m tools.eval_outline
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
from pathlib import Path

import pymupdf

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.compare import generate_outline

_PAGE = re.compile(r"^(.*)（第 (\d+) 页）$")


def build_pdf(path: Path) -> None:
    document = pymupdf.open()
    first = document.new_page(width=595, height=842)
    first.insert_text((72, 70), "Report 2026", fontsize=20)
    first.insert_text((72, 130), "1. Introduction", fontsize=14)
    for index in range(4):
        first.insert_text((72, 170 + index * 24), f"Intro body line {index} here", fontsize=10)
    second = document.new_page(width=595, height=842)
    second.insert_text((72, 70), "2. Results", fontsize=14)
    second.insert_text((72, 120), "2.1 Detail", fontsize=12)
    for index in range(4):
        second.insert_text((72, 170 + index * 24), f"Result body line {index} here", fontsize=10)
    document.save(str(path))
    document.close()


def build_header_pdf(path: Path) -> None:
    """页顶小字号页眉不应被当成标题。"""
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 30), "Running Header", fontsize=9)
    page.insert_text((72, 120), "1. Chapter", fontsize=16)
    for index in range(4):
        page.insert_text((72, 180 + index * 24), f"Body text line {index} content", fontsize=10)
    document.save(str(path))
    document.close()


def build_flat_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index in range(6):
        page.insert_text((72, 90 + index * 24), f"Uniform body line {index}", fontsize=10)
    document.save(str(path))
    document.close()


def build_image_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 60))
    pix.set_rect(pix.irect, (200, 200, 200))
    page.insert_image(page.rect, stream=pix.tobytes("png"))
    document.save(str(path))
    document.close()


def parse_outline(path: Path) -> list[tuple[int, str, int]]:
    entries: list[tuple[int, str, int]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped.startswith("#") or stripped == "# 文档大纲":
            continue
        hashes, _, rest = stripped.partition(" ")
        match = _PAGE.match(rest)
        if not match:
            continue
        entries.append((len(hashes), match.group(1).strip(), int(match.group(2))))
    return entries


def check(name: str, passed: bool, **extra) -> dict:
    return {"scenario": name, "status": "ok" if passed else "fail", **extra}


def run(workdir: Path) -> list[dict]:
    results: list[dict] = []

    structured = workdir / "structured.pdf"
    build_pdf(structured)
    outline = workdir / "outline.md"
    generate_outline([structured], outline)
    expected = [
        (1, "Report 2026", 1),
        (2, "1. Introduction", 1),
        (2, "2. Results", 2),
        (3, "2.1 Detail", 2),
    ]
    actual = parse_outline(outline)
    results.append(
        check("structured_outline", actual == expected, expected=expected, actual=actual)
    )

    header_pdf = workdir / "header.pdf"
    build_header_pdf(header_pdf)
    header_outline = workdir / "header.md"
    generate_outline([header_pdf], header_outline)
    header_titles = [title for _, title, _ in parse_outline(header_outline)]
    results.append(
        check(
            "header_not_heading",
            "Running Header" not in header_titles and "1. Chapter" in header_titles,
            titles=header_titles,
        )
    )

    flat = workdir / "flat.pdf"
    build_flat_pdf(flat)
    try:
        generate_outline([flat], workdir / "flat.md")
        flat_status = False
    except InvalidOperationInputError:
        flat_status = True
    results.append(check("no_headings_raises", flat_status))

    image_pdf = workdir / "image.pdf"
    build_image_pdf(image_pdf)
    try:
        generate_outline([image_pdf], workdir / "image.md")
        image_status = False
    except InvalidOperationInputError:
        image_status = True
    results.append(check("no_text_layer_raises", image_status))

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.output is not None:
        workdir = Path("eval_outline_out")
        workdir.mkdir(exist_ok=True)
        results = run(workdir)
    else:
        with tempfile.TemporaryDirectory(prefix="eval-outline-") as temp:
            results = run(Path(temp))

    passed = sum(row["status"] == "ok" for row in results)
    payload = {
        "tool": "eval_outline",
        "standard": "100% — 层级/标题/页码精确匹配，页眉不误判，无文本层/无标题报错",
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
