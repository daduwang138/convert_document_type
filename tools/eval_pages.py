"""P1 页面操作评测：合并/拆分/旋转/裁剪/删页/重排，按 100% 标准量化。

每页写入唯一标记（PAGE_1 … PAGE_5），操作后读取结果校验：
- 页数精确匹配
- 页序（文本标记顺序）精确匹配
- 旋转角度精确匹配
- 裁剪框边界误差为 0
- 拆分 ZIP 逐页内容正确

用法：py -3.12 -m tools.eval_pages
"""

from __future__ import annotations

import argparse
import json
import tempfile
import zipfile
from pathlib import Path

import pymupdf

from convert_tool.infrastructure.operations.pages import (
    crop_pdf,
    edit_pages,
    merge_pdfs,
    rotate_pdf,
    split_pdf,
)

PAGE_COUNT = 5
PAGE_MARKS = tuple(f"PAGE_{index}" for index in range(1, PAGE_COUNT + 1))


def make_marked_pdf(path: Path, count: int = PAGE_COUNT, toc: list | None = None) -> None:
    """每页只写一个唯一标记，便于精确校验页序与内容。"""
    document = pymupdf.open()
    for index in range(count):
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 100), f"PAGE_{index + 1}", fontsize=24)
    if toc:
        document.set_toc(toc)
    document.save(str(path))
    document.close()


def page_texts(path: Path) -> list[str]:
    document = pymupdf.open(str(path))
    try:
        return [" ".join(page.get_text("text").split()) for page in document]
    finally:
        document.close()


def check(name: str, expected, actual) -> dict:
    passed = expected == actual
    return {
        "scenario": name,
        "status": "ok" if passed else "fail",
        "expected": expected,
        "actual": actual,
    }


def run(workdir: Path) -> list[dict]:
    results: list[dict] = []
    source = workdir / "source.pdf"
    make_marked_pdf(source)

    # 1. 合并：两份 5 页 → 10 页，页序 A1..A5 B1..B5
    other = workdir / "other.pdf"
    make_marked_pdf(other)
    merged = workdir / "merged.pdf"
    merge_pdfs([source, other], merged)
    results.append(check("merge", list(PAGE_MARKS) * 2, page_texts(merged)))

    # 1b. 合并书签：两份各带 2 条书签，合并后页偏移正确、层级保留
    toc_a = workdir / "toc_a.pdf"
    toc_b = workdir / "toc_b.pdf"
    make_marked_pdf(toc_a, count=3, toc=[[1, "A Ch1", 1], [2, "A Sub", 2]])
    make_marked_pdf(toc_b, count=3, toc=[[1, "B Ch1", 1], [2, "B Sub", 2]])
    merged_toc = workdir / "merged_toc.pdf"
    merge_pdfs([toc_a, toc_b], merged_toc)
    document = pymupdf.open(str(merged_toc))
    try:
        actual_toc = document.get_toc()
    finally:
        document.close()
    results.append(
        check(
            "merge_toc",
            [[1, "A Ch1", 1], [2, "A Sub", 2], [1, "B Ch1", 4], [2, "B Sub", 5]],
            actual_toc,
        )
    )

    # 2. 拆分：5 页 → ZIP 内 5 个单页 PDF，页序与内容一致
    split_zip = workdir / "split.zip"
    split_pdf([source], split_zip)
    with zipfile.ZipFile(split_zip) as archive:
        names = sorted(archive.namelist())
        split_texts = [
            " ".join(
                pymupdf.open(stream=archive.read(name), filetype="pdf")[0].get_text("text").split()
            )
            for name in names
        ]
    results.append(check("split", list(PAGE_MARKS), split_texts))

    # 3. 旋转：全部页面 +90
    rotated = workdir / "rotated.pdf"
    rotate_pdf([source], rotated, {"angle": "90"})
    document = pymupdf.open(str(rotated))
    try:
        rotations = [page.rotation for page in document]
    finally:
        document.close()
    results.append(check("rotate", [90] * PAGE_COUNT, rotations))

    # 4. 裁剪：四边各 10%，cropbox 精确匹配
    cropped = workdir / "cropped.pdf"
    crop_pdf([source], cropped, {"left": "10", "right": "10", "top": "10", "bottom": "10"})
    document = pymupdf.open(str(cropped))
    try:
        boxes = [tuple(round(v, 2) for v in page.cropbox) for page in document]
    finally:
        document.close()
    expected_box = (59.5, 84.2, 535.5, 757.8)
    results.append(check("crop", [expected_box] * PAGE_COUNT, boxes))

    # 5. 删除第 2、4 页
    deleted = workdir / "deleted.pdf"
    edit_pages([source], deleted, type("Opts", (), {"action": "delete", "pages": "2,4"})())
    results.append(check("delete", [PAGE_MARKS[i] for i in (0, 2, 4)], page_texts(deleted)))

    # 6. 提取第 1、3、5 页
    extracted = workdir / "extracted.pdf"
    edit_pages([source], extracted, type("Opts", (), {"action": "extract", "pages": "1,3,5"})())
    results.append(check("extract", [PAGE_MARKS[i] for i in (0, 2, 4)], page_texts(extracted)))

    # 7. 重排：5,4,3,2,1
    reordered = workdir / "reordered.pdf"
    edit_pages([source], reordered, type("Opts", (), {"action": "reorder", "pages": "5,4,3,2,1"})())
    results.append(check("reorder", list(reversed(PAGE_MARKS)), page_texts(reordered)))

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.output is not None:
        workdir = Path("eval_pages_out")
        workdir.mkdir(exist_ok=True)
        results = run(workdir)
    else:
        with tempfile.TemporaryDirectory(prefix="eval-pages-") as temp:
            results = run(Path(temp))

    passed = sum(row["status"] == "ok" for row in results)
    payload = {
        "tool": "eval_pages",
        "standard": "100% — 每个场景页序/页数/角度/裁剪框必须精确匹配",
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
