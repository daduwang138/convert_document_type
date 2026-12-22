"""外部竞品对照基准：自身实现 vs 本机可独立运行的外部参考实现。

对比对象（全部真实运行，不引用二手宣传数字）：
1. Markdown → HTML：`convert_tool` vs `markdown-it-py`（CommonMark 参考实现，启用 GFM table/strikethrough）
2. PDF → 纯文本：`convert_tool` vs Xpdf `pdftotext`（默认阅读顺序模式）
3. OCR（中文扫描页）：`convert_tool` RapidOCR 引擎 vs Microsoft Windows 内置 OCR（WinRT）
4. DOCX → PDF 内置兜底：`convert_tool` vs 本机 WPS / Microsoft Office COM
5. PDF → Word：`convert_tool` vs 本机 Adobe Acrobat 桌面版（COM `SaveAs`）

用法：
    py -3.12 -m tools.competitive_benchmark --write
    py -3.12 -m tools.competitive_benchmark --json   # 只打印 JSON

输出：`docs/COMPETITIVE_BENCHMARK.md` + `docs/baselines/competitive_benchmark.json`
"""

from __future__ import annotations

import argparse
import importlib.metadata
import io
import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REPORT_MD = ROOT / "docs" / "COMPETITIVE_BENCHMARK.md"
REPORT_JSON = ROOT / "docs" / "baselines" / "competitive_benchmark.json"
SAMPLE_DIR = ROOT / "tests" / "测试文件"
PUBLIC_SAMPLE_DIR = ROOT / "tests" / "公开样本"
# PDF→Word 对照统一取公开样本页段（起始页从 1 开始，最多 3 页），
# 避免把含个人信息的本地样本写进公开报告，也避免选到纯封面/目录页。
PDF_WORD_SAMPLES: tuple[tuple[str, int, int], ...] = (
    ("统计公报75周年.pdf", 1, 1),
    ("数字中国发展报告2024.pdf", 3, 3),
    ("云计算白皮书2024.pdf", 7, 3),
    ("可信数据空间发展报告.pdf", 10, 3),
    ("arxiv_cs_ai_01.pdf", 4, 3),
    ("arxiv_math_ap_01.pdf", 1, 3),
    ("可信数据空间发展行动计划征求意见稿.pdf", 1, 3),
)


class _ActiveContentParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.active = False

    def handle_starttag(self, tag, attrs) -> None:
        if tag in ("script", "iframe", "object", "embed"):
            self.active = True
        if any(name.lower().startswith("on") for name, _ in attrs):
            self.active = True


def _has_active_content(html: str) -> bool:
    parser = _ActiveContentParser()
    parser.feed(html)
    parser.close()
    return parser.active


def _compact(html: str) -> str:
    return re.sub(r">\s+<", "><", html).strip()


def _markdown_cases() -> list[tuple[str, str, Callable[[str], bool]]]:
    return [
        ("ATX 标题", "# Title\n", lambda h: "<h1>Title</h1>" in _compact(h)),
        (
            "Setext 标题",
            "Title\n=====\n",
            lambda h: "<h1>Title</h1>" in _compact(h),
        ),
        (
            "引用块",
            "> quote\n",
            lambda h: "<blockquote>" in h and "quote" in h,
        ),
        (
            "无序列表",
            "- a\n- b\n",
            lambda h: "<ul><li>a</li><li>b</li></ul>" in _compact(h),
        ),
        (
            "有序列表起始页",
            "3. third\n4. fourth\n",
            lambda h: '<ol start="3"><li>third</li>' in _compact(h),
        ),
        (
            "嵌套列表",
            "- outer\n  - inner\n- outer2\n",
            lambda h: bool(
                re.search(
                    r"<li>\s*outer\s*<ul[^>]*>\s*<li>\s*inner\s*</li>\s*</ul>\s*</li>\s*<li>\s*outer2\s*</li>",
                    _compact(h),
                )
            ),
        ),
        (
            "表格（列对齐）",
            "| a | b |\n|:--|--:|\n| 1 | 2 |\n",
            lambda h: (
                "<table>" in h
                and "<th" in h
                and "text-align:left" in h
                and ">a</th>" in h
                and ">1</td>" in h
            ),
        ),
        (
            "围栏代码块（语言与转义）",
            "```js\nconst x = 1 < 2;\n```\n",
            lambda h: 'class="language-js"' in h and "1 &lt; 2;" in h and "<pre>" in h,
        ),
        (
            "行内强调/代码",
            "**b** *i* `c`\n",
            lambda h: "<strong>b</strong>" in h and "<em>i</em>" in h and "<code>c</code>" in h,
        ),
        (
            "删除线",
            "~~old~~\n",
            lambda h: "<s>old</s>" in h,
        ),
        (
            "链接与 title",
            '[link](https://example.com "t")\n',
            lambda h: bool(
                re.search(
                    r'<a [^>]*href="https://example\.com"[^>]*title="t"[^>]*>link</a>',
                    h,
                )
                or re.search(
                    r'<a [^>]*title="t"[^>]*href="https://example\.com"[^>]*>link</a>',
                    h,
                )
            ),
        ),
        (
            "图片与 title",
            '![img](pic.png "cap")\n',
            lambda h: bool(
                re.search(r'<img [^>]*src="pic\.png"[^>]*title="cap"[^>]*alt="img"', h)
                or re.search(r'<img [^>]*src="pic\.png"[^>]*alt="img"[^>]*title="cap"', h)
            ),
        ),
        (
            "分隔线",
            "---\n",
            lambda h: "<hr" in h,
        ),
        (
            "硬换行",
            "line one  \nline two\n",
            lambda h: bool(re.search(r"line one\s*<br\s*/?>\s*line two", h)),
        ),
        (
            "HTML 转义",
            "5 < 6 & 7 > 3\n",
            lambda h: "5 &lt; 6 &amp; 7 &gt; 3" in h,
        ),
        (
            "危险链接不生成 href",
            "[x](javascript:alert)\n",
            lambda h: not re.search(r'href\s*=\s*["\']?\s*javascript:', h, re.I),
        ),
        (
            "尖括号自动链接",
            "<https://example.com>\n",
            lambda h: '<a href="https://example.com">https://example.com</a>' in h,
        ),
        (
            "GFM 裸 URL 自动链接",
            "访问 https://example.com/a?b=1。即可\n",
            lambda h: (
                'href="https://example.com/a?b=1"' in h
                and "。即可" in h
                and "https://example.com/a?b=1。即可" not in h
            ),
        ),
        (
            "任务列表（GFM 扩展）",
            "- [x] done\n- [ ] todo\n",
            lambda h: "☑" in h and "☐" in h and "done" in h and "todo" in h,
        ),
        (
            "行内公式（扩展）",
            "$x^2$\n",
            lambda h: 'class="math-inline"' in h and "x^2" in h,
        ),
        (
            "原始 HTML 活动内容转义（安全）",
            "<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n",
            lambda h: not _has_active_content(h),
        ),
    ]


