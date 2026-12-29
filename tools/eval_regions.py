"""P1-04 几何版面分区与阅读顺序评测工具。

评测对象：
- `GLM_问题梳理_1228.md` 3.2 节的 14 份 3 页切片（页码区间固定取自问题梳理表格，从 `tests/公开样本`
  原文件按页读取，结果与抽取切片等价）；
- `audit_20261228/results.jsonl` 中有审计记录且本地 PDF 存在的样本，按文件名排序后等距抽取
  `AUDIT_SAMPLE_COUNT` 份，每份取前 `AUDIT_PAGES_PER_FILE` 页，覆盖发票、表单、通知、公文与试卷。

用法：
1. 摘要与抽样清单（固定随机种子抽 300 个区域，输出 JSON 供逐区核对）：
   `py -3.12 -m tools.eval_regions --summary --sample-out <sample.json>`
2. 渲染带区域编号叠加框的核对页图（供逐页查看框线与文字核对类型/位置）：
   `py -3.12 -m tools.eval_regions --render-dir <dir> --sample-in <sample.json>`
3. 依据核对标注 JSON 计算类型/位置准确率，并计算阅读顺序 Kendall τ：
   `py -3.12 -m tools.eval_regions --score <labels.json> --sample-in <sample.json> --tau-out <tau.json>`

位置核对口径：叠加框覆盖目标区域主要内容（覆盖率 ≥85%）且未把其他类型大块区域包进来，
或框与核对者认定区域的 IoU ≥0.5 视为位置正确。主指标取最严格的「类型与位置同时正确率」，
同时单列类型准确率与位置准确率。
"""

from __future__ import annotations

import argparse
import io
import json
import random
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from convert_tool.domain.value_objects import CoordinateSpace, OcrGeometry, OcrLine
from convert_tool.infrastructure.converters.fidelity import profiler as page_profiler
from convert_tool.infrastructure.converters.reading_order import order_blocks
from convert_tool.infrastructure.converters.text_layer import is_garbled_text
from convert_tool.infrastructure.document_ir.chars import chars_from_ocr_line, chars_from_rawdict
from convert_tool.infrastructure.document_ir.model import Box, Line, Page, PageKind, RegionType
from convert_tool.infrastructure.document_ir.reading_order import (
    kendall_tau,
    order_boxes,
    visual_line_groups,
)
from convert_tool.infrastructure.document_ir.regions import (
    _repeated_band_map,
    extract_page_layout,
)
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_DIR = ROOT / "tests" / "公开样本"
LOCAL_TEST_DIR = ROOT / "tests" / "测试文件"
AUDIT_JSONL = ROOT / "audit_20261228" / "results.jsonl"

# 14 份切片（文件名, 起始页 1-based, 结束页 1-based），与 GLM_问题梳理_1228.md 3.2 节一致。
SLICES: tuple[tuple[str, int, int], ...] = (
    ("数字中国发展报告2024.pdf", 3, 5),
    ("可信数据空间发展报告.pdf", 10, 12),
    ("云计算白皮书2024.pdf", 7, 9),
    ("可信数据空间发展报告.pdf", 31, 33),
    ("全国数据资源调查报告2024.pdf", 5, 7),
    ("公共云发展模式与路径研究.pdf", 11, 13),
    ("电子病历规范_入院记录_WS_T_500_34.pdf", 6, 8),
    ("电子病历规范_西药处方_WS_T_500_4.pdf", 4, 6),
    ("病历基础模板_黑龙江.pdf", 9, 11),
    ("可信数据空间发展行动计划征求意见稿.pdf", 3, 5),
    ("arxiv_cs_ai_01.pdf", 4, 6),
    ("arxiv_cs_lg_02.pdf", 6, 8),
    ("arxiv_math_ap_01.pdf", 1, 3),
    ("arxiv_econ_em_01.pdf", 5, 7),
)

# 审计样本确定性抽样参数：按文件名排序后等距抽取，覆盖不同文档类型。
AUDIT_SAMPLE_COUNT = 14
AUDIT_PAGES_PER_FILE = 2
DEFAULT_SAMPLE_COUNT = 300
DEFAULT_SEED = 20261228


