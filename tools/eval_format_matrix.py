"""全能力格式矩阵评测：96 条转换能力 × 真实/合成语料，逐条校验输出与内容召回。

与 `eval_p0_formats` / `eval_p6_formats`（合成小样本、逐项断言）互补：本工具用
`tests/测试文件` 里真实的政府附件 / 开源测试文件 / 合成样本跑**端到端**转换，对每条
「源格式 → 目标格式」能力产出：

- 有效性：输出文件存在、非空、能按目标格式打开（ZIP 里件齐全、XML/JSON 可解析、
  图片可解码、PDF/PPTX/XLSX/DOCX 可打开）；
- 内容召回：源与目标都能抽文本时，按字符多重集召回（同 `eval_conversion.char_recall`）；
  图片类目标没有文本，只校验可解码与页数；
- 耗时。

判定：`pass` = 输出全部有效且召回 ≥ 0.99；`warn` = 有效但召回在 [0.9, 0.99)；
`fail` = 任一失败。

    py -3.12 -m tools.eval_format_matrix
    py -3.12 -m tools.eval_format_matrix --output docs/baselines/format_matrix.json \
        --markdown docs/baselines/format_matrix.md
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pymupdf
from PIL import Image

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from tools.eval_conversion import char_recall

SAMPLE_DIR = Path("tests/测试文件")
MAX_PER_PAIR = 3
IMAGE_TARGETS = {"png", "jpg", "jpeg", "bmp", "tif", "tiff", "webp", "gif", "jp2", "heic", "heif"}
IMAGE_SOURCES = IMAGE_TARGETS
ZIP_TARGETS = IMAGE_TARGETS
# 这些源没有稳定的纯文本真值（二进制 Office 旧格式），只校验输出有效
NO_TEXT_SOURCE = {"doc", "xls", "ppt"}
PDF_MAX_BYTES = 2_500_000
PDF_MAX_PAGES = 12
# 输出有效、版面正常，但本机 WPS/Office 的导出行为让文本层不可比：不计字符召回，结果里保留说明
ENVIRONMENT_NOTES = {
    (
        "pptx",
        "pdf",
        "格式-公开-POI页脚演示.pptx",
    ): "本机 WPS 将该演示的文字栅格化为图片（输出有效、版面正确但无文本层），属环境行为",
}
# 合成「表格截图」的真值：图片→Excel 的 OCR 结果按单元格文本比对（此前只校验文件能打开）
TABLE_SHOT_CELLS = [
    ["序号", "项目", "负责人", "进度", "备注"],
    ["1", "格式矩阵评测", "张工", "已完成", "覆盖96条转换能力"],
    ["2", "保真基线回归", "李工", "进行中", "字符召回率统计"],
    ["3", "性能压测", "王工", "待开始", "100页与911页样本"],
    ["4", "界面走查", "赵工", "已完成", "浅色主题与紧凑布局"],
]
TABLE_SHOT_TEXT = "\n".join(cell for row in TABLE_SHOT_CELLS for cell in row)
TABLE_SHOT_TARGETS = {"xlsx"}

_SUFFIX = {
    "latex": ".tex",
    "jpg": ".jpg",
}

_ALNUM_CJK = re.compile(r"[0-9A-Za-z\u4e00-\u9fff]")
_RTF_CODEPAGES = {"936": "gbk", "950": "big5", "1252": "cp1252", "65001": "utf-8", "932": "cp932"}


def _ext(format_name: str) -> str:
    return _SUFFIX.get(format_name, f".{format_name}")


_RTF_DROP_GROUPS = (
    "fonttbl",
    "colortbl",
    "stylesheet",
    "info",
    "pict",
    "listtable",
    "listoverridetable",
)


def _drop_rtf_groups(raw: str) -> str:
    """去掉 `{\\fonttbl ...}` 这类非正文目的地组（否则字体名 SimSun 等会被算进真值）。"""
    out: list[str] = []
    index = 0
    length = len(raw)
    while index < length:
        if raw[index] == "{" and any(
            raw.startswith(f"\\{name}", index + 1) for name in _RTF_DROP_GROUPS
        ):
            depth = 0
            cursor = index
            while cursor < length:
                char = raw[cursor]
                if char == "{" and raw[cursor - 1 : cursor] != "\\":
                    depth += 1
                elif char == "}" and raw[cursor - 1 : cursor] != "\\":
                    depth -= 1
                    if depth == 0:
                        break
                cursor += 1
            index = cursor + 1
        else:
            out.append(raw[index])
            index += 1
    return "".join(out)


def _strip_rtf(raw: str) -> str:
    """只保留可读文字：先解 `\\uN?` 与 `\\'xx` 转义，再去控制字与花括号。

    `\\'xx` 是**按 `\\ansicpg` 指定代码页编码的单字节**（中文 RTF 常见 936=GBK），
    不能逐个按 cp1252 解；这里把一段连续 `\\'xx` 先攒成字节串再整段解码。
    """
    codepage_match = re.search(r"\\ansicpg(\d+)", raw)
    encoding = _RTF_CODEPAGES.get(codepage_match.group(1), "cp1252") if codepage_match else "cp1252"
    raw = _drop_rtf_groups(raw)

    def _unicode(match: re.Match[str]) -> str:
        code = int(match.group(1))
        if code < 0:
            code += 65536
        return chr(code) if 0 < code < 0x110000 else ""

    def _byte_run(match: re.Match[str]) -> str:
        payload = bytes(
            int(hex_pair, 16) for hex_pair in re.findall(r"\\'([0-9a-fA-F]{2})", match.group(0))
        )
        return payload.decode(encoding, "replace")

    text = re.sub(r"\\u(-?\d+)\??", _unicode, raw)
    text = re.sub(r"(?:\\'[0-9a-fA-F]{2})+", _byte_run, text)
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", text)
    return text.replace("{", "").replace("}", "")


def _markdown_text(source: str) -> str:
    """Markdown 源的真值只取「字母数字 + 汉字」：`# * | >` 等语法符号是标记不是内容；
    链接 URL、代码块围栏的语言名（```python 的 python）不算正文。"""
    lines = [line for line in source.splitlines() if not line.strip().startswith("```")]
    text = re.sub(r"\]\([^)]*\)", "]", "\n".join(lines))
    return "".join(_ALNUM_CJK.findall(text))