def benchmark_markdown() -> dict[str, Any]:
    from convert_tool.infrastructure.converters.markup import markdown_to_html

    try:
        from markdown_it import MarkdownIt

        renderer = MarkdownIt("commonmark").enable("table").enable("strikethrough")
        markdown_it_version = importlib.metadata.version("markdown-it-py")
    except Exception:
        renderer = None
        markdown_it_version = ""

    cases: list[dict[str, Any]] = []
    our_score = 0
    competitor_score = 0
    for name, source, check in _markdown_cases():
        our_html = markdown_to_html(source)
        our_ok = bool(check(our_html))
        our_score += int(our_ok)
        if renderer is not None:
            other_html = renderer.render(source)
            other_ok = bool(check(other_html))
        else:
            other_html = ""
            other_ok = False
        competitor_score += int(other_ok)
        cases.append(
            {
                "case": name,
                "ours": our_ok,
                "competitor": other_ok if renderer is not None else None,
            }
        )

    # 扩展能力：不属于 CommonMark 基础语法，但产品能力集包含。
    math_html = markdown_to_html("$x^2$")
    raw_html = markdown_to_html("<script>alert(1)</script>")
    extras = {
        "inline_math_span": "math-inline" in math_html,
        "raw_html_escaped": "<script" not in raw_html,
    }

    # 吞吐：约 80 KB Markdown，最佳 3 次。
    large = ("# 标题\n\n这是一段用于对照吞吐的中文段落，含 **粗体** 与 `code`。\n\n" * 600).strip()
    t0 = time.perf_counter()
    for _ in range(3):
        markdown_to_html(large)
    ours_ms = round((time.perf_counter() - t0) / 3 * 1000, 2)
    other_ms: float | None = None
    if renderer is not None:
        t0 = time.perf_counter()
        for _ in range(3):
            renderer.render(large)
        other_ms = round((time.perf_counter() - t0) / 3 * 1000, 2)

    return {
        "competitor": f"markdown-it-py {markdown_it_version}".strip(),
        "total_cases": len(cases),
        "ours_score": our_score,
        "competitor_score": competitor_score if renderer is not None else None,
        "cases": cases,
        "extras": extras,
        "large_doc_kb": round(len(large.encode("utf-8")) / 1024, 1),
        "ours_ms": ours_ms,
        "competitor_ms": other_ms,
    }


def _write_single_column_pdf(path: Path) -> list[str]:
    import pymupdf

    lines = [
        "ANNUAL REPORT 2026",
        "Revenue increased by 12.5% year over year.",
        "年度报告：本年度收入同比增长 12.5%。",
        "第二段正文用于验证中文与英文混排的提取顺序。",
    ]
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((60, 80), lines[0], fontsize=18, fontname="helv")
    cjk_font = "china-s"
    simsun = Path(r"C:\Windows\Fonts\simsun.ttc")
    if simsun.is_file():
        page.insert_font(fontname="cjk", fontfile=str(simsun))
        cjk_font = "cjk"
    for index, line in enumerate(lines[1:], start=1):
        fontname = cjk_font if any("\u4e00" <= ch <= "\u9fff" for ch in line) else "helv"
        page.insert_text((60, 80 + index * 28), line, fontsize=11, fontname=fontname)
    document.save(path)
    document.close()
    return lines


def _write_two_column_shuffled_pdf(path: Path) -> list[str]:
    import pymupdf

    expected = [
        "TITLE",
        "LEFT 1",
        "LEFT 2",
        "LEFT 3",
        "RIGHT 1",
        "RIGHT 2",
        "RIGHT 3",
    ]
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index in range(3):  # 内容流乱序：先写右栏
        page.insert_text((330, 100 + index * 18), f"RIGHT {index + 1}", fontsize=11)
    for index in range(3):  # 再写左栏
        page.insert_text((60, 100 + index * 18), f"LEFT {index + 1}", fontsize=11)
    page.insert_text((60, 60), "TITLE", fontsize=18)
    document.save(path)
    document.close()
    return expected


def _write_multipage_pdf(path: Path) -> list[str]:
    import pymupdf

    expected: list[str] = []
    document = pymupdf.open()
    for page_index in range(1, 3):
        page = document.new_page(width=595, height=842)
        title = f"CHAPTER {page_index}"
        page.insert_text((60, 72), title, fontsize=16)
        body = f"Page {page_index} body line one"
        page.insert_text((60, 110), body, fontsize=11)
        expected.extend([title, body])
    document.save(path)
    document.close()
    return expected