@dataclass
class EvalPage:
    """一份被评测的页视图（切片内第 offset 页或审计样本的一页）。"""

    key: str
    label: str
    file_path: Path
    page_number: int  # 原 PDF 中的页码（1-based）
    offset: int  # 在所属切片/文件组内的页序（0-based，用于页眉页脚统计）
    page_obj: Any
    group: str
    doc_ref: Any = None


def _extract_lines(page_obj: Any) -> list[Line]:
    raw = page_obj.get_text("rawdict")
    result: list[Line] = []
    for block in raw.get("blocks", ()):
        if block.get("type") != 0:
            continue
        for raw_line in block.get("lines", ()):
            chars = chars_from_rawdict({"blocks": [{"type": 0, "lines": [raw_line]}]})
            if chars and "".join(ch.text for ch in chars).strip():
                result.append(Line(chars=chars))
    return result


def _looks_broken_encoding(raw_text: str) -> bool:
    """字体映射损坏的文本层：除现成 is_garbled_text 外，补检 C1 控制字符多且几乎无汉字的情况。

    WS/T 卫生行业标准部分页缺 ToUnicode 时抽出的码点落在 ASCII 标点 + C1 控制区（U+0080–U+009F）
    与全角数字，私用区字符占比反而不到 2%（is_garbled_text 漏检）。正常中英文文本不会含裸 C1 控制符。
    """
    if is_garbled_text(raw_text):
        return True
    ns = [ch for ch in raw_text if not ch.isspace()]
    if len(ns) < 150:
        return False
    c1 = sum(1 for ch in ns if unicodedata.category(ch) == "Cc")
    cjk = sum(1 for ch in ns if "\u4e00" <= ch <= "\u9fff")
    return c1 >= 5 and (cjk / len(ns)) < 0.05


_RAPID_SINGLETON: Any = None