def _json_strings(payload: object) -> str:
    parts: list[str] = []
    if isinstance(payload, str):
        parts.append(payload)
    elif isinstance(payload, dict):
        for key, value in payload.items():
            parts.append(str(key))
            parts.append(_json_strings(value))
    elif isinstance(payload, list):
        parts.extend(_json_strings(item) for item in payload)
    else:
        parts.append(str(payload))
    return "\n".join(parts)


def extract_text(path: Path) -> str | None:
    """按后缀抽纯文本；抽不出返回 None（图片、旧版 Office 二进制）。"""
    suffix = path.suffix.lower()
    try:
        if suffix == ".pdf":
            document = pymupdf.open(str(path))
            try:
                return "\n".join(page.get_text("text") for page in document)
            finally:
                document.close()
        if suffix == ".docx":
            # 真值只取正文（word/document.xml）：页眉页脚不是正文，且只有页眉的样本
            # 会被判成「正文 0 字」直接跳过召回，而不是误判丢字
            with zipfile.ZipFile(path) as archive:
                if "word/document.xml" not in archive.namelist():
                    return None
                root = ET.fromstring(archive.read("word/document.xml"))
                return "\n".join(node.text or "" for node in root.iter() if node.tag.endswith("}t"))
        if suffix == ".pptx":
            from pptx import Presentation

            slides: list[str] = []
            for slide in Presentation(str(path)).slides:
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        slides.append(shape.text_frame.text)
            return "\n".join(slides)
        if suffix in {".xlsx", ".xlsm"}:
            from openpyxl import load_workbook

            workbook = load_workbook(str(path), read_only=True, data_only=True)
            try:
                cells: list[str] = []
                for sheet in workbook.worksheets:
                    for row in sheet.iter_rows(values_only=True):
                        cells.extend(str(cell) for cell in row if cell is not None)
                return "\n".join(cells)
            finally:
                workbook.close()
        if suffix in {".html", ".htm", ".xhtml"}:
            from convert_tool.infrastructure.converters.markup import html_to_text

            raw = path.read_text(encoding="utf-8", errors="replace")
            # <head>/<title> 是浏览器标签页标题不是正文：产物里常被写成固定「导出标题」，
            # 计入真值会与正文标题重复计一次，按 body 口径比对
            raw = re.sub(r"(?is)<head\b[^>]*>.*?</head\s*>", "", raw)
            return html_to_text(raw)
        if suffix == ".xml":
            root = ET.fromstring(path.read_bytes())
            return "\n".join(text for text in root.itertext() if text.strip())
        if suffix == ".json":
            return _json_strings(json.loads(path.read_text(encoding="utf-8")))
        if suffix == ".csv":
            # CSV 真值按单元格取值比对：`xlsx→csv` 产物与 CSV 源都不再被逗号/引号干扰
            rows = list(
                csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig", errors="replace")))
            )
            return "\n".join(cell for row in rows for cell in row if cell.strip())
        if suffix in {".txt", ".md", ".tex", ".latex", ".log"}:
            return path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".rtf":
            return _strip_rtf(path.read_text(encoding="latin-1", errors="replace"))
        if suffix == ".odt":
            with zipfile.ZipFile(path) as archive:
                root = ET.fromstring(archive.read("content.xml"))
                return "\n".join(node.text or "" for node in root.iter() if node.tag.endswith("}p"))
        if suffix == ".epub":
            parts: list[str] = []
            with zipfile.ZipFile(path) as archive:
                for name in archive.namelist():
                    low = name.lower()
                    if not low.endswith((".xhtml", ".html", ".htm")):
                        continue
                    # 目录页（nav/toc）会重复书里已有的章节标题，计入真值会把召回压低
                    if "nav" in low.rsplit("/", 1)[-1] or "toc" in low.rsplit("/", 1)[-1]:
                        continue
                    root = ET.fromstring(archive.read(name))
                    # <head><title> 是章节名重复、<nav> 是目录：都不属于正文
                    for parent in root.iter():
                        for child in list(parent):
                            if child.tag.rsplit("}", 1)[-1].lower() in {"nav", "head"}:
                                parent.remove(child)
                    parts.append("".join(root.itertext()))
            return "\n".join(parts)
        if suffix == ".eml":
            message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
            bodies: list[str] = []
            for part in message.walk():
                if part.get_content_type() == "text/plain":
                    bodies.append(str(part.get_content()))
            return "\n".join(bodies)
    except Exception:  # noqa: BLE001 - 抽不出就按无文本处理
        return None
    return None


