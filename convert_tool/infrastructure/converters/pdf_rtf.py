"""PDF → RTF。

两条路径，按保真度降级：
1. **优先**：`pdf → docx`（现有最佳版面还原）→ 本机 WPS / Microsoft Office 另存 RTF（`wdFormatRTF=6`）。
   出来的 RTF 是完整文档：段落缩进、字体字号、表格都在。
2. **兜底**：没有 Office 时用内置 RTF 1.9 写出器，逐行取文本（沿用字号、粗斜体、颜色），
   分页用 `\\page`。文字与阅读顺序保留，但**不重建表格结构**——RTF 的 `\\trowd` 依赖精确列宽，
   列宽猜错会让整张表错行，宁可按段落退化也不输出错位表格。

降级产物在 RTF 头部 `{\\*\\generator ...}` 里标注 `degraded=text-only`，调用方据此提示用户。
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat

from .contracts import ConversionContext


def _pymupdf():
    import pymupdf

    return pymupdf


# Word 的 wdFormatRTF
_WORD_FORMAT_RTF = 6


def _office_rtf(path: Path) -> str | None:
    """pdf → docx → 套件另存 RTF；套件不可用或失败返回 None（交给内置写出器）。"""
    from convert_tool.infrastructure.external.office_com import OfficeComRunner

    com = OfficeComRunner()
    if not com.supports(FileFormat("docx")):
        return None

    from .pdf import PdfToDocxConverter

    with tempfile.TemporaryDirectory(prefix="convert-rtf-") as raw:
        workdir = Path(raw)
        docx_path = workdir / "source.docx"
        rtf_path = workdir / "source.rtf"
        PdfToDocxConverter().convert(
            ConversionContext(
                key=ConversionKey(FileFormat("pdf"), FileFormat("rtf")),
                source_path=path,
                target_path=docx_path,
            )
        )
        if not docx_path.is_file() or docx_path.stat().st_size == 0:
            return None
        try:
            com.save_as(docx_path, rtf_path, "word", _WORD_FORMAT_RTF)
        except ConversionError:
            return None
        if not rtf_path.is_file() or rtf_path.stat().st_size == 0:
            return None
        return rtf_path.read_text(encoding="latin-1", errors="replace")


def _rtf_escape(text: str) -> str:
    out: list[str] = []
    for char in text:
        if char in "\\{}":
            out.append("\\" + char)
        elif char == "\n":
            out.append(r"\\par ")
        elif ord(char) < 128:
            out.append(char)
        else:
            # RTF 用 \uN? 表示非 ASCII，N 是按 16 位有符号数解释的码位
            code = ord(char)
            if code > 0xFFFF:
                offset = code - 0x10000
                high = 0xD800 + (offset >> 10)
                low = 0xDC00 + (offset & 0x3FF)
                out.append(f"\\u{high - 65536 if high > 32767 else high}?")
                out.append(f"\\u{low - 65536 if low > 32767 else low}?")
            else:
                out.append(f"\\u{code - 65536 if code > 32767 else code}?")
    return "".join(out)


def _color_table(colors: set[str]) -> str:
    if not colors:
        return ""
    entries = [r"\red255\green255\blue255"]  # 索引 1 固定留白
    for value in sorted(colors):
        rgb = value.lstrip("#")
        entries.append(rf"\red{int(rgb[0:2], 16)}\green{int(rgb[2:4], 16)}\blue{int(rgb[4:6], 16)}")
    return r"{\colortbl ;" + "".join(entry + ";" for entry in entries) + "}"


def _fallback_rtf(path: Path, context: ConversionContext) -> str:
    """内置写出器：按页取行，保留字号 / 粗体 / 斜体 / 颜色，页间显式分页。"""
    pymupdf = _pymupdf()
    from .pdf import _ensure_decryptable

    document = pymupdf.open(path)
    colors: set[str] = set()
    pages: list[list[dict[str, Any]]] = []
    try:
        _ensure_decryptable(document)
        if document.page_count == 0:
            raise ConversionError("PDF 中没有可导出的页面")
        total = document.page_count
        for index, page in enumerate(document):
            context.abort_if_requested()
            lines: list[dict[str, Any]] = []
            for block in page.get_text("dict").get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    parts: list[str] = []
                    size = 0.0
                    bold = italic = False
                    color = "#000000"
                    for span in line.get("spans", []):
                        text = span.get("text", "")
                        if not text:
                            continue
                        parts.append(text)
                        size = max(size, float(span.get("size", 10.0)))
                        flags = int(span.get("flags", 0))
                        bold = bold or bool(flags & 16)
                        italic = italic or bool(flags & 2)
                        raw = span.get("color", 0)
                        if isinstance(raw, int):
                            color = f"#{raw & 0xFFFFFF:06x}"
                    text = "".join(parts).strip()
                    if not text:
                        continue
                    colors.add(color)
                    lines.append(
                        {
                            "text": text,
                            "size": size,
                            "bold": bold,
                            "italic": italic,
                            "color": color,
                        }
                    )
            pages.append(lines)
            context.progress((index + 1) * 100 / total)
    finally:
        document.close()

    if not any(pages):
        raise ConversionError(
            "该 PDF 没有文本层（疑似扫描件）；请先做 OCR，或改用「PDF → 图片」导出"
        )

    ordered = sorted(colors)
    header = (
        r"{\rtf1\ansi\deff0\uc1"
        + r"{\fonttbl{\f0\fnil\fcharset134 Microsoft YaHei;}{\f1\fnil\fcharset0 Calibri;}}"
        + _color_table(colors)
        + "\n"
        + r"{\*\generator convert_tool (degraded=text-only);}"
    )
    body: list[str] = []
    for page_index, lines in enumerate(pages):
        if page_index:
            body.append(r"\page ")
        for line in lines:
            size_half_points = max(2, round(line["size"] * 2))
            color_index = 2 + ordered.index(line["color"]) if ordered else 0
            style = [rf"\fs{size_half_points}", rf"\cf{color_index}"]
            if line["bold"]:
                style.append(r"\b")
            if line["italic"]:
                style.append(r"\i")
            body.append(r"{\pard " + "".join(style) + " " + _rtf_escape(line["text"]) + r"\par}")
    return header + "\n" + "\n".join(body) + "\n}\n"


class PdfToRtfConverter:
    def convert(self, context: ConversionContext) -> None:
        context.abort_if_requested()
        rtf = _office_rtf(context.source_path)
        if rtf is None:
            rtf = _fallback_rtf(context.source_path, context)
        context.abort_if_requested()
        # RTF 是 7 位字节流，非 ASCII 已在 \uN? 里编码，故按 latin-1 落盘
        context.target_path.write_text(rtf, encoding="latin-1", errors="replace")
