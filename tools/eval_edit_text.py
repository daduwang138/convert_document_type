"""PDF 文本替换评测：按 100% 标准校验查找消失、替换出现、样式继承与边界。

每个场景独立一份源 PDF，跑真实 `edit_pdf_text`，再读回文本层核对：
- 旧文本完全消失、新文本出现（多处替换须计数一致）
- 新文本继承原字号与颜色
- 新文本物理位置对齐原位置（bbox 左上角误差 ≤ 1pt）
- 未命中的替换必须报错，不能静默成功

用法：py -3.12 -m tools.eval_edit_text
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import pymupdf

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.security import edit_pdf_text

CN_TEXT = "甲方：张三"
EN_TEXT = "Invoice No: INV-2024-001"
MULTI_TEXT = "编号 编号 编号"
COLOR_TEXT = "Price: 3.5 USD"
RED = (0.85, 0.1, 0.1)


def make_source(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), CN_TEXT, fontsize=12, fontname="china-s")
    page.insert_text((72, 140), EN_TEXT, fontsize=11, fontname="helv")
    page.insert_text((72, 180), MULTI_TEXT, fontsize=12, fontname="china-s")
    page.insert_text((72, 220), COLOR_TEXT, fontsize=11, fontname="helv", color=RED)
    document.save(str(path))
    document.close()


def spans(path: Path) -> list[dict]:
    document = pymupdf.open(str(path))
    try:
        return [
            span
            for block in document[0].get_text("dict")["blocks"]
            for line in block.get("lines", [])
            for span in line.get("spans", [])
        ]
    finally:
        document.close()


def search(path: Path, needle: str) -> list:
    document = pymupdf.open(str(path))
    try:
        return [tuple(round(value, 1) for value in rect) for rect in document[0].search_for(needle)]
    finally:
        document.close()


def full_text(path: Path) -> str:
    document = pymupdf.open(str(path))
    try:
        return document[0].get_text("text")
    finally:
        document.close()


def find_span(spans_list: list[dict], text: str) -> dict | None:
    for span in spans_list:
        if span["text"].strip() == text:
            return span
    return None


def run(workdir: Path) -> list[dict]:
    source = workdir / "source.pdf"
    make_source(source)
    original_spans = spans(source)
    results: list[dict] = []

    def replace(name: str, pairs: list[dict]):
        target = workdir / f"{name}.pdf"
        edit_pdf_text([source], target, {"replacements": json.dumps(pairs, ensure_ascii=False)})
        return target

    # 1. 中文等长替换：旧消失、新出现、字号继承、位置对齐
    cn_rects = search(source, "张三")
    target = replace("cn", [{"old": "张三", "new": "李四"}])
    got = spans(target)
    text = full_text(target)
    new_span = find_span(got, "李四")
    results.append(
        {
            "scenario": "cn_equal_length",
            "status": "ok"
            if (
                "张三" not in text
                and "李四" in text
                and new_span is not None
                and abs(new_span["size"] - 12.0) <= 0.1
                and abs(round(new_span["bbox"][0], 1) - cn_rects[0][0]) <= 1.0
            )
            else "fail",
            "text": text,
        }
    )

    # 2. 英文等长替换
    target = replace("en", [{"old": "INV-2024-001", "new": "INV-2025-999"}])
    text = full_text(target)
    results.append(
        {
            "scenario": "en_equal_length",
            "status": "ok" if "INV-2024-001" not in text and "INV-2025-999" in text else "fail",
            "text": text,
        }
    )

    # 3. 同一原文多处替换：全部命中，计数一致
    target = replace("multi", [{"old": "编号", "new": "代码"}])
    text = full_text(target)
    results.append(
        {
            "scenario": "multi_occurrence",
            "status": "ok" if text.count("代码") == 3 and "编号" not in text else "fail",
            "count": text.count("代码"),
        }
    )

    # 4. 一次操作多组替换对
    target = replace(
        "multi_pair",
        [{"old": "张三", "new": "李四"}, {"old": "INV-2024-001", "new": "INV-2025-999"}],
    )
    text = full_text(target)
    results.append(
        {
            "scenario": "multi_pair",
            "status": "ok"
            if "李四" in text
            and "INV-2025-999" in text
            and "张三" not in text
            and "INV-2024-001" not in text
            else "fail",
            "text": text,
        }
    )

    # 5. 颜色继承：红色文本替换后仍是红色
    red_rects = search(source, "3.5")
    target = replace("color", [{"old": "3.5", "new": "4.8"}])
    new_span = find_span(spans(target), "4.8")
    expected_color = find_span(original_spans, COLOR_TEXT)["color"]
    results.append(
        {
            "scenario": "color_inherit",
            "status": "ok"
            if new_span is not None
            and new_span["color"] == expected_color
            and abs(round(new_span["bbox"][0], 1) - red_rects[0][0]) <= 1.0
            else "fail",
        }
    )

    # 6. 空替换等于删除
    target = replace("delete", [{"old": "张三", "new": ""}])
    text = full_text(target)
    results.append(
        {
            "scenario": "delete_only",
            "status": "ok" if "张三" not in text and "李四" not in text else "fail",
            "text": text,
        }
    )

    # 7. 未命中必须报错
    try:
        replace("miss", [{"old": "不存在的文本", "new": "x"}])
        missing_status = "fail"
    except InvalidOperationInputError:
        missing_status = "ok"
    results.append({"scenario": "not_found_raises", "status": missing_status})

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.output is not None:
        workdir = Path("eval_edit_out")
        workdir.mkdir(exist_ok=True)
        results = run(workdir)
    else:
        with tempfile.TemporaryDirectory(prefix="eval-edit-") as temp:
            results = run(Path(temp))

    passed = sum(row["status"] == "ok" for row in results)
    payload = {
        "tool": "eval_edit_text",
        "standard": "100% — 旧文本消失/新文本出现/计数/样式/位置/未命中报错全部精确匹配",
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