def _validate_image_bytes(payload: bytes) -> tuple[bool, str]:
    try:
        with Image.open(io.BytesIO(payload)) as image:
            image.load()
            return True, f"{image.width}x{image.height}"
    except Exception as error:  # noqa: BLE001
        return False, f"图片解码失败: {error}"


def validate(path: Path) -> tuple[bool, str]:
    """检查输出能否按目标格式打开；返回 (有效, 说明)。"""
    if not path.is_file():
        return False, "输出文件不存在"
    if path.stat().st_size == 0:
        return False, "输出文件为空"
    suffix = path.suffix.lower()
    if suffix == ".zip":
        try:
            with zipfile.ZipFile(path) as archive:
                names = [n for n in archive.namelist() if not n.endswith("/")]
                if not names:
                    return False, "ZIP 为空"
                bad = []
                for name in names:
                    ok, detail = _validate_image_bytes(archive.read(name))
                    if not ok:
                        bad.append(f"{name}:{detail}")
                return (not bad), f"{len(names)} 张图片" + (f"；坏图 {bad[:2]}" if bad else "")
        except Exception as error:  # noqa: BLE001
            return False, f"ZIP 打开失败: {error}"
    if suffix in {".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".tif", ".webp", ".gif", ".jp2"}:
        return _validate_image_bytes(path.read_bytes())
    if suffix == ".pdf":
        try:
            document = pymupdf.open(str(path))
            try:
                pages = document.page_count
                if pages < 1:
                    return False, "PDF 无页面"
                return True, f"{pages} 页"
            finally:
                document.close()
        except Exception as error:  # noqa: BLE001
            return False, f"PDF 打开失败: {error}"
    if suffix in {".docx", ".pptx", ".xlsx"}:
        try:
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
                if suffix == ".docx":
                    ok = "word/document.xml" in names
                elif suffix == ".pptx":
                    ok = any(n.startswith("ppt/slides/slide") for n in names)
                else:
                    ok = "xl/workbook.xml" in names
                return ok, "OK" if ok else "ZIP 内缺少主文档部件"
        except Exception as error:  # noqa: BLE001
            return False, f"ZIP 打开失败: {error}"
    if suffix == ".xml":
        try:
            ET.fromstring(path.read_bytes())
            return True, "OK"
        except Exception as error:  # noqa: BLE001
            return False, f"XML 解析失败: {error}"
    if suffix == ".json":
        try:
            json.loads(path.read_text(encoding="utf-8"))
            return True, "OK"
        except Exception as error:  # noqa: BLE001
            return False, f"JSON 解析失败: {error}"
    if suffix == ".csv":
        try:
            rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
            return len(rows) > 0, f"{len(rows)} 行"
        except Exception as error:  # noqa: BLE001
            return False, f"CSV 解析失败: {error}"
    if suffix == ".rtf":
        head = path.read_bytes()[:64].lstrip()
        return head.startswith(b"{\\rtf"), "OK" if head.startswith(b"{\\rtf") else "不是 RTF 头"
    if suffix in {".html", ".htm"}:
        content = path.read_text(encoding="utf-8", errors="replace").lower()
        ok = "<html" in content or "<table" in content or "<p" in content
        return ok, "OK" if ok else "缺少 HTML 标签"
    if suffix in {".txt", ".md", ".tex", ".latex"}:
        content = path.read_text(encoding="utf-8", errors="replace").strip()
        return bool(content), f"{len(content)} 字符"
    return True, "未校验格式"


def _image_frames(path: Path) -> int:
    with Image.open(path) as image:
        return int(getattr(image, "n_frames", 1))


def _pdf_pages(path: Path) -> int:
    with pymupdf.open(str(path)) as document:
        return document.page_count


def _structural_error(source: str, target: str, sample: Path, actual: Path) -> str | None:
    """除「文件能打开」外的结构断言：页数/帧数守恒、表格图片→Excel 至少 2×2。"""
    suffix = actual.suffix.lower()
    if source == "pdf" and target in {"png", "jpg", "tiff", "jp2"}:
        expected = _pdf_pages(sample)
        if suffix == ".zip":
            with zipfile.ZipFile(actual) as archive:
                count = len([name for name in archive.namelist() if not name.endswith("/")])
        else:
            count = _image_frames(actual)
        if count != expected:
            return f"输出 {count} 页/帧，与源 PDF {expected} 页不符"
    if source in IMAGE_SOURCES and target == "pdf":
        expected = _image_frames(sample)
        count = _pdf_pages(actual)
        if count != expected:
            return f"输出 PDF {count} 页，与源图片 {expected} 帧不符"
    if source in IMAGE_SOURCES and target in TABLE_SHOT_TARGETS and "表格截图" in sample.name:
        from openpyxl import load_workbook

        workbook = load_workbook(str(actual), read_only=True, data_only=True)
        try:
            sheet = workbook.active
            rows = sum(
                1 for row in sheet.iter_rows(values_only=True) if any(c is not None for c in row)
            )
            columns = max(
                (
                    sum(1 for cell in row if cell is not None)
                    for row in sheet.iter_rows(values_only=True)
                ),
                default=0,
            )
        finally:
            workbook.close()
        if rows < 2 or columns < 2:
            return f"表格识别结果只有 {rows} 行 × {columns} 列"
    return None


def corpus_by_format(directory: Path) -> dict[str, list[Path]]:
    """按源格式归集样本：优先 `格式-` 前缀；PDF 只取中小体积、有文本层的公开样本。"""
    buckets: dict[str, list[Path]] = {}
    for path in sorted(directory.iterdir()):
        if not path.is_file():
            continue
        fmt = path.suffix.lower().lstrip(".")
        if fmt == "pdf":
            if not path.name.startswith("公开-"):
                continue
            if path.stat().st_size > PDF_MAX_BYTES:
                continue
            try:
                with pymupdf.open(str(path)) as document:
                    if document.page_count > PDF_MAX_PAGES:
                        continue
                    text = "".join(page.get_text("text") for page in document)
            except Exception:  # noqa: BLE001
                continue
            if len(text.strip()) < 200:  # 扫描件没有文本层真值，不进矩阵
                continue
        elif not path.name.startswith("格式-"):
            continue
        buckets.setdefault(fmt, []).append(path)
    for fmt, files in buckets.items():
        files.sort(key=lambda item: item.stat().st_size)
        buckets[fmt] = files[:MAX_PER_PAIR]
    return buckets


def _candidates(corpus: dict[str, list[Path]], source: str, target: str, directory: Path):
    """挑样本：图片表格 → Excel 只认带「表格」的截图，其余能力用常规样本。"""
    if source in IMAGE_TARGETS and target == "xlsx":
        table_shots = sorted(
            (
                path
                for path in directory.iterdir()
                if path.is_file()
                and path.suffix.lower().lstrip(".") == source
                and "表格" in path.name
            ),
            key=lambda item: item.stat().st_size,
        )
        return table_shots[:MAX_PER_PAIR]
    return corpus.get(source, [])


def run(directory: Path = SAMPLE_DIR) -> dict:
    registry = build_converter_registry()
    corpus = corpus_by_format(directory)
    rows: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="format_matrix_") as temp:
        workspace = Path(temp)
        for capability in registry.capabilities():
            source = capability.key.source.value
            target = capability.key.target.value
            candidates = _candidates(corpus, source, target, directory)
            if not candidates:
                rows.append({"pair": f"{source}->{target}", "status": "no_sample", "samples": []})
                continue
            pair_samples: list[dict] = []
            for index, sample in enumerate(candidates):
                target_path = workspace / f"{source}_{target}_{index}{_ext(target)}"
                key = ConversionKey(FileFormat(source), FileFormat(target))
                record: dict = {"source": sample.name}
                note = ENVIRONMENT_NOTES.get((source, target, sample.name))
                if note:
                    record["note"] = note
                started = time.perf_counter()
                try:
                    suffix = registry.resolve(key).convert(
                        ConversionContext(key, sample, target_path)
                    )
                    actual = target_path
                    if suffix and suffix != _ext(target):
                        actual = workspace / f"{source}_{target}_{index}{suffix}"
                        target_path.rename(actual)
                    record["seconds"] = round(time.perf_counter() - started, 2)
                    record["suffix"] = actual.suffix
                    record["bytes"] = actual.stat().st_size if actual.exists() else 0
                    valid, detail = validate(actual)
                    record["valid"] = valid
                    record["detail"] = detail
                    record["ok"] = valid
                    if valid and not note:
                        structural = _structural_error(source, target, sample, actual)
                        if structural:
                            record["ok"] = False
                            record["error"] = structural
                            record["detail"] = f"{detail}；{structural}"
                        elif (
                            source in IMAGE_SOURCES
                            and target in TABLE_SHOT_TARGETS
                            and "表格截图" in sample.name
                        ):
                            produced = extract_text(actual)
                            if produced is not None:
                                record["recall"] = round(char_recall(TABLE_SHOT_TEXT, produced), 4)
                        elif source not in NO_TEXT_SOURCE:
                            truth = extract_text(sample)
                            if truth and source == "md":
                                truth = _markdown_text(truth)
                            if truth and source in {"xlsx", "xlsm"} and target == "csv":
                                # CSV 是单表格式，只导活动工作表：真值也只比活动工作表
                                from openpyxl import load_workbook

                                workbook = load_workbook(
                                    str(sample), read_only=True, data_only=True
                                )
                                try:
                                    truth = "\n".join(
                                        str(cell)
                                        for row in workbook.active.iter_rows(values_only=True)
                                        for cell in row
                                        if cell is not None
                                    )
                                finally:
                                    workbook.close()
                            produced = extract_text(actual)
                            if truth and produced is not None and len(truth.strip()) > 10:
                                record["recall"] = round(char_recall(truth, produced), 4)
                    if not valid:
                        record["error"] = detail
                except Exception as error:  # noqa: BLE001 - 单样本失败照实记录
                    record["seconds"] = round(time.perf_counter() - started, 2)
                    record["ok"] = False
                    record["valid"] = False
                    record["error"] = f"{type(error).__name__}: {error}"
                finally:
                    for leftover in workspace.glob(f"{source}_{target}_{index}.*"):
                        leftover.unlink(missing_ok=True)
                pair_samples.append(record)

            status = _pair_status(pair_samples)
            rows.append({"pair": f"{source}->{target}", "status": status, "samples": pair_samples})
            _print_pair(rows[-1])

    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "corpus": {fmt: [p.name for p in files] for fmt, files in sorted(corpus.items())},
        "summary": _summarize(rows),
        "rows": rows,
    }


