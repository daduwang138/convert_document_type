"""PDF 批注导出：把批注对象列表写成 JSON 清单，便于审阅、统计与外部处理。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import InvalidOperationInputError

from .params import _parse_page_selection


def export_annotations(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """导出批注清单。params.pages 可选，页码语法 `1-3,5`；默认全部页。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        expression = (params.get("pages") or "").strip()
        indexes = (
            _parse_page_selection(expression, document.page_count)
            if expression
            else list(range(document.page_count))
        )
        entries: list[dict[str, object]] = []
        for index in indexes:
            page = document[index]
            for annot in page.annots() or []:
                info = dict(annot.info or {})
                colors = dict(annot.colors or {})
                entries.append(
                    {
                        "page": index + 1,
                        "xref": int(annot.xref),
                        "type": str(annot.type[1]).lower(),
                        "rect": [round(float(value), 2) for value in annot.rect],
                        "content": str(info.get("content") or ""),
                        "title": str(info.get("title") or ""),
                        "subject": str(info.get("subject") or ""),
                        "opacity": round(float(annot.opacity), 3),
                        "stroke_color": colors.get("stroke"),
                        "fill_color": colors.get("fill"),
                    }
                )
        if not entries:
            raise InvalidOperationInputError("指定页面没有批注可导出")
        payload = {
            "source": sources[0].name,
            "page_count": document.page_count,
            "annotations": entries,
            "total": len(entries),
        }
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    finally:
        document.close()