def _try_ocr_lines(page_obj: Any) -> list[Line]:
    """对文本层极短的扫描页用本机 RapidOCR 产出逐行 Line；引擎不可用时返回空列表。"""
    global _RAPID_SINGLETON
    try:
        if _RAPID_SINGLETON is None:
            from rapidocr_onnxruntime import RapidOCR

            _RAPID_SINGLETON = RapidOCR()
        from PIL import Image

        dpi = 200
        zoom = dpi / 72.0
        pix = page_obj.get_pixmap(dpi=dpi, alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        rgb = img.convert("RGB")
        result, _ = _RAPID_SINGLETON(rgb)
        if not result:
            return []
        geom = OcrGeometry(render_zoom=zoom, space=CoordinateSpace.IMAGE_PIXEL)
        lines: list[Line] = []
        for entry in result:
            pts, text, score = entry[0], str(entry[1]), float(entry[2])
            xs = [float(p[0]) for p in pts]
            ys = [float(p[1]) for p in pts]
            bbox = (min(xs), min(ys), max(xs), max(ys))
            chars = chars_from_ocr_line(OcrLine(text=text, bbox=bbox, confidence=score), geom)
            if chars:
                lines.append(Line(chars=chars))
        return lines
    except Exception as exc:  # noqa: BLE001 - OCR 失败回退文本层，但须在 stderr 留痕不静默吞错
        import sys

        print(f"[eval_regions] OCR 失败 ({type(exc).__name__}: {exc})", file=sys.stderr)
        return []


def _audit_sample_files() -> list[tuple[str, int]]:
    """从审计 results.jsonl 选有 PDF 原件的文件，返回 [(文件名, 源页数)] 确定性子集。"""
    if not AUDIT_JSONL.exists():
        return []
    entries: list[tuple[str, int]] = []
    for line in AUDIT_JSONL.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        name = str(row.get("name", ""))
        pages = int((row.get("source") or {}).get("pages") or 0)
        if name.lower().endswith(".pdf") and pages > 0 and (LOCAL_TEST_DIR / name).exists():
            entries.append((name, pages))
    entries = sorted(set(entries), key=lambda item: item[0])
    if len(entries) <= AUDIT_SAMPLE_COUNT:
        return entries
    step = len(entries) / AUDIT_SAMPLE_COUNT
    picked = [entries[int(i * step)] for i in range(AUDIT_SAMPLE_COUNT)]
    return sorted(set(picked), key=lambda item: item[0])


def collect_pages() -> tuple[list[EvalPage], dict[str, list[Line]], list[Any]]:
    """收集 14 份切片与审计样本页；返回页列表、按页 key 的文本层行列表与保活文档列表。"""
    fitz = load_pymupdf()
    pages: list[EvalPage] = []
    docs: list[Any] = []
    lines_map: dict[str, list[Line]] = {}

    for fname, p0, p1 in SLICES:
        path = PUBLIC_DIR / fname
        doc = fitz.open(str(path))
        docs.append(doc)
        for offset, pno in enumerate(range(p0, p1 + 1)):
            key = f"slice:{fname}#p{pno}"
            page_obj = doc[pno - 1]
            pages.append(
                EvalPage(
                    key, fname, path, pno, offset, page_obj, group=f"slice:{fname}", doc_ref=doc
                )
            )
            lines_map[key] = _extract_lines(page_obj)

    for fname, total_pages in _audit_sample_files():
        path = LOCAL_TEST_DIR / fname
        doc = fitz.open(str(path))
        docs.append(doc)
        count = min(total_pages, AUDIT_PAGES_PER_FILE)
        for offset, pno in enumerate(range(1, count + 1)):
            key = f"audit:{fname}#p{pno}"
            page_obj = doc[pno - 1]
            pages.append(
                EvalPage(
                    key, fname, path, pno, offset, page_obj, group=f"audit:{fname}", doc_ref=doc
                )
            )
            lines_map[key] = _extract_lines(page_obj)

    return pages, lines_map, docs


def _lines_to_json(lines: Sequence[Line]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ln in lines:
        out.append(
            {
                "chars": [
                    {
                        "text": c.text,
                        "box": [c.box.x0, c.box.y0, c.box.x1, c.box.y1],
                        "origin": list(c.origin),
                        "source": c.source.value,
                        "font": c.font,
                        "size": c.size,
                        "color": c.color,
                        "confidence": c.confidence,
                        "size_is_estimated": c.size_is_estimated,
                    }
                    for c in ln.chars
                ]
            }
        )
    return out


def _lines_from_json(payload: Sequence[dict[str, Any]]) -> list[Line]:
    from convert_tool.infrastructure.document_ir.model import Box, CharBox, Source

    lines: list[Line] = []
    for item in payload:
        chars = tuple(
            CharBox(
                text=c["text"],
                box=Box(*c["box"]),
                origin=(float(c["origin"][0]), float(c["origin"][1])),
                source=Source(c["source"]),
                font=c.get("font"),
                size=c.get("size"),
                color=c.get("color"),
                confidence=c.get("confidence"),
                size_is_estimated=bool(c.get("size_is_estimated", False)),
            )
            for c in item["chars"]
        )
        if chars:
            lines.append(Line(chars=chars))
    return lines


def run_layout_on_pages(
    pages: Sequence[EvalPage],
    lines_map: dict[str, list[Line]],
    *,
    ocr_cache: Path | None = None,
) -> tuple[dict[str, Page], dict[str, str]]:
    """逐组计算页眉页脚重复带并分区；文本层极短的扫描页尝试 OCR 行补充（可选磁盘缓存）。"""
    cache_data: dict[str, Any] = {}
    if ocr_cache is not None and ocr_cache.exists():
        cache_data = json.loads(ocr_cache.read_text(encoding="utf-8"))
    groups: dict[str, list[EvalPage]] = defaultdict(list)
    for ep in pages:
        groups[ep.group].append(ep)

    layouts: dict[str, Page] = {}
    source_kind: dict[str, str] = {}
    for group_eps in groups.values():
        group_eps = sorted(group_eps, key=lambda ep: ep.page_number)
        for ep in group_eps:
            ep.offset = group_eps.index(ep)
        prepared: list[list[Line]] = []
        for ep in group_eps:
            ls = lines_map[ep.key]
            total_text = sum(len(ln.text) for ln in ls)
            raw_text = ep.page_obj.get_text("text")
            if total_text < 30 or _looks_broken_encoding(raw_text):
                ck = f"{ep.file_path}#{ep.page_number}"
                if ck in cache_data:
                    ocr_ls = _lines_from_json(cache_data[ck])
                else:
                    ocr_ls = _try_ocr_lines(ep.page_obj)
                    if ocr_ls and ocr_cache is not None:
                        cache_data[ck] = _lines_to_json(ocr_ls)
                if ocr_ls:
                    ls = ocr_ls
                    source_kind[ep.key] = "ocr"
                else:
                    source_kind[ep.key] = (
                        "text_layer_garbled" if _looks_broken_encoding(raw_text) else "text_layer"
                    )
            else:
                source_kind[ep.key] = "text_layer"
            prepared.append(ls)

        if ocr_cache is not None and cache_data:
            ocr_cache.parent.mkdir(parents=True, exist_ok=True)
            ocr_cache.write_text(json.dumps(cache_data, ensure_ascii=False), encoding="utf-8")

        repeated = _repeated_band_map(prepared)
        for offset, (ep, ls) in enumerate(zip(group_eps, prepared, strict=True)):
            prof = page_profiler._profile_page(ep.page_obj, ep.page_number - 1)
            pg = extract_page_layout(
                ep.page_obj,
                offset,
                repeated_bands=repeated,
                page_kind=PageKind(prof.kind.value),
                prepared_lines=ls,
            )
            layouts[ep.key] = pg
    return layouts, source_kind


def sample_regions(
    pages: Sequence[EvalPage],
    layouts: dict[str, Page],
    count: int = DEFAULT_SAMPLE_COUNT,
    seed: int = DEFAULT_SEED,
) -> list[dict[str, Any]]:
    """抽取核对区域：稀有非正文类型每类最多抽 18 个保底覆盖，其余名额从全池均匀随机补齐。

    固定随机种子可复现；抽样后在样本 JSON 中记录每个区域的预测类型、框、理由与文本片段。
    """
    rng = random.Random(seed)
    all_items: list[tuple[str, Any]] = []
    for ep in pages:
        for ri, region in enumerate(layouts[ep.key].regions):
            all_items.append((ep.key, (ri, region)))

    by_type: dict[RegionType, list[int]] = defaultdict(list)
    for idx, (_k, (_ri, region)) in enumerate(all_items):
        by_type[region.type].append(idx)

    chosen: set[int] = set()
    for rtype in sorted(by_type, key=lambda t: t.value):
        if rtype is RegionType.BODY:
            continue
        candidates = list(by_type[rtype])
        rng.shuffle(candidates)
        chosen.update(candidates[:18])

    remaining = [i for i in range(len(all_items)) if i not in chosen]
    rng.shuffle(remaining)
    need = max(0, count - len(chosen))
    chosen.update(remaining[:need])
    final_indices = sorted(chosen, key=lambda _i: rng.random())[:count]

    items: list[dict[str, Any]] = []
    for seq, idx in enumerate(final_indices):
        ep_key, payload = all_items[idx]
        ri, region = payload
        text = "".join(ln.text for ln in region.lines)
        items.append(
            {
                "audit_id": seq,
                "page_key": ep_key,
                "region_index": ri,
                "region_id": f"{ep_key}#r{ri}",
                "predicted_type": region.type.value,
                "box": [
                    round(region.box.x0, 2),
                    round(region.box.y0, 2),
                    round(region.box.x1, 2),
                    round(region.box.y1, 2),
                ],
                "confidence": region.confidence,
                "reasons": list(region.reasons),
                "text": text[:220],
                "page_width": layouts[ep_key].width,
                "page_height": layouts[ep_key].height,
            }
        )
    return items


_TYPE_COLORS: dict[str, tuple[float, float, float]] = {
    "title": (0.85, 0.1, 0.1),
    "body": (0.1, 0.55, 0.15),
    "table": (0.1, 0.35, 0.9),
    "figure": (0.65, 0.2, 0.85),
    "caption": (0.9, 0.5, 0.05),
    "header": (0.4, 0.4, 0.4),
    "footer": (0.45, 0.45, 0.45),
    "formula": (0.05, 0.65, 0.7),
    "list": (0.85, 0.75, 0.05),
    "seal": (0.95, 0.0, 0.0),
    "handwriting": (0.3, 0.2, 0.1),
    "undetermined": (0.95, 0.0, 0.5),
}


def render_overlays(
    sample_items: Sequence[dict[str, Any]],
    pages_by_key: dict[str, EvalPage],
    out_dir: Path,
) -> list[dict[str, Any]]:
    """渲染抽样所在页（只框出被抽中的区域并标 audit_id），返回按图分组的清单索引。"""
    fitz = load_pymupdf()
    out_dir.mkdir(parents=True, exist_ok=True)
    wanted_pages = sorted({str(it["page_key"]) for it in sample_items})
    manifest: list[dict[str, Any]] = []
    for pidx, page_key in enumerate(wanted_pages):
        ep = pages_by_key[page_key]
        tmp = fitz.open()
        tmp.insert_pdf(ep.page_obj.parent, from_page=ep.page_number - 1, to_page=ep.page_number - 1)
        tpage = tmp[0]
        page_items = [it for it in sample_items if it["page_key"] == page_key]
        legend_lines: list[str] = []
        for it in page_items:
            x0, y0, x1, y1 = it["box"]
            rect = fitz.Rect(x0, y0, x1, y1)
            color = _TYPE_COLORS.get(it["predicted_type"], (0, 0, 0))
            tpage.draw_rect(rect, color=color, width=1.8, overlay=True)
            label = f"#{it['audit_id']}"
            ty = max(10.0, y0 - 3.0)
            tpage.insert_text(
                (x0, ty), label, fontsize=8.5, fontname="helv", color=color, overlay=True
            )
            legend_lines.append(
                f"#{it['audit_id']} [{it['predicted_type']}] "
                f"({x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f}) {it['text'][:70]}"
            )
        fname = f"p{pidx:02d}_{_safe_name(ep.label)}_p{ep.page_number}.png"
        out_path = out_dir / fname
        tpage.get_pixmap(dpi=115, alpha=False).save(str(out_path))
        txt_path = out_dir / (out_path.stem + ".txt")
        txt_path.write_text("\n".join(legend_lines), encoding="utf-8")
        tmp.close()
        manifest.append(
            {
                "image": str(out_path),
                "legend": str(txt_path),
                "page_key": page_key,
                "audit_ids": [it["audit_id"] for it in page_items],
            }
        )
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def _safe_name(text: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in text)[:40]


def score_labels(
    sample_items: Sequence[dict[str, Any]], labels: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    """根据核对标注统计准确率。labels 每项含 audit_id / true_type / position_ok。"""
    by_id = {int(item["audit_id"]): item for item in sample_items}
    label_map = {int(row["audit_id"]): row for row in labels}
    missing = [aid for aid in by_id if aid not in label_map]
    if missing:
        raise ValueError(f"缺少 {len(missing)} 个区域的核对标注，如：{missing[:5]}")
    type_ok = 0
    pos_ok = 0
    both_ok = 0
    per_type: dict[str, Counter[str]] = defaultdict(Counter)
    mismatches: list[dict[str, Any]] = []
    for aid, item in by_id.items():
        row = label_map[aid]
        true_type = str(row["true_type"])
        t_ok = true_type == item["predicted_type"]
        p_ok = bool(row["position_ok"])
        type_ok += int(t_ok)
        pos_ok += int(p_ok)
        both_ok += int(t_ok and p_ok)
        stat = per_type[str(item["predicted_type"])]
        stat["total"] += 1
        stat["type_ok"] += int(t_ok)
        stat["pos_ok"] += int(p_ok)
        if not (t_ok and p_ok):
            mismatches.append(
                {
                    "audit_id": aid,
                    "region_id": item["region_id"],
                    "predicted": item["predicted_type"],
                    "true_type": true_type,
                    "position_ok": p_ok,
                    "note": row.get("note", ""),
                    "text": item["text"][:80],
                }
            )
    n = len(by_id)
    return {
        "count": n,
        "type_accuracy": round(type_ok / n, 4) if n else 0.0,
        "position_accuracy": round(pos_ok / n, 4) if n else 0.0,
        "both_accuracy": round(both_ok / n, 4) if n else 0.0,
        "pass_90": (both_ok / n >= 0.90) if n else False,
        "per_type": {k: dict(v) for k, v in sorted(per_type.items())},
        "mismatches": mismatches,
    }


# 人工核对页面渲染图后确定的行级阅读顺序栏带真值配置。
# bands 每项：(起始 y, 结束 y, 类型)；类型为 None（通栏按 (y,x) 排）、元组((栏1 x 范围), ...)（按栏从左到右、栏内按 y 排）
# 或 "skip"（图/表内部元素，两侧同步剔除）。skip_boxes 为按 y 跨栏需额外剔除的框（如右栏内嵌表格单元格）。
_VERIFIED_READING_TRUTH: dict[str, dict[str, Any]] = {
    "slice:arxiv_cs_lg_02.pdf#p6": {
        "bands": [
            (0, 62, None),
            (62, 236, "skip"),
            (236, 290, None),
            (290, 728, ((35, 298), (298, 570))),
            (728, 792, None),
        ],
        "skip_boxes": [(306, 349, 542, 446)],  # Table 3 表体单元格
    },
    "slice:arxiv_cs_lg_02.pdf#p7": {
        "bands": [
            (0, 62, None),
            (62, 282, "skip"),  # Table 4 表题、表体、表注（表内元素）
            (282, 534, "skip"),  # Figure 4 图形与图内标签
            (534, 582, None),  # Figure 4 图注
            (582, 728, ((35, 300), (300, 570))),
            (728, 792, None),
        ],
        "skip_boxes": [],
    },
    "slice:arxiv_cs_lg_02.pdf#p8": {
        "bands": [
            (0, 62, None),
            (62, 348, "skip"),  # Table 5 表题、表体、表注
            (348, 726, ((35, 298), (298, 570))),
            (726, 792, None),
        ],
        "skip_boxes": [],
    },
    "audit:公开-arxiv_cs_lg_01.pdf#p1": {
        "bands": [
            (0, 236, None),  # 通栏标题、作者、单位
            (236, 740, ((40, 305), (305, 565))),  # 左栏摘要正文，右栏图注与正文
            (740, 792, None),  # 页脚页码
        ],
        "skip_boxes": [(306, 238, 556, 460)],  # 右栏顶部 Figure 1 图形区（图注 y>=463 保留在右栏）
    },
    "audit:利用正射影像立体像对的无人机测图系统.pdf#p1": {
        "bands": [
            (0, 460, None),  # 刊眉、中英文标题摘要关键词
            (460, 738, ((30, 300), (300, 575))),  # 中文正文左右双栏
            (738, 859, None),  # 底部脚注（收稿日期/基金项目/作者简介）
        ],
        "skip_boxes": [],
    },
    "slice:arxiv_math_ap_01.pdf#p1": {
        "bands": [(0, 842, None)],
        "skip_boxes": [],
    },
    "slice:arxiv_econ_em_01.pdf#p5": {
        "bands": [(0, 842, None)],
        "skip_boxes": [],
    },
}


def evaluate_reading_order(
    pages: Sequence[EvalPage], lines_map: dict[str, list[Line]]
) -> dict[str, Any]:
    """阅读顺序 Kendall τ：合成任意栏数已知真值 + 人工核对栏带的真实页面。

    口径：行级文字元素（合成用例为块级元素）相对参考顺序的 Kendall τ（无并列名次）。
    被测顺序与对照顺序均只在同一个参与评测的元素子集上计算，`order_blocks` 为现有生产对照组。
    """
    synthetic = _synthetic_reading_order_cases()
    real: list[dict[str, Any]] = []
    page_map = {ep.key: ep for ep in pages}

    for key, spec in _VERIFIED_READING_TRUTH.items():
        ep = page_map.get(key)
        if ep is None:
            continue
        page_w, page_h = float(ep.page_obj.rect.width), float(ep.page_obj.rect.height)
        skip_boxes = [
            Box(float(v[0]), float(v[1]), float(v[2]), float(v[3])) for v in spec["skip_boxes"]
        ]
        raw_lines = lines_map.get(key) or _extract_lines(ep.page_obj)
        candidates: list[Box] = []
        for ln in raw_lines:
            b = ln.box
            if b is None or b.width <= 1 or b.height <= 1:
                continue
            # 排除页边竖排文字（如 arXiv 左侧 arXiv:xxxx 竖排水印）。
            if b.width < 32 and b.height > b.width * 2.2:
                continue
            cx, cy = (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2
            if any(sb.x0 <= cx <= sb.x1 and sb.y0 <= cy <= sb.y1 for sb in skip_boxes):
                continue
            candidates.append(b)

        truth: list[int] = []
        used: set[int] = set()
        for by0, by1, cols in spec["bands"]:
            in_band = [
                i
                for i, b in enumerate(candidates)
                if i not in used and by0 <= (b.y0 + b.y1) / 2 < by1
            ]
            if cols == "skip":
                used.update(in_band)
                continue
            ordered_band: list[int] = []

            if cols is None:
                for local_group in visual_line_groups([candidates[i] for i in in_band]):
                    ordered_band.extend(in_band[j] for j in local_group)
            else:
                col_ranges = list(cols)
                dividers = [
                    (col_ranges[k][1] + col_ranges[k + 1][0]) / 2
                    for k in range(len(col_ranges) - 1)
                ]
                for ci in range(len(col_ranges)):
                    lo = dividers[ci - 1] if ci > 0 else float("-inf")
                    hi = dividers[ci] if ci < len(dividers) else float("inf")
                    members = [
                        i for i in in_band if lo <= (candidates[i].x0 + candidates[i].x1) / 2 < hi
                    ]
                    for local_group in visual_line_groups([candidates[i] for i in members]):
                        ordered_band.extend(members[j] for j in local_group)
            truth.extend(ordered_band)
            used.update(ordered_band)
        leftover = [i for i in range(len(candidates)) if i not in used]
        for local_group in visual_line_groups([candidates[i] for i in leftover]):
            truth.extend(leftover[j] for j in local_group)

        boxes_in = [candidates[i] for i in truth]
        truth_order = list(range(len(boxes_in)))
        got = list(order_boxes(boxes_in, page_w, page_h))
        old_blocks = [{"bbox": (b.x0, b.y0, b.x1, b.y1), "_idx": i} for i, b in enumerate(boxes_in)]
        old_items = order_blocks(old_blocks)
        old_order = [int(item["_idx"]) for item in old_items]
        real.append(
            {
                "name": f"real:{key}",
                "lines": len(boxes_in),
                "tau_ours": round(kendall_tau(truth_order, got), 4),
                "tau_old": round(kendall_tau(truth_order, old_order), 4),
            }
        )

    cases = [*synthetic, *real]
    ours_scores = [case["tau_ours"] for case in cases]
    base_scores = [case["tau_old"] for case in cases]
    return {
        "metric_definition": (
            "行级（合成用例为块级）阅读顺序相对参考真值顺序的 Kendall τ（无并列名次）。"
            "合成 4 例为 2/3/4/5 栏带跨栏标题与页脚的已知真值；真实 7 例由核对渲染图后设定的栏带与剔除框给出参考顺序"
            "（通栏标题/图注/脚注按 y 排，双栏正文先左栏后右栏栏内按 y 排，图/表内部元素剔除）。"
            "对照组为现有 converters.reading_order.order_blocks，在完全相同的元素子集上评测。"
        ),
        "case_count": len(cases),
        "mean_tau_ours": round(sum(ours_scores) / len(ours_scores), 4) if ours_scores else 0.0,
        "min_tau_ours": round(min(ours_scores), 4) if ours_scores else 0.0,
        "mean_tau_old": round(sum(base_scores) / len(base_scores), 4) if base_scores else 0.0,
        "min_tau_old": round(min(base_scores), 4) if base_scores else 0.0,
        "pass_0985": (sum(ours_scores) / len(ours_scores) >= 0.985) if ours_scores else False,
        "cases": cases,
    }


def _synthetic_reading_order_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for cols in (2, 3, 4, 5):
        boxes: list[Box] = [Box(40, 30, 555, 55), Box(40, 750, 555, 768)]
        truth_indices: list[int] = [0]
        for c in range(cols):
            cw = 515 / cols - 14
            x0 = 40 + c * (cw + 14)
            for r in range(12):
                boxes.append(Box(x0, 75 + r * 52, x0 + cw, 90 + r * 52))
                truth_indices.append(2 + c * 12 + r)
        truth_indices.append(1)
        rng = random.Random(100 + cols)
        perm = list(range(len(boxes)))
        rng.shuffle(perm)
        shuffled_boxes = [boxes[i] for i in perm]
        pos = {orig: new for new, orig in enumerate(perm)}
        expected_in_shuffled = [pos[t] for t in truth_indices]
        got = list(order_boxes(shuffled_boxes, 595, 842))
        old_items = [
            {"bbox": (b.x0, b.y0, b.x1, b.y1), "_orig": orig}
            for orig, b in zip(perm, shuffled_boxes, strict=True)
        ]
        old_ordered = order_blocks(old_items)
        old_pos = [pos[int(o["_orig"])] for o in old_ordered]
        cases.append(
            {
                "name": f"synthetic_{cols}col_with_spanning",
                "tau_ours": round(kendall_tau(expected_in_shuffled, got), 4),
                "tau_old": round(kendall_tau(expected_in_shuffled, old_pos), 4),
            }
        )
    return cases


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P1-04 几何区域划分与阅读顺序评测")
    parser.add_argument("--summary", action="store_true", help="打印类型分布摘要并写出样本 JSON")
    parser.add_argument("--sample-out", type=Path)
    parser.add_argument("--sample-in", type=Path)
    parser.add_argument("--render-dir", type=Path, help="渲染抽样核对区域叠加图到目录")
    parser.add_argument("--score", type=Path, help="核对标注 JSON（数组或含 labels 键的对象）")
    parser.add_argument("--tau-out", type=Path, help="Kendall τ 结果输出 JSON")
    parser.add_argument("--count", type=int, default=DEFAULT_SAMPLE_COUNT)
    parser.add_argument("--ocr-cache", type=Path, help="RapidOCR 行结果磁盘缓存 JSON 路径（可选）")
    args = parser.parse_args(argv)

    need_layouts = args.summary or (
        args.sample_out and not (args.sample_in and args.sample_in.exists())
    )
    need_pages = need_layouts or args.render_dir or args.tau_out or (args.sample_in and args.score)
    pages: list[EvalPage] = []
    lines_map: dict[str, list[Line]] = {}
    _docs: list[Any] = []
    layouts: dict[str, Page] = {}
    source_kind: dict[str, str] = {}
    if need_pages:
        pages, lines_map, _docs = collect_pages()
    if need_layouts:
        layouts, source_kind = run_layout_on_pages(pages, lines_map, ocr_cache=args.ocr_cache)
    pages_by_key = {ep.key: ep for ep in pages}

    sample_items: list[dict[str, Any]] = []
    if args.sample_in and args.sample_in.exists():
        sample_items = json.loads(args.sample_in.read_text(encoding="utf-8"))
    elif args.summary or args.sample_out or args.render_dir:
        sample_items = sample_regions(pages, layouts, count=args.count)

    if args.sample_out and not (args.sample_in and args.sample_in.exists()):
        args.sample_out.parent.mkdir(parents=True, exist_ok=True)
        args.sample_out.write_text(
            json.dumps(sample_items, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    if args.summary:
        counter: Counter[str] = Counter(r.type.value for pg in layouts.values() for r in pg.regions)
        print(
            f"评测页数：{len(pages)}（文本层 {sum(1 for v in source_kind.values() if v == 'text_layer')}，"
            f"OCR {sum(1 for v in source_kind.values() if v == 'ocr')}）"
        )
        print(f"区域总数：{sum(counter.values())}，分布：{dict(sorted(counter.items()))}")
        print(
            f"抽样区域数：{len(sample_items)}，类型分布："
            f"{dict(sorted(Counter(it['predicted_type'] for it in sample_items).items()))}"
        )
        per_page_cols = Counter(pg.columns for pg in layouts.values())
        print(f"页面最大栏数分布：{dict(sorted(per_page_cols.items()))}")

    if args.render_dir and sample_items:
        manifest = render_overlays(sample_items, pages_by_key, args.render_dir)
        print(f"已渲染 {len(manifest)} 张核对页图到 {args.render_dir}")

    if args.tau_out:
        tau_result = evaluate_reading_order(pages, lines_map)
        args.tau_out.parent.mkdir(parents=True, exist_ok=True)
        args.tau_out.write_text(
            json.dumps(tau_result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            f"阅读顺序 Kendall τ：case={tau_result['case_count']}，"
            f"新算法均值={tau_result['mean_tau_ours']} / 最低={tau_result['min_tau_ours']}，"
            f"现有 order_blocks 均值={tau_result['mean_tau_old']} / 最低={tau_result['min_tau_old']}"
        )
        for case in tau_result["cases"]:
            print(f"  τ case {case['name']}: ours={case['tau_ours']} old={case['tau_old']}")

    if args.score:
        raw = json.loads(args.score.read_text(encoding="utf-8"))
        labels = raw["labels"] if isinstance(raw, dict) and "labels" in raw else raw
        result = score_labels(sample_items, labels)
        print(
            json.dumps(
                {k: v for k, v in result.items() if k != "mismatches"}, ensure_ascii=False, indent=2
            )
        )
        print(f"不一致条数：{len(result['mismatches'])}")
        for m in result["mismatches"][:40]:
            print(" ", m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