def _pair_status(samples: list[dict]) -> str:
    if not samples:
        return "no_sample"
    if any(not row.get("ok") for row in samples):
        return "fail"
    recalls = [row["recall"] for row in samples if row.get("recall") is not None]
    if recalls and min(recalls) < 0.9:
        return "fail"
    if recalls and min(recalls) < 0.99:
        return "warn"
    return "pass"


def _print_pair(row: dict) -> None:
    parts = []
    for sample in row["samples"]:
        if sample.get("ok"):
            recall = sample.get("recall")
            text = f"ok {recall:.4f}" if recall is not None else "ok"
            parts.append(f"{text}/{sample.get('seconds')}s")
        else:
            parts.append(f"FAIL {str(sample.get('error'))[:70]}")
    print(f"{row['pair']:<16} {row['status']:<9} " + " | ".join(parts))


def _summarize(rows: list[dict]) -> dict:
    summary = {"pairs": len(rows), "pass": 0, "warn": 0, "fail": 0, "no_sample": 0}
    for row in rows:
        summary[row["status"]] = summary.get(row["status"], 0) + 1
    recalls = [
        sample["recall"]
        for row in rows
        for sample in row["samples"]
        if sample.get("recall") is not None
    ]
    if recalls:
        summary["recall_mean"] = round(sum(recalls) / len(recalls), 4)
        summary["recall_min"] = round(min(recalls), 4)
        summary["recall_count"] = len(recalls)
    return summary


