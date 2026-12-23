"""智能分类归档：按领域模板的字段命中数给文件分类，打包为分类目录 ZIP。"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Sequence
from pathlib import Path

from .extraction import TEMPLATES, extract
from .pdf_text import read_pdf_text
from .source_names import source_display_name

UNCLASSIFIED = "未分类"
MANIFEST_NAME = "_分类清单.json"


def classify(path: Path, min_fields: int) -> tuple[str, int, str]:
    """返回 (类别, 命中字段数, 说明)；无法读取或无文本层时类别为"未分类"。"""
    try:
        text = read_pdf_text(path)
    except Exception as error:  # 第三方库对损坏文件抛的异常类型不可枚举
        return UNCLASSIFIED, 0, f"无法读取：{error}"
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
        name = source_display_name(path)
        category, score, reason = classify(path, min_fields)
        groups.setdefault(category, []).append(path)
        entry: dict[str, object] = {
            "file": name,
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
                name = source_display_name(path)
                base = Path(name)
                counter = 1
                # 同类目下重名文件加序号，避免 ZIP 内互相覆盖。
                while f"{category}/{name}" in used:
                    counter += 1
                    name = f"{base.stem}({counter}){base.suffix}"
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