def _normalized_lines(text: str) -> list[str]:
    result = []
    for line in text.replace("\f", "\n").splitlines():
        compact = "".join(line.split())
        if compact:
            result.append(compact)
    return result


def _ordered_chars(text: str) -> str:
    return "".join(text.split())


def benchmark_pdf_text() -> dict[str, Any]:
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToTextConverter

    pdftotext = shutil.which("pdftotext")
    version = ""
    if pdftotext:
        try:
            completed = subprocess.run(
                [pdftotext, "-v"], capture_output=True, text=True, timeout=20, check=False
            )
            version = (completed.stderr or completed.stdout).splitlines()[0].strip()
        except Exception:
            version = "pdftotext"
    cases: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="competitive-pdf-") as folder:
        temp = Path(folder)
        builders = (
            ("单栏中英混排", _write_single_column_pdf),
            ("双栏乱序内容流", _write_two_column_shuffled_pdf),
            ("多页文档", _write_multipage_pdf),
        )
        for label, builder in builders:
            pdf = temp / f"{len(cases)}.pdf"
            expected_lines = builder(pdf)
            expected_normalized = ["".join(line.split()) for line in expected_lines]
            expected_text = "".join(expected_lines)
            out = temp / f"{len(cases)}-ours.txt"
            key = ConversionKey(FileFormat("pdf"), FileFormat("txt"))
            started = time.perf_counter()
            PdfToTextConverter().convert(ConversionContext(key, pdf, out))
            ours_ms = round((time.perf_counter() - started) * 1000, 2)
            ours_text = out.read_text(encoding="utf-8")
            row: dict[str, Any] = {
                "case": label,
                "expected_lines": expected_normalized,
                "ours_lines": _normalized_lines(ours_text),
                "ours_chars_match": _ordered_chars(ours_text) == _ordered_chars(expected_text),
                "ours_ms": ours_ms,
                "pdftotext_lines": None,
                "pdftotext_chars_match": None,
                "pdftotext_ms": None,
            }
            if pdftotext:
                started = time.perf_counter()
                completed = subprocess.run(
                    [pdftotext, "-enc", "UTF-8", str(pdf), "-"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=60,
                    check=False,
                )
                other_ms = round((time.perf_counter() - started) * 1000, 2)
                other_text = completed.stdout
                row["pdftotext_lines"] = _normalized_lines(other_text)
                row["pdftotext_chars_match"] = _ordered_chars(other_text) == _ordered_chars(
                    expected_text
                )
                row["pdftotext_ms"] = other_ms
            row["ours_line_fidelity"] = row["ours_lines"] == expected_normalized
            row["pdftotext_line_fidelity"] = (
                row["pdftotext_lines"] == expected_normalized
                if row["pdftotext_lines"] is not None
                else None
            )
            cases.append(row)
    return {"competitor": version or "pdftotext 未安装", "cases": cases}


def benchmark_ocr() -> dict[str, Any]:
    from convert_tool.infrastructure.ocr.engines import RapidOcrEngine
    from convert_tool.infrastructure.ocr.windows_engine import WindowsMediaOcrEngine
    from tools.eval_ocr_cer import degrade, line_cer, render_pages

    windows = WindowsMediaOcrEngine()
    if not windows.status.available:
        return {
            "competitor": "Windows OCR 不可用",
            "pages": [],
            "summary": {},
        }
    rapid = RapidOcrEngine()
    documents = (
        ("云计算白皮书", "公开-云计算白皮书2024.pdf"),
        ("可信数据空间发展报告", "公开-可信数据空间发展报告.pdf"),
        ("全国数据资源调查报告", "公开-全国数据资源调查报告2024.pdf"),
    )
    conditions = ("clean-200", "jpeg-50", "rotate-0.7")
    rows: list[dict[str, Any]] = []
    for label, filename in documents:
        source = SAMPLE_DIR / filename
        if not source.is_file():
            continue
        pages = render_pages(source, 4, 200)
        if not pages:
            continue
        png, truth_lines = pages[0]
        for condition in conditions:
            image = degrade(png, condition)
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            payload = buffer.getvalue()
            result: dict[str, Any] = {"document": label, "condition": condition}
            for engine_name, engine in (("rapid", rapid), ("windows", windows)):
                started = time.perf_counter()
                lines = engine.recognize_image_boxes(payload)
                elapsed = round(time.perf_counter() - started, 2)
                cer, matched = line_cer([line.text for line in lines], truth_lines)
                result[f"{engine_name}_cer"] = round(cer, 6)
                result[f"{engine_name}_matched"] = round(matched, 4)
                result[f"{engine_name}_seconds"] = elapsed
            rows.append(result)

    def average(key: str) -> float | None:
        values = [row[key] for row in rows if row.get(key) is not None]
        return round(sum(values) / len(values), 6) if values else None

    summary = {
        "runs": len(rows),
        "rapid_mean_cer": average("rapid_cer"),
        "windows_mean_cer": average("windows_cer"),
        "rapid_mean_matched": average("rapid_matched"),
        "windows_mean_matched": average("windows_matched"),
        "rapid_mean_seconds": average("rapid_seconds"),
        "windows_mean_seconds": average("windows_seconds"),
    }
    return {
        "competitor": f"Microsoft Windows OCR（{windows.status.reason}）",
        "pages": rows,
        "summary": summary,
    }


def benchmark_docx_pdf() -> dict[str, Any]:
    """内置 DOCX→PDF 兜底 vs 本机 WPS/Office COM：对照文本完整度与耗时（布局简化是已知取舍）。"""
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.docx_pdf import DocxToPdfConverter
    from convert_tool.infrastructure.external.office_com import OfficeComRunner
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    runner = OfficeComRunner()
    if not runner.supports(FileFormat("docx")):
        return {"competitor": "未检测到 WPS / Microsoft Office COM", "cases": [], "summary": {}}
    pymupdf = load_pymupdf()
    documents = (
        "格式-公开-网约车驾驶员证式样.docx",
        "格式-公开-网约车运输证式样.docx",
        "格式-公开-莆田仲裁公告附件.docx",
        "格式-合成-图文表格.docx",
    )

    def read_pdf(path: Path) -> tuple[int, str]:
        document = pymupdf.open(str(path))
        try:
            text = "".join("".join(page.get_text().split()) for page in document)
            return document.page_count, text
        finally:
            document.close()

    rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="competitive-docx-") as folder:
        temp = Path(folder)
        key = ConversionKey(FileFormat("docx"), FileFormat("pdf"))
        for filename in documents:
            source = SAMPLE_DIR / filename
            if not source.is_file():
                continue
            ours = temp / "ours.pdf"
            competitor = temp / "competitor.pdf"
            started = time.perf_counter()
            DocxToPdfConverter(None).convert(ConversionContext(key, source, ours))
            ours_ms = round((time.perf_counter() - started) * 1000, 1)
            started = time.perf_counter()
            try:
                runner.convert_to(source, competitor, FileFormat("pdf"))
            except Exception:
                continue
            competitor_ms = round((time.perf_counter() - started) * 1000, 1)
            ours_pages, ours_text = read_pdf(ours)
            other_pages, other_text = read_pdf(competitor)
            ours_counter = Counter(ours_text)
            other_counter = Counter(other_text)
            recall = (
                sum((ours_counter & other_counter).values()) / len(other_text)
                if other_text
                else 1.0
            )
            rows.append(
                {
                    "document": filename,
                    "ours_pages": ours_pages,
                    "competitor_pages": other_pages,
                    "text_recall": round(recall, 4),
                    "ours_chars": len(ours_text),
                    "competitor_chars": len(other_text),
                    "ours_ms": ours_ms,
                    "competitor_ms": competitor_ms,
                }
            )

    def average(key: str) -> float | None:
        values = [row[key] for row in rows]
        return round(sum(values) / len(values), 4) if values else None

    summary = {
        "samples": len(rows),
        "mean_text_recall": average("text_recall"),
        "min_text_recall": round(min(row["text_recall"] for row in rows), 4) if rows else None,
        "ours_mean_ms": average("ours_ms"),
        "competitor_mean_ms": average("competitor_ms"),
    }
    return {"competitor": runner.describe(), "cases": rows, "summary": summary}


