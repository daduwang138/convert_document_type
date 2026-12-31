"""P2-04 页眉页脚归属与题注配对抽检（输出可复现 JSON/Markdown 台账）。

用法::

    py -3.12 -m tools.audit_p204_notes \
        --docx-dir E:\\zwl\\p201_eval\\eval_docx_p204d \
        --clips-dir E:\\zwl\\p107_work\\clips \
        --out E:\\zwl\\convert\\docs\\baselines\\20270101_p204_audit.json \
        --report E:\\zwl\\convert\\docs\\baselines\\20270101_p204_audit.md

说明：这是规则化自动核对，不是人工逐条看图签核：
- 页眉页脚：把输出 docx 的页眉/页脚文本按页码归一化（空白、标点、数字统一），检查源
  PDF 对应页面的页顶/页底文本是否包含该文本；不同首页时首页不要求默认页眉页脚。
- 题注配对：把 Caption 样式段落与相邻对象（图片段落/表格）配对，核对“图/Figure”前缀
  是否邻接图片、“表/Table”前缀是否邻接表格；只统计相邻对象的题注，独立题注单列。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import pymupdf
from docx import Document
from docx.oxml.ns import qn

from convert_tool.infrastructure.converters.fidelity.page_header import band_key

_FIGURE_RE = re.compile(
    r"^\s*(?:图\s*(?:\d|[一二三四五六七八九十]|[A-Za-z]|$)|"
    r"(?:figure|fig\.?)\s*(?:\d|[ivxlcdm]+\b|$))",
    re.IGNORECASE,
)
_TABLE_RE = re.compile(
    r"^\s*(?:(?:续|续\s*)?表\s*(?:\d|[一二三四五六七八九十]|[A-Za-z]|$)|"
    r"(?:continued\s+)?table\s*(?:\d|[ivxlcdm]+\b|$))",
    re.IGNORECASE,
)


def _norm(text: str) -> str:
    return band_key(text)


def _source_pages(pdf_path: Path) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    with pymupdf.open(str(pdf_path)) as pdf:
        for page in pdf:
            lines: list[tuple[float, str]] = []
            for block in page.get_text("dict")["blocks"]:
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    text = "".join(span.get("text", "") for span in line.get("spans", [])).strip()
                    if text:
                        lines.append((float(line["bbox"][1]), text))
            lines.sort()
            top = _norm(" ".join(text for _, text in lines[:6]))
            bottom = _norm(" ".join(text for _, text in lines[-6:]))
            result.append((top, bottom))
    return result


def _chrome_hits(text: str, haystack: str) -> bool:
    key = _norm(text)
    if not key:
        return False
    if key in haystack:
        return True
    parts = [_norm(part) for part in re.split(r"[•·|｜]", text) if _norm(part)]
    return bool(parts) and all(part in haystack for part in parts)


def audit_chrome(docx_dir: Path, clips_dir: Path) -> dict:
    items: list[dict] = []
    total = verified = 0
    for folder in sorted(path for path in docx_dir.iterdir() if path.is_dir()):
        index = int(folder.name)
        docx_path = next(folder.glob("*.docx"))
        pdf_path = clips_dir / f"{index:03d}.pdf"
        if not pdf_path.exists():
            continue
        pages = _source_pages(pdf_path)
        document = Document(str(docx_path))
        section = document.sections[0]
        different_first = bool(section.different_first_page_header_footer)

        def add_items(
            where: str,
            paragraphs,
            page_indexes: list[int],
            first_only: bool,
            pages=pages,
            index=index,
        ) -> None:
            nonlocal total, verified
            for paragraph in paragraphs:
                text = paragraph.text.strip()
                if not text:
                    continue
                ok_pages = 0
                for page_index in page_indexes:
                    if page_index >= len(pages):
                        continue
                    top, bottom = pages[page_index]
                    if _chrome_hits(text, top if where == "header" else bottom):
                        ok_pages += 1
                total += len(page_indexes)
                verified += ok_pages
                items.append(
                    {
                        "index": index,
                        "where": where,
                        "text": text,
                        "first_page_only": first_only,
                        "pages": len(page_indexes),
                        "verified_pages": ok_pages,
                        "accuracy": round(ok_pages / len(page_indexes), 4)
                        if page_indexes
                        else 0.0,
                    }
                )

        all_pages = list(range(len(pages)))
        default_pages = list(range(1, len(pages))) if different_first else all_pages
        add_items("header", section.header.paragraphs, default_pages, False)
        add_items("footer", section.footer.paragraphs, default_pages, False)
        if different_first:
            add_items("header", section.first_page_header.paragraphs, [0], True)
            add_items("footer", section.first_page_footer.paragraphs, [0], True)
    return {
        "unique_texts": len(items),
        "page_occurrences": total,
        "verified_occurrences": verified,
        "accuracy": round(verified / total, 4) if total else 0.0,
        "items": items,
    }


def audit_captions(docx_dir: Path) -> dict:
    pairs: list[dict] = []
    standalone = 0
    for folder in sorted(path for path in docx_dir.iterdir() if path.is_dir()):
        index = int(folder.name)
        document = Document(str(next(folder.glob("*.docx"))))
        paragraph_map = {paragraph._p: paragraph for paragraph in document.paragraphs}
        children = [
            child
            for child in document.element.body.iterchildren()
            if child.tag.rsplit("}", 1)[-1] in ("p", "tbl")
        ]
        filtered = []
        for child in children:
            tag = child.tag.rsplit("}", 1)[-1]
            text = "".join(node.text or "" for node in child.iter(qn("w:t"))).strip()
            has_drawing = child.find(".//" + qn("w:drawing")) is not None
            if tag == "tbl" or text or has_drawing:
                filtered.append((child, tag, text, has_drawing))
        for position, (child, tag, _, _) in enumerate(filtered):
            if tag != "p":
                continue
            paragraph = paragraph_map.get(child)
            if paragraph is None or paragraph.style is None or paragraph.style.name != "Caption":
                continue
            text = paragraph.text.strip()
            if not text:
                continue
            if _FIGURE_RE.match(text):
                kind = "figure"
            elif _TABLE_RE.match(text):
                kind = "table"
            else:
                continue
            neighbors: list[str] = []
            for neighbor_position in (position - 1, position + 1):
                if not 0 <= neighbor_position < len(filtered):
                    continue
                _, n_tag, _, n_drawing = filtered[neighbor_position]
                if n_tag == "tbl":
                    neighbors.append("table")
                elif n_drawing:
                    neighbors.append("figure")
            if kind == "figure":
                matched = "figure" in neighbors
                adjacent = matched or "table" in neighbors
            else:
                matched = "table" in neighbors
                adjacent = matched or "figure" in neighbors
            if not adjacent:
                standalone += 1
                continue
            pairs.append(
                {
                    "index": index,
                    "kind": kind,
                    "text": text[:120],
                    "neighbors": neighbors,
                    "correct": matched,
                }
            )
    correct = sum(1 for pair in pairs if pair["correct"])
    return {
        "adjacent_pairs": len(pairs),
        "correct_pairs": correct,
        "wrong_pairs": len(pairs) - correct,
        "standalone_captions": standalone,
        "accuracy": round(correct / len(pairs), 4) if pairs else 0.0,
        "pairs": pairs,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--docx-dir", required=True, type=Path)
    parser.add_argument("--clips-dir", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()

    chrome = audit_chrome(args.docx_dir, args.clips_dir)
    captions = audit_captions(args.docx_dir)
    payload = {"docx_dir": str(args.docx_dir), "chrome": chrome, "captions": captions}
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# P2-04 页眉页脚归属与题注配对核对",
        "",
        f"- 输出目录：`{args.docx_dir}`",
        "- 口径：规则化自动核对（非人工逐条看图签核）。",
        "",
        "## 页眉页脚",
        "",
        f"- 去重文本 **{chrome['unique_texts']}** 条，按页统计 **{chrome['page_occurrences']}** 处；"
        f"源 PDF 页顶/页底命中 **{chrome['verified_occurrences']}** 处，准确率 "
        f"**{chrome['accuracy'] * 100:.1f}%**。",
        f"- 覆盖文档 **{len({item['index'] for item in chrome['items']})}** 份；不同首页处理按 docx 的 `titlePg` 分别核对首页与后续页。",
        "",
        "## 题注配对",
        "",
        f"- 相邻对象的题注 **{captions['adjacent_pairs']}** 对：正确 **{captions['correct_pairs']}**，"
        f"错误 **{captions['wrong_pairs']}**，配对准确率 **{captions['accuracy'] * 100:.1f}%**；"
        f"无相邻对象的独立题注 **{captions['standalone_captions']}** 条（不计入配对准确率）。",
        "",
    ]
    wrong = [pair for pair in captions["pairs"] if not pair["correct"]]
    if wrong:
        lines.extend(["### 配对不符明细", "", "| 切片 | 类型 | 题注 | 相邻对象 |", "|---:|---|---|---|"])
        for pair in wrong:
            lines.append(
                f"| {pair['index']:03d} | {pair['kind']} | {pair['text'].replace('|', '／')} | {', '.join(pair['neighbors'])} |"
            )
        lines.append("")
    args.report.write_text("\n".join(lines), encoding="utf-8")
    print(
        f"chrome {chrome['verified_occurrences']}/{chrome['page_occurrences']} "
        f"({chrome['accuracy'] * 100:.1f}%), captions {captions['correct_pairs']}/"
        f"{captions['adjacent_pairs']} ({captions['accuracy'] * 100:.1f}%)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