def markdown(payload: dict) -> str:
    summary = payload["summary"]
    lines = [
        "# 全能力格式矩阵评测",
        "",
        f"生成时间：{payload['generated_at']}；语料目录 `tests/测试文件`（不入库）。",
        "",
        "## 汇总",
        "",
        "| 能力数 | pass | warn | fail | 无样本 | 召回样本 | 平均召回 | 最低召回 |",
        "|---|---|---|---|---|---|---|---|",
        f"| {summary['pairs']} | {summary['pass']} | {summary['warn']} | "
        f"{summary['fail']} | {summary['no_sample']} | {summary.get('recall_count', 0)} | "
        f"{summary.get('recall_mean', '-')} | {summary.get('recall_min', '-')} |",
        "",
        "判定：`pass` 输出全部有效且字符召回 ≥ 0.99；`warn` 有效但召回 [0.9, 0.99)；"
        "`fail` 任一失败；`no_sample` 语料里没有该源格式的文件。",
        "",
        "## 逐条能力",
        "",
        "| 能力 | 状态 | 样本数 | 最低召回 | 样例结果 |",
        "|---|---|---|---|---|",
    ]
    for row in payload["rows"]:
        recalls = [s["recall"] for s in row["samples"] if s.get("recall") is not None]
        lowest = min(recalls) if recalls else "-"
        sample_bits = []
        for sample in row["samples"]:
            if sample.get("ok"):
                recall = sample.get("recall")
                metric = f"召回{recall:.4f}" if recall is not None else ""
                if sample.get("note"):
                    metric = (metric + "（环境注）").strip()
                sample_bits.append(f"{sample.get('seconds')}s{metric}".strip())
            else:
                sample_bits.append(f"FAIL:{str(sample.get('error'))[:50]}")
        lines.append(
            f"| {row['pair']} | {row['status']} | {len(row['samples'])} | {lowest} | "
            + "；".join(sample_bits)
            + " |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=SAMPLE_DIR)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--markdown", type=Path, default=None)
    args = parser.parse_args()

    payload = run(args.dir)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(markdown(payload), encoding="utf-8")
    summary = payload["summary"]
    print(
        f"\n{summary['pairs']} 条能力：pass {summary['pass']} / warn {summary['warn']} / "
        f"fail {summary['fail']} / 无样本 {summary['no_sample']}；"
        f"召回均值 {summary.get('recall_mean', '-')}，最低 {summary.get('recall_min', '-')}"
    )
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