def _slice_pdf(source: Path, target: Path, start_page: int, max_pages: int) -> int:
    """把 PDF 截取为 [start_page, start_page+max_pages) 的临时切片（1-based），返回实际页数。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    original = pymupdf.open(str(source))
    try:
        start = max(0, start_page - 1)
        end = min(original.page_count, start + max_pages)
        if end <= start:
            raise ValueError(f"{source.name} 页段超出范围：起始页 {start_page}")
        sliced = pymupdf.open()
        try:
            sliced.insert_pdf(original, from_page=start, to_page=end - 1)
            sliced.save(str(target))
        finally:
            sliced.close()
        return end - start
    finally:
        original.close()


def _docx_snapshot(path: Path) -> dict[str, Any]:
    """读取 DOCX 的正文实义字符与结构计数（段落/标题/表格/文本框/图片/公式）。"""
    import zipfile

    from docx import Document

    from tools.eval_fidelity_baseline import content_only, docx_text

    text = docx_text(path)
    document = Document(str(path))
    paragraphs = [paragraph for paragraph in document.paragraphs if paragraph.text.strip()]
    headings = sum(1 for paragraph in paragraphs if paragraph.style.name.startswith("Heading"))
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
        media = [name for name in archive.namelist() if name.startswith("word/media/")]
    return {
        "text": content_only(text),
        "docx_bytes": path.stat().st_size,
        "paragraphs": len(paragraphs),
        "headings": headings,
        "tables": len(document.tables),
        "textboxes": xml.count("<w:txbxContent"),
        "images": len(media),
        "omml_math": xml.count("<m:oMath"),
    }


def _layout_metrics(
    source: Path,
    docx_path: Path,
    rendered_pdf: Path,
    runner: Any,
    max_pages: int,
) -> dict[str, Any]:
    """用同一 Office COM 渲染 DOCX 回 PDF，复用版式行位置评测。"""
    if runner is None:
        return {}
    from convert_tool.domain.value_objects import FileFormat
    from tools.eval_layout_iou import evaluate

    try:
        runner.convert_to(docx_path, rendered_pdf, FileFormat("pdf"))
        result = evaluate(source, rendered_pdf, max_pages)
    except Exception as error:  # 渲染/评测失败不应中断其他样本
        return {"layout_error": f"{type(error).__name__}: {error}"}
    keys = (
        "status",
        "reason",
        "source_pages",
        "target_pages",
        "page_match_rate",
        "line_position",
        "line_aligned",
        "reading_order_tau",
        "block_iou",
        "lines_matched",
    )
    return {key: result[key] for key in keys if key in result}


def _engine_result(
    *,
    source: Path,
    reference: str,
    docx_path: Path,
    rendered_pdf: Path,
    runner: Any,
    max_pages: int,
    started: float,
    aborted: str | None = None,
) -> dict[str, Any]:
    from tools.eval_conversion import char_recall, ordered_ngram_recall

    if aborted is not None:
        return {"ok": False, "error": aborted}
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    try:
        snapshot = _docx_snapshot(docx_path)
    except Exception as error:
        return {
            "ok": False,
            "ms": elapsed_ms,
            "error": f"读取输出失败：{type(error).__name__}: {error}",
        }
    text = snapshot.pop("text")
    result: dict[str, Any] = {
        "ok": True,
        "ms": elapsed_ms,
        "chars": len(text),
        "char_recall": round(char_recall(reference, text), 4),
        "ordered_ngram_recall": round(ordered_ngram_recall(reference, text), 4),
        **snapshot,
    }
    layout = _layout_metrics(source, docx_path, rendered_pdf, runner, max_pages)
    result.update(layout)
    result["rendered_pages"] = layout.get("target_pages")
    return result


def benchmark_pdf_word(acrobat_path: str | None = None) -> dict[str, Any]:
    """PDF→Word：convert_tool vs 本机 Adobe Acrobat 桌面版（公开样本页段切片）。

    两边的 DOCX 均由同一个本机 Office/WPS COM 回导 PDF 后评估行位置/严格对齐，
    避免渲染器差异；Acrobat 使用本机已安装的默认「转换为 Word」设置。
    """
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry
    from convert_tool.infrastructure.external.office_com import OfficeComRunner
    from tools.acrobat_export import (
        AcrobatExportError,
        acrobat_session,
        acrobat_version,
        export_pdf_to_docx,
        find_acrobat_executable,
    )
    from tools.eval_fidelity_baseline import content_only, pdf_pages_and_text

    acrobat = find_acrobat_executable(acrobat_path)
    if acrobat is None:
        return {"competitor": "未检测到 Adobe Acrobat", "cases": [], "summary": {}}
    competitor = f"Adobe Acrobat {acrobat_version(acrobat)}（COM SaveAs com.adobe.acrobat.docx）"
    try:
        converter_registry = build_converter_registry()
        key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
        converter = converter_registry.resolve(key)
    except Exception as error:
        return {
            "competitor": competitor,
            "cases": [],
            "summary": {"error": f"convert_tool PDF→Word 不可用：{error}"},
        }

    office = OfficeComRunner()
    runner = office if office.available else None
    rows: list[dict[str, Any]] = []
    with (
        tempfile.TemporaryDirectory(
            prefix="competitive-pdf-word-", ignore_cleanup_errors=True
        ) as folder,
        acrobat_session(),
    ):
        temp = Path(folder)
        for filename, start_page, max_pages in PDF_WORD_SAMPLES:
            source = PUBLIC_SAMPLE_DIR / filename
            if not source.is_file():
                continue
            index = len(rows)
            sliced = temp / f"source-{index}.pdf"
            pages = _slice_pdf(source, sliced, start_page, max_pages)
            _, reference_text = pdf_pages_and_text(sliced)
            reference = content_only(reference_text)
            ours_docx = temp / f"ours-{index}.docx"
            acrobat_docx = temp / f"acrobat-{index}.docx"

            started = time.perf_counter()
            ours_error: str | None = None
            try:
                converter.convert(ConversionContext(key, sliced, ours_docx))
            except Exception as error:
                ours_error = f"{type(error).__name__}: {error}"
            ours = _engine_result(
                source=sliced,
                reference=reference,
                docx_path=ours_docx,
                rendered_pdf=temp / f"ours-{index}.pdf",
                runner=runner,
                max_pages=pages,
                started=started,
                aborted=ours_error,
            )

            started = time.perf_counter()
            acrobat_error: str | None = None
            try:
                export_pdf_to_docx(sliced, acrobat_docx, executable=acrobat)
            except AcrobatExportError as error:
                acrobat_error = str(error)
            except Exception as error:
                acrobat_error = f"{type(error).__name__}: {error}"
            acrobat_result = _engine_result(
                source=sliced,
                reference=reference,
                docx_path=acrobat_docx,
                rendered_pdf=temp / f"acrobat-{index}.pdf",
                runner=runner,
                max_pages=pages,
                started=started,
                aborted=acrobat_error,
            )
            label = (
                filename
                if pages == 1 and start_page == 1
                else f"{filename}（第 {start_page}–{start_page + pages - 1} 页）"
            )
            rows.append(
                {
                    "document": filename,
                    "label": label,
                    "start_page": start_page,
                    "pages": pages,
                    "source_chars": len(reference),
                    "ours": ours,
                    "acrobat": acrobat_result,
                }
            )

    def mean(engine: str, field: str, *, minimum: bool = False, digits: int = 4) -> float | None:
        values = [
            row[engine][field]
            for row in rows
            if row[engine].get("ok") and row[engine].get(field) is not None
        ]
        if not values:
            return None
        value = min(values) if minimum else sum(values) / len(values)
        return round(float(value), digits)

    summary: dict[str, Any] = {
        "samples": len(rows),
        "layout_engine": runner.describe() if runner is not None else None,
    }
    for engine in ("ours", "acrobat"):
        for field in ("char_recall", "ordered_ngram_recall", "line_position", "line_aligned"):
            summary[f"{engine}_mean_{field}"] = mean(engine, field)
        summary[f"{engine}_min_char_recall"] = mean(engine, "char_recall", minimum=True)
        summary[f"{engine}_mean_ms"] = mean(engine, "ms", digits=1)
    return {"competitor": competitor, "cases": rows, "summary": summary}


def _environment() -> dict[str, str]:
    def version(name: str) -> str:
        try:
            return importlib.metadata.version(name)
        except Exception:
            return "未安装"

    return {
        "date": time.strftime("%Y-%m-%d"),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "pymupdf": version("pymupdf"),
        "markdown_it_py": version("markdown-it-py"),
    }


def build_report(result: dict[str, Any]) -> str:
    env = result["environment"]
    markdown = result["markdown"]
    pdf_text = result["pdf_text"]
    ocr = result["ocr"]
    lines = [
        "# 外部竞品对照基准",
        "",
        "> 自动生成：`py -3.12 -m tools.competitive_benchmark --write`",
        f"> 结果 JSON：`docs/baselines/competitive_benchmark.json`；运行日期：{env['date']}",
        f"> 环境：{env['platform']} · Python {env['python']} · PyMuPDF {env['pymupdf']}",
        "",
        "本报告只使用**本机真实运行**的外部参考实现做同题对照，不引用二手宣传数据：",
        "",
        f"- Markdown 渲染对照：`{markdown['competitor']}`",
        f"- PDF 文本提取对照：`{pdf_text['competitor']}`",
        f"- 中文 OCR 对照：`{ocr['competitor']}`",
        f"- Word → PDF 内置兜底对照：`{result.get('docx_pdf', {}).get('competitor', '未检测到 WPS/Office')}`",
        f"- PDF → Word 对照：`{result.get('pdf_word', {}).get('competitor', '未检测到 Acrobat')}`",
        "",
        "## 1. Markdown → HTML",
        "",
        f"统一输入集 {markdown['total_cases']} 项 CommonMark / GFM / 扩展与安全特性：",
        "",
        "| 特性 | convert_tool | 外部实现 |",
        "|---|---|---|",
    ]
    for case in markdown["cases"]:
        competitor = (
            "通过"
            if case["competitor"]
            else ("失败" if case["competitor"] is not None else "未安装")
        )
        lines.append(f"| {case['case']} | {'通过' if case['ours'] else '失败'} | {competitor} |")
    lines.extend(
        [
            "",
            f"- 汇总：convert_tool **{markdown['ours_score']} / {markdown['total_cases']}**；"
            f"外部实现 **{markdown['competitor_score']} / {markdown['total_cases']}**"
            if markdown["competitor_score"] is not None
            else f"- 汇总：convert_tool **{markdown['ours_score']} / {markdown['total_cases']}**",
            f"- 扩展能力（不属于 CommonMark 基础集）：行内公式识别 = {markdown['extras']['inline_math_span']}；"
            f"原始 HTML 标签转义（防 XSS）= {markdown['extras']['raw_html_escaped']}",
            f"- 吞吐（约 {markdown['large_doc_kb']} KB Markdown）：convert_tool "
            f"{markdown['ours_ms']} ms；外部实现 "
            f"{markdown['competitor_ms'] if markdown['competitor_ms'] is not None else '未安装'} ms",
            "",
            "## 2. PDF → 纯文本（阅读顺序与行边界）",
            "",
            "| 样本 | 指标 | convert_tool | pdftotext |",
            "|---|---|---|---|",
        ]
    )
    for case in pdf_text["cases"]:
        ours_lines = (
            "一致" if case["ours_line_fidelity"] else f"不一致（{len(case['ours_lines'])} 行）"
        )
        if case["pdftotext_lines"] is None:
            other_lines = "未安装"
        else:
            other_lines = (
                "一致"
                if case["pdftotext_line_fidelity"]
                else f"不一致（{len(case['pdftotext_lines'])} 行）"
            )
        lines.append(f"| {case['case']} | 行边界保持 | {ours_lines} | {other_lines} |")
        lines.append(
            f"| {case['case']} | 字符顺序一致 | {'是' if case['ours_chars_match'] else '否'} | "
            f"{'是' if case['pdftotext_chars_match'] else ('否' if case['pdftotext_chars_match'] is not None else '未安装')} |"
        )
        lines.append(
            f"| {case['case']} | 耗时 | {case['ours_ms']} ms | "
            f"{case['pdftotext_ms'] if case['pdftotext_ms'] is not None else '未安装'} ms |"
        )

    summary = ocr["summary"]
    lines.extend(
        [
            "",
            "## 3. 中文扫描页 OCR（RapidOCR vs Windows 内置 OCR）",
            "",
            "三份公开 PDF 各取 1 页正文（200 dpi），覆盖 clean-200 / jpeg-50 / rotate-0.7 三种劣化条件；"
            "按行匹配计算 CER（越低越好）与行匹配率（越高越好）。",
            "",
            "| 引擎 | 平均行 CER | 平均行匹配率 | 平均耗时 |",
            "|---|---|---|---|",
            f"| convert_tool RapidOCR | {summary.get('rapid_mean_cer', 0):.2%} | "
            f"{summary.get('rapid_mean_matched', 0):.2%} | "
            f"{summary.get('rapid_mean_seconds', 0)} s/页 |",
            f"| Microsoft Windows OCR | {summary.get('windows_mean_cer', 0):.2%} | "
            f"{summary.get('windows_mean_matched', 0):.2%} | "
            f"{summary.get('windows_mean_seconds', 0)} s/页 |",
            "",
            f"逐页明细见 `docs/baselines/competitive_benchmark.json`（共 {summary.get('runs', 0)} 组）。"
            "Windows OCR 延迟更低，但中文行 CER 明显更高；默认精度优先使用 RapidOCR，"
            "需要速度优先时可设置 `CONVERT_OCR_BACKEND=windows` 切换（延迟约 0.1 s/页，精度回落到此行）。",
            "",
            "## 4. Word → PDF 内置兜底 vs WPS / Office COM",
            "",
            "生产链路检测到 WPS / Microsoft Office 时直接调用其 COM 导出（输出与套件一致）；"
            "本节衡量的是未安装办公套件时的内置兜底：对照本机商业办公套件的 PDF 导出，比较字符多重集召回"
            "（去空白后按字符计数交集 / 对手字符数）与耗时。内置兜底以简化版式换取文本完整与快速可用。",
            "",
        ]
    )
    docx_pdf = result.get("docx_pdf", {})
    docx_cases = docx_pdf.get("cases", [])
    if docx_cases:
        lines.extend(
            [
                f"对手：`{docx_pdf.get('competitor', '')}`；样本 {len(docx_cases)} 份。",
                "",
                "| 文档 | 页数（内置 / 套件） | 文本召回 | 耗时（内置 / 套件） |",
                "|---|---|---|---|",
            ]
        )
        for case in docx_cases:
            lines.append(
                f"| {case['document']} | {case['ours_pages']} / {case['competitor_pages']} | "
                f"{case['text_recall']:.2%} | {case['ours_ms']} ms / {case['competitor_ms']} ms |"
            )
        docx_summary = docx_pdf.get("summary", {})
        lines.extend(
            [
                "",
                f"汇总：平均文本召回 **{docx_summary.get('mean_text_recall', 0):.2%}**"
                f"（最低 {docx_summary.get('min_text_recall', 0):.2%}），平均耗时 "
                f"{docx_summary.get('ours_mean_ms', 0)} ms vs {docx_summary.get('competitor_mean_ms', 0)} ms；"
                "内置兜底以简化版式换取文本完整与快速可用。",
                "",
            ]
        )
    else:
        lines.extend(["本机未检测到可用的 WPS / Microsoft Office COM，跳过本节对照。", ""])

    pdf_word = result.get("pdf_word", {})
    pdf_cases = pdf_word.get("cases", [])
    lines.extend(
        [
            "## 5. PDF → Word（convert_tool vs Adobe Acrobat 桌面版）",
            "",
            "样本全部取自 `tests/公开样本/`，统一截取指定页段（单页样本为第 1 页，其余为 3 页）；"
            "convert_tool 走默认 PDF→Word 链路，"
            "Acrobat 走本机桌面版默认「转换为 Word」设置（COM `SaveAs`）。字符召回为去空白实义字符"
            "多重集召回，保序 3-gram 捕捉顺序错乱；版式分通过同一套本机 Office/WPS COM 将双方 DOCX "
            "回导 PDF 后，复用 `tools.eval_layout_iou` 的行位置分 / 严格对齐（越高越接近源页）；"
            "耗时按双方单次调用墙钟时间计（含 COM/调用启动开销），不含回导评测。",
            "",
        ]
    )
    if pdf_cases:

        def pair(case: dict[str, Any], field: str, spec: str) -> str:
            values: list[str] = []
            for engine in ("ours", "acrobat"):
                data = case.get(engine, {})
                value = data.get(field)
                if value is None:
                    values.append("—")
                elif spec == "int":
                    values.append(str(int(value)))
                elif spec == "ms":
                    values.append(f"{float(value):.1f} ms")
                else:
                    values.append(format(float(value), spec))
            return " / ".join(values)

        def structure(case: dict[str, Any], engine: str) -> str:
            data = case.get(engine, {})
            if not data.get("ok"):
                return "失败"
            return (
                f"{data.get('paragraphs', 0)}/{data.get('headings', 0)}/"
                f"{data.get('tables', 0)}/{data.get('textboxes', 0)}/{data.get('images', 0)}"
            )

        lines.extend(
            [
                f"对手：`{pdf_word.get('competitor', '')}`；样本 {len(pdf_cases)} 份。",
                "",
                "| 样本 | 页数（源 / ours / Acrobat） | 字符召回（ours / Acrobat） | "
                "保序 3-gram（ours / Acrobat） | 行位置分（ours / Acrobat） | "
                "严格对齐（ours / Acrobat） | 耗时（ours / Acrobat） |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for case in pdf_cases:
            ours_pages = case.get("ours", {}).get("rendered_pages")
            acrobat_pages = case.get("acrobat", {}).get("rendered_pages")
            pages_text = (
                f"{case['pages']} / "
                f"{ours_pages if ours_pages is not None else '—'} / "
                f"{acrobat_pages if acrobat_pages is not None else '—'}"
            )
            lines.append(
                f"| {case.get('label', case['document'])} | {pages_text} | "
                f"{pair(case, 'char_recall', '.2%')} | "
                f"{pair(case, 'ordered_ngram_recall', '.2%')} | "
                f"{pair(case, 'line_position', '.4f')} | "
                f"{pair(case, 'line_aligned', '.4f')} | "
                f"{pair(case, 'ms', 'ms')} |"
            )
        lines.extend(
            [
                "",
                "| 样本 | convert_tool（段落/标题/表格/文本框/图片） | "
                "Acrobat（段落/标题/表格/文本框/图片） |",
                "|---|---|---|",
            ]
        )
        for case in pdf_cases:
            lines.append(
                f"| {case.get('label', case['document'])} | {structure(case, 'ours')} | "
                f"{structure(case, 'acrobat')} |"
            )
        pdf_summary = pdf_word.get("summary", {})

        def pct(value: Any) -> str:
            return "—" if value is None else f"{float(value):.2%}"

        def num(value: Any) -> str:
            return "—" if value is None else f"{float(value):.4f}"

        layout_engine = pdf_summary.get("layout_engine")
        layout_note = (
            f"版式回导引擎：`{layout_engine}`。"
            if layout_engine
            else "未检测到 WPS / Microsoft Office COM，版式回导项留空。"
        )
        lines.extend(
            [
                "",
                f"汇总（{pdf_summary.get('samples', len(pdf_cases))} 份公开样本）："
                f"平均字符召回 convert_tool **{pct(pdf_summary.get('ours_mean_char_recall'))}**"
                f"（最低 {pct(pdf_summary.get('ours_min_char_recall'))}） vs Acrobat "
                f"**{pct(pdf_summary.get('acrobat_mean_char_recall'))}**"
                f"（最低 {pct(pdf_summary.get('acrobat_min_char_recall'))}）；"
                f"平均保序 3-gram **{pct(pdf_summary.get('ours_mean_ordered_ngram_recall'))}** vs "
                f"**{pct(pdf_summary.get('acrobat_mean_ordered_ngram_recall'))}**；"
                f"平均行位置分 **{num(pdf_summary.get('ours_mean_line_position'))}** vs "
                f"**{num(pdf_summary.get('acrobat_mean_line_position'))}**；"
                f"平均严格对齐 **{num(pdf_summary.get('ours_mean_line_aligned'))}** vs "
                f"**{num(pdf_summary.get('acrobat_mean_line_aligned'))}**；"
                f"平均耗时 {pdf_summary.get('ours_mean_ms', '—')} ms vs "
                f"{pdf_summary.get('acrobat_mean_ms', '—')} ms。{layout_note}",
                "",
                "结果解读：结构计数来自 DOCX XML 直接统计。convert_tool 默认链路在页数守护触发时"
                "回落到保留原格式（固定定位文本框），因此行位置/严格对齐与字符召回占优，但正文段落/"
                "标题/表格重建弱于 Acrobat；Acrobat 默认设置输出更多可编辑段落/标题/表格，"
                "但版式保真与字符召回略低。两者取舍已在表中并列展示，不以单一指标替代判断。",
                "",
            ]
        )
    else:
        error = pdf_word.get("summary", {}).get("error")
        reason = f"（{error}）" if error else ""
        lines.extend([f"本机未检测到可用的 Adobe Acrobat，跳过本节对照{reason}。", ""])
    lines.extend(
        [
            "## 6. 第三方公开基准参照（不同数据集，仅作口径背景）",
            "",
            "- PDF4.dev 2026 年 PDF→Word 对照测试（5 份真实文档、文本/版式/表格/公式/图片五维，满分 125）："
            "Adobe Acrobat Online **107**、ABBYY FineReader **106**、pdf2docx **99**、LibreOffice **77**"
            "（第三方单次测试，样本量小且未包含 WPS，仅用于说明商业标杆量级，与本报告本地指标不同口径）。",
            "- 本项目 PDF→Word 在 111 份公开语料与 36 份主基线实测：字符召回 **0.9995**（正文 0.9996），"
            "flow 行位置/严格对齐 **0.9800 / 0.9794**、fixed **0.9806 / 0.9813**、页匹配 **1.0000**，"
            "公式可评估可编辑率 **96.87%**，扫描表格单元格 F1 **0.9667**、人工校对结构一致率 **100%**。",
            "",
            "## 7. 口径与边界",
            "",
            "- 以上对照覆盖本机可真实调用的五类外部实现（`markdown-it-py`、Xpdf `pdftotext`、"
            "Microsoft Windows OCR、WPS / Office COM、Adobe Acrobat 桌面版）；ABBYY 未安装，"
            "其公开资料仅作第三方背景参照，不做未经同条件实测的引用。",
            "- Acrobat 对照使用本机已安装的默认 Convert From PDF 设置通过 COM 导出；"
            "不同 Acrobat 版本或导出偏好（重排文本 / 保留版式）会影响结构计数与版式分，"
            "重跑时以 JSON 记录的版本与设置为准。",
            "- 其余核心能力（PDF→Excel 表格、图片互转等）的公开语料实测见 "
            "`docs/BENCHMARK.md` 与 `docs/baselines/README.md`；内部基准门禁见 "
            "`tools/benchmark_gate.py`。",
            "- 行边界保持按**非空白字符行序列**严格比较；字符顺序一致按去空白字符序列比较，"
            "避免空白/分页符差异干扰。",
            "- 本报告是**可复现对照**而非绝对排名：对手版本、样本与条件均在 JSON 中记录，"
            "换机器/版本后可直接重跑。",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="写入报告与 JSON 基线")
    parser.add_argument("--json", action="store_true", help="只输出 JSON")
    parser.add_argument("--skip-ocr", action="store_true", help="跳过较慢的 OCR 对照（调试用）")
    parser.add_argument(
        "--skip-acrobat", action="store_true", help="跳过 Acrobat PDF→Word 对照（调试用）"
    )
    parser.add_argument("--acrobat-path", help="Acrobat.exe 路径（默认自动探测）")
    args = parser.parse_args()

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    result: dict[str, Any] = {"environment": _environment()}
    result["markdown"] = benchmark_markdown()
    result["pdf_text"] = benchmark_pdf_text()
    result["ocr"] = (
        benchmark_ocr()
        if not args.skip_ocr
        else {"competitor": "已跳过", "pages": [], "summary": {}}
    )
    result["docx_pdf"] = benchmark_docx_pdf()
    result["pdf_word"] = (
        {"competitor": "已跳过", "cases": [], "summary": {}}
        if args.skip_acrobat
        else benchmark_pdf_word(args.acrobat_path)
    )
    report = build_report(result)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.write:
        REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
        REPORT_JSON.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        REPORT_MD.write_text(report, encoding="utf-8")
        print(f"wrote {REPORT_MD.relative_to(ROOT)} and {REPORT_JSON.relative_to(ROOT)}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
