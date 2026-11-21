"""智能分类归档：按领域模板的字段命中数给文件分类，打包为分类目录 ZIP。"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Sequence
from pathlib import Path

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .extraction import TEMPLATES, extract

_pymupdf = load_pymupdf

UNCLASSIFIED = "未分类"
MANIFEST_NAME = "_分类清单.json"


def _read_text(path: Path) -> str:
    pymupdf = _pymupdf()
    document = pymupdf.open(str(path))
    try:
        return "\n".join(page.get_text("text") for page in document)
    finally:
        document.close()


def classify(path: Path, min_fields: int) -> tuple[str, int, str]:
    """返回 (类别, 命中字段数, 说明)；无法读取或无文本层时类别为"未分类"。"""
    try:
        text = _read_text(path)
    except Exception as error:  # 第三方库对损坏文件抛的异常类型不可枚举
        return UNCLASSIFIED, 0, f"无法读取：{type(error).__name__}"
    if not text.strip():
        return UNCLASSIFIED, 0, "无文本层（扫描件请先 OCR）"

    scores = {template.key: len(extract(text, template)) for template in TEMPLATES.values()}
    best_key = max(scores, key=lambda key: scores[key])
    best_score = scores[best_key]
    if best_score < min_fields:
        return UNCLASSIFIED, best_score, f"最高命中 {best_score} 个字段，低于阈值 {min_fields}"
    return TEMPLATES[best_key].label, best_score, ""


def build_archive(sources: Sequence[Path], target: Path, min_fields: int) -> None:
    groups: dict[str, list[Path]] = {}
    manifest: list[dict[str, object]] = []
    for path in sources:
        category, score, reason = classify(path, min_fields)
        groups.setdefault(category, []).append(path)
        entry: dict[str, object] = {
            "file": path.name,
            "category": category,
            "matched_fields": score,
        }
        if reason:
            entry["reason"] = reason
        manifest.append(entry)

    used: set[str] = set()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for category, paths in groups.items():
            for path in paths:
                name = path.name
                counter = 1
                # 同类目下重名文件加序号，避免 ZIP 内互相覆盖。
                while f"{category}/{name}" in used:
                    counter += 1
                    name = f"{path.stem}({counter}){path.suffix}"
                used.add(f"{category}/{name}")
                archive.write(path, f"{category}/{name}")
        archive.writestr(
            MANIFEST_NAME,
            json.dumps(
                {
                    "total": len(sources),
                    "min_fields": min_fields,
                    "summary": {name: len(items) for name, items in groups.items()},
                    "files": manifest,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
