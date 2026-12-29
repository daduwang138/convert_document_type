"""P1-06 标题层级与列表评测：分层抽样、叠加核对图渲染与指标计算。

流程（确定性可复现）：
1. ``--discover``：在固定规则选取的发现页池（14 份切片 + 多类型补充 PDF 页）上运行 P1-04 版面分区，
   缓存到本地目录，并读取各 PDF 自带大纲（PyMuPDF ``get_toc(simple=False)``）。
2. ``--select-audit --audit-out <json>``：按来源组与预测候选数量分层，固定种子抽 ``--page-count`` 页，
   对每页构建非重叠候选全集 ``U_page``（全部预测标题/列表项 + 正文区域内可疑标题/列表行拆分出的独立候选
   + 本页未命中现有候选的大纲项所在行），输出 ``audit.json`` 与可核对标注模板。
3. ``--render-dir <dir>``：按 ``audit.json`` 渲染叠加核对图（蓝框=预测标题及级别，绿框=预测列表项，
   橙框=预测为正文的可疑候选），候选编号直接画在图上。
4. ``--score --labels-in <labels.json> --out <metrics.json>``：依据核对后的 ``labels.json`` 计算指标。
   防自评护栏：模板默认每页 ``verified=false``，评分要求 ``verified=true`` 且每个候选均有合法 ``gt_kind``
   与对应 ``gt_level``/``gt_list_level``，拒绝把未核对预测当真值直接计分。

核对口径（写入核对指南）：
- ``gt_kind`` ∈ ``heading`` / ``list_item`` / ``body`` / ``caption`` / ``other``；
- 标题 ``gt_level`` 取文档实际大纲层级（1 起，章/一级数字/一、通常 1；节/1.1/（一）通常 2，依文档体系判定）；
- 列表项 ``gt_list_level`` 按同级列表缩进档位（0 起，子级缩进递增为 1、2...）；
- 参考文献 ``[n]`` 与专利段号 ``[00xx]`` 不计入列表项（标 ``body``）；图表题注标 ``caption``；
  目录页点线条目与页眉页脚标 ``body`` 或 ``other``；粗体行内引导短语后接正文的整段标 ``body``；
- 若页面上存在未被任何候选框覆盖的真实标题或列表项，核对者在页面 ``extra_gt`` 中补记
  ``{"kind": "heading"|"list_item", "level": 标题级别, "text": "原文片段"}``，指标按漏检 FN 计入。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import random
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from convert_tool.infrastructure.converters.fidelity import profiler as page_profiler
from convert_tool.infrastructure.document_ir.headings_lists import (
    OutlineItem,
    StructureContext,
    _norm_key,
    _parse_marker,
    build_structure_context,
    classify_page_headings_lists,
)
from convert_tool.infrastructure.document_ir.model import (
    Line,
    Page,
    PageKind,
    Paragraph,
    ParagraphRole,
    RegionType,
)
from convert_tool.infrastructure.document_ir.paragraphs import lines_to_paragraph
from convert_tool.infrastructure.document_ir.regions import (
    _BOLD_FONT_RE,
    _repeated_band_map,
    extract_page_layout,
)
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf
from tools.eval_regions import LOCAL_TEST_DIR, PUBLIC_DIR, SLICES, _extract_lines

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = Path(r"E:\Temp\p106_cache")

# 额外覆盖的发现 PDF 与页码（1-based，固定列表，不看模型预测结果挑选）：
# 覆盖无大纲 arXiv、有大纲 arXiv、带目录页中文白皮书、无大纲中文报告、专利、幻灯片、时政列表与规程公文。
_EXTRA_SPECS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("公开-arxiv_cs_ai_01.pdf", (2, 5, 12, 20)),
    ("公开-arxiv_cs_cl_02.pdf", (2, 4, 6)),
    ("公开-arxiv_cs_lg_02.pdf", (2, 6, 11)),
    ("公开-arxiv_math_pr_01.pdf", (3, 7, 10)),
    ("公开-arxiv_mistral7b_01.pdf", (2, 3, 5)),
    ("公开-云计算白皮书2024.pdf", (2, 3, 8, 15)),
    ("公开-可信数据空间发展行动计划征求意见稿.pdf", (2, 4, 5, 8)),
    ("公开-公共云发展模式与路径研究.pdf", (4, 9, 18)),
    ("公开-可信数据空间发展报告.pdf", (4, 20, 40)),
    ("公开-电子病历规范_入院记录_WS_T_500_34.pdf", (5, 10, 20)),
    ("全国大学生英语四级考试监考操作规程(1).pdf", (1,)),
    ("计算机学科讲师西安信息职业大学小老鼠奖项专利.pdf", (2, 3, 6)),
    ("西安信息职业大学2026年12月英语四六级考试培训.pdf", (2, 5, 12)),
    ("每周时政演练11.30-12.06.pdf", (1, 3, 5)),
    ("每日时政-12.7.pdf", (1, 3)),
)

PRED_HEADING = "heading"
PRED_LIST = "list_item"
PRED_BODY = "body"
VALID_GT_KINDS = frozenset({"heading", "list_item", "body", "caption", "other"})


@dataclass
class DiscoveredPage:
    key: str
    file_path: Path
    page_number: int  # 1-based PDF 页码
    group: str
    source_group: str  # slice / arxiv_outline / arxiv_plain / cn_report / form_spec / patent_slide


def _source_group_of(name: str) -> str:
    if name.startswith("公开-arxiv_"):
        return "arxiv"
    if "专利" in name or "培训" in name:
        return "patent_slide"
    if "规程" in name or "监考" in name:
        return "form_spec"
    return "cn_report"


def _open_pdf(path: Path) -> Any:
    fitz = load_pymupdf()
    doc = fitz.open(str(path))
    if doc.needs_pass and not doc.authenticate(""):
        doc.close()
        raise ValueError(f"PDF 需要密码，跳过: {path}")
    return doc


def _build_discovery_specs() -> list[tuple[Path, int, str]]:
    specs: list[tuple[Path, int, str]] = []
    seen: set[tuple[str, int]] = set()

    def add(path: Path, pno: int, group: str) -> None:
        key = (str(path.resolve()).lower(), pno)
        if path.exists() and key not in seen:
            seen.add(key)
            specs.append((path, pno, group))

    for fname, p0, p1 in SLICES:
        path = PUBLIC_DIR / fname
        for pno in range(p0, p1 + 1):
            add(path, pno, _source_group_of(fname) if "arxiv" in fname else "slice")

    for fname, pages in _EXTRA_SPECS:
        path = LOCAL_TEST_DIR / fname
        for pno in pages:
            add(path, pno, _source_group_of(fname))
    return specs


def _layout_cache_path(cache_dir: Path, path: Path, pno: int) -> Path:
    st = path.stat()
    h = hashlib.sha1(
        f"{path.resolve()}|{st.st_mtime_ns}|{st.st_size}|{pno}|p104_v1".encode()
    ).hexdigest()[:16]
    return cache_dir / f"{h}.pkl"


def layout_for_specs(
    specs: Sequence[tuple[Path, int, str]], cache_dir: Path
) -> tuple[list[DiscoveredPage], dict[str, Page], dict[str, tuple[OutlineItem, ...]]]:
    """按给定 (PDF路径, 1-based页码, 来源标签) 列表抽取版面（带 pickle 磁盘缓存）与各文件 PDF 大纲。"""

    by_file: dict[Path, list[int]] = defaultdict(list)
    for path, pno, _g in specs:
        by_file[path].append(pno)

    pages: list[DiscoveredPage] = []
    layouts: dict[str, Page] = {}
    outlines: dict[str, tuple[OutlineItem, ...]] = {}

    cache_dir.mkdir(parents=True, exist_ok=True)
    for path, pnos in sorted(by_file.items(), key=lambda kv: str(kv[0]).lower()):
        doc = _open_pdf(path)
        try:
            outline_raw = doc.get_toc(simple=False)
        except Exception:
            outline_raw = []
        from convert_tool.infrastructure.document_ir.headings_lists import outline_items_from_toc

        ol_items = tuple(outline_items_from_toc(outline_raw))

        # 先提取页文本行（用于跨页重复页眉页脚带检测）
        prep: dict[int, list[Line]] = {}
        missing_pnos: list[int] = []
        cached_pg: dict[int, Page] = {}
        for pno in sorted(set(pnos)):
            if pno < 1 or pno > len(doc):
                continue
            ck = _layout_cache_path(cache_dir, path, pno)
            if ck.exists():
                with ck.open("rb") as fin:
                    cached_pg[pno] = pickle.load(fin)
                prep[pno] = [ln for reg in cached_pg[pno].regions for ln in reg.lines]
            else:
                pobj = doc[pno - 1]
                prep[pno] = _extract_lines(pobj)
                missing_pnos.append(pno)

        repeated = _repeated_band_map(list(prep.values()))
        for pno in sorted(prep):
            ck = _layout_cache_path(cache_dir, path, pno)
            if pno in cached_pg:
                pg = cached_pg[pno]
            else:
                pobj = doc[pno - 1]
                prof = page_profiler._profile_page(pobj, pno - 1)
                pg = extract_page_layout(
                    pobj,
                    pno - 1,  # Page.index 使用 PDF 0-based 真实页索引，与大纲 page_index 对齐
                    repeated_bands=repeated,
                    page_kind=PageKind(prof.kind.value),
                    prepared_lines=prep[pno],
                )
                with ck.open("wb") as fout:
                    pickle.dump(pg, fout)
            key = f"{path.parent.name}/{path.name}#p{pno}"
            layouts[key] = pg
            src_label = next((g for pth, pn, g in specs if pth == path and pn == pno), "other")
            pages.append(
                DiscoveredPage(
                    key=key,
                    file_path=path,
                    page_number=pno,
                    group=f"file:{path}",
                    source_group=src_label,
                )
            )
            outlines[key] = ol_items
        doc.close()
    return pages, layouts, outlines


def run_discovery(
    cache_dir: Path = DEFAULT_CACHE_DIR,
) -> tuple[list[DiscoveredPage], dict[str, Page], dict[str, tuple[OutlineItem, ...]]]:
    """抽取发现池全部页版面（带 pickle 磁盘缓存）与各文件 PDF 大纲。"""

    return layout_for_specs(_build_discovery_specs(), cache_dir)


def _classify_file_pages(
    pages_in_file: Sequence[DiscoveredPage],
    layouts: dict[str, Page],
    outlines: dict[str, tuple[OutlineItem, ...]],
) -> dict[str, Page]:
    """对同一文件被选中的页建立上下文并分类（同文件上下文可跨所选页共享字号阶梯）。"""

    ordered = sorted(pages_in_file, key=lambda ep: ep.page_number)
    p_objs = [layouts[ep.key] for ep in ordered]
    ol = outlines[ordered[0].key] if ordered else ()
    ctx = build_structure_context(p_objs, outline=ol)
    out: dict[str, Page] = {}
    for ep, pg in zip(ordered, p_objs, strict=True):
        out[ep.key] = classify_page_headings_lists(pg, context=ctx)
    return out


def _line_is_plausible_structure(ln: Line, body_size: float, in_title_region: bool) -> bool:
    """正文段落中哪些行值得单独进入候选全集 U_page（防漏网真标题/真列表未进核对池）。"""

    if ln.box is None or not ln.text or not ln.text.strip():
        return False
    t = ln.text.strip()
    mk = _parse_marker(t)
    if mk.kind in (
        "bullet",
        "circled",
        "zh_part",
        "zh_chapter",
        "zh_section",
        "cn_dunhao",
        "cn_paren",
    ):
        return True
    if mk.kind in (
        "arabic_dotted",
        "arabic_space",
        "arabic_dunhao",
        "arabic_paren",
        "alpha_num",
        "alpha_dotted",
        "roman_num",
    ):
        # 排除纯小数句首（1.5 个百分点）外的数字起行
        if re.match(r"^\d{1,2}\.\d+(?=\s)", t) and "个百分点" in t[:14]:
            return False
        return True
    vis = [ch for ch in ln.chars if not ch.text.isspace()]
    fonts = [str(ch.font) for ch in vis if ch.font]
    sizes = [float(ch.size) for ch in vis if ch.size and ch.size > 0]
    sz = float(sorted(sizes)[len(sizes) // 2]) if sizes else 10.0
    bchars = sum(1 for f in fonts if _BOLD_FONT_RE.search(f))
    bold_ratio = bchars / len(fonts) if fonts else 0.0
    nchar = len(re.sub(r"\s+", "", t))
    if nchar <= 65 and (in_title_region or bold_ratio >= 0.45 or sz >= body_size * 1.08):
        return True
    if in_title_region and nchar <= 85:
        return True
    return False


def _plausible_run_groups(
    body_reg_lines: Sequence[Line], body_size: float, in_title_region: bool
) -> list[tuple[Line, ...]]:
    """从一段 P1-06 判为正文的区域行中，切出连续的可疑行小组作为独立核对候选。"""

    plausible = [
        _line_is_plausible_structure(ln, body_size, in_title_region) for ln in body_reg_lines
    ]
    runs: list[tuple[Line, ...]] = []
    i, n = 0, len(body_reg_lines)
    while i < n:
        if not plausible[i]:
            i += 1
            continue
        j = i + 1
        while j < n and plausible[j]:
            a, b = body_reg_lines[j - 1], body_reg_lines[j]
            if a.box is None or b.box is None:
                break
            gap = b.box.y0 - a.box.y1
            if gap > body_size * 1.2:
                break
            # 连续可疑行最多 3 行成组，防止超大候选框掩盖内部细分
            if j - i >= 3:
                break
            j += 1
        runs.append(tuple(body_reg_lines[i:j]))
        i = j
    return runs


def build_page_candidates(
    ep: DiscoveredPage,
    raw_pg: Page,
    classified_pg: Page,
    context: StructureContext,
    page_number_offset_in_doc: int,
) -> list[dict[str, Any]]:
    """构造单页非重叠候选全集 U_page。

    实现方法：把每页视为“预测块 + 从预测正文块中拆出的可疑行小组”，再按原始区域边界切分以保证框互不重叠：
    具体按输出区域顺序收集其 lines 集合；由于 `classify_page_headings_lists` 输出的所有区域 lines
    加起来是原区域 lines 的划分（不重叠），对 `p106_body` 区域进一步按 `_plausible_run_groups` 拆出子集时，
    其余正文行不属于候选（渲染为背景，不算任何预测输出）。
    """

    del page_number_offset_in_doc
    cands: list[dict[str, Any]] = []
    seq = 0
    body_size_fallback = 10.5
    # 估计本页正文字号（用非标题非列表块的行字号中位数）
    b_sizes: list[float] = []
    for reg in classified_pg.regions:
        if (
            reg.type is RegionType.BODY
            and reg.block
            and hasattr(reg.block, "role")
            and reg.block.role is ParagraphRole.BODY
        ):
            for ln in reg.lines:
                for ch in ln.chars:
                    if not ch.text.isspace() and ch.size and ch.size > 0:
                        b_sizes.append(float(ch.size))
    if b_sizes:
        b_sizes.sort()
        body_size_fallback = b_sizes[len(b_sizes) // 2]

    # 原区域类型提示：通过 classified reasons 中保留的原始 reason 粗判是否含 title，非必需
    used_line_ids: set[int] = set()

    def add_cand(
        lines: Sequence[Line],
        pred_kind: str,
        pred_level: int,
        pred_list_level: int,
        conf: float,
        reasons: Sequence[str],
    ) -> None:
        nonlocal seq
        clean = tuple(ln for ln in lines if ln.box is not None and id(ln) not in used_line_ids)
        if not clean:
            return
        for ln in clean:
            used_line_ids.add(id(ln))
        box = clean[0].box
        assert box is not None
        for ln in clean[1:]:
            assert ln.box is not None
            box = box.union(ln.box)
        text = lines_to_paragraph(clean, page=ep.page_number - 1).text
        cid = f"{ep.key}#c{seq:02d}"
        cands.append(
            {
                "cid": cid,
                "local_id": seq,
                "page_key": ep.key,
                "pred_kind": pred_kind,
                "pred_level": pred_level if pred_kind == PRED_HEADING else 0,
                "pred_list_level": pred_list_level if pred_kind == PRED_LIST else 0,
                "confidence": round(conf, 3),
                "box": [round(box.x0, 2), round(box.y0, 2), round(box.x1, 2), round(box.y1, 2)],
                "y0": round(box.y0, 2),
                "x0": round(box.x0, 2),
                "text": text,
                "line_texts": [ln.text.strip() for ln in clean],
                "reasons": list(reasons[:4]),
            }
        )
        seq += 1

    for reg in classified_pg.regions:
        reasons = reg.reasons
        is_p106_h = "p106_heading" in reasons
        is_p106_l = "p106_list_item" in reasons
        if is_p106_h:
            lvl = reg.block.level if isinstance(reg.block, Paragraph) else 1
            add_cand(reg.lines, PRED_HEADING, lvl, 0, reg.confidence, reasons)
        elif is_p106_l:
            ll = reg.block.list_level if isinstance(reg.block, Paragraph) else 0
            add_cand(reg.lines, PRED_LIST, 0, ll, reg.confidence, reasons)
        else:
            # 预测为普通正文的块：拆出可疑行小组作为潜在 FN 候选
            runs = _plausible_run_groups(reg.lines, body_size_fallback, in_title_region=False)
            for run in runs:
                add_cand(run, PRED_BODY, 0, 0, 0.5, ("body_split_candidate",))

    # 追加本页大纲命中但当前未被候选覆盖的行（直接搜原页文字行）
    page_all_lines = [ln for r in raw_pg.regions for ln in r.lines if ln.box is not None]
    for ol in context.outline:
        if ol.page_index != ep.page_number - 1:
            continue
        ikey = _norm_key(ol.title)
        if len(ikey) < 3:
            continue
        for ln in page_all_lines:
            lkey = _norm_key(ln.text)
            if not lkey or len(lkey) > 80:
                continue
            if lkey == ikey or (len(ikey) >= 4 and ikey in lkey and len(lkey) <= len(ikey) + 8):
                # 检查是否已被现有候选完整覆盖（中心点在现有候选框内）
                assert ln.box is not None
                cy = (ln.box.y0 + ln.box.y1) / 2.0
                cx = (ln.box.x0 + ln.box.x1) / 2.0
                covered = False
                for c in cands:
                    x0, y0, x1, y1 = c["box"]
                    if x0 - 2 <= cx <= x1 + 2 and y0 - 2 <= cy <= y1 + 2:
                        covered = True
                        break
                if not covered:
                    add_cand([ln], PRED_BODY, 0, 0, 0.5, (f"unmatched_outline_L{ol.level}",))
                break

    cands.sort(key=lambda c: (c["y0"], c["x0"]))
    for i, c in enumerate(cands):
        c["local_id"] = i
    return cands


def select_audit_sample(
    disc_pages: Sequence[DiscoveredPage],
    layouts: dict[str, Page],
    outlines: dict[str, tuple[OutlineItem, ...]],
    *,
    page_count: int = 52,
    seed: int = 20261230,
) -> dict[str, Any]:
    """固定种子分层抽样核对页，生成候选清单（不依据任何真值标签筛选页面）。"""

    rng = random.Random(seed)
    by_file: dict[str, list[DiscoveredPage]] = defaultdict(list)
    for ep in disc_pages:
        by_file[ep.group].append(ep)

    classified_all: dict[str, Page] = {}
    raw_by_key: dict[str, Page] = {}
    ctx_by_key: dict[str, StructureContext] = {}
    for _fkey, eps in sorted(by_file.items()):
        ordered = sorted(eps, key=lambda e: e.page_number)
        ctx = build_structure_context(
            [layouts[e.key] for e in ordered], outline=outlines[ordered[0].key]
        )
        cls = _classify_file_pages(eps, layouts, outlines)
        for ep in ordered:
            classified_all[ep.key] = cls[ep.key]
            raw_by_key[ep.key] = layouts[ep.key]
            ctx_by_key[ep.key] = ctx

    # 按来源组分层，再按该页预测标题数/列表数联合分层（仅用预测统计，不涉及 GT）
    by_src: dict[str, list[DiscoveredPage]] = defaultdict(list)
    page_cands_cache: dict[str, list[dict[str, Any]]] = {}
    for ep in disc_pages:
        page_cands_cache[ep.key] = build_page_candidates(
            ep, raw_by_key[ep.key], classified_all[ep.key], ctx_by_key[ep.key], ep.page_number
        )
        by_src[ep.source_group].append(ep)

    # 每个来源组按 (预测标题数>=4, 预测列表数>=3, 其他) 分三格后等比例抽取
    selected: list[DiscoveredPage] = []
    total_pool = len(disc_pages)
    for _src, pool in sorted(by_src.items()):
        quota = max(3, round(page_count * len(pool) / total_pool))
        strata: dict[str, list[DiscoveredPage]] = {"h_rich": [], "l_rich": [], "mixed": []}
        for ep in pool:
            cs = page_cands_cache[ep.key]
            nh = sum(1 for c in cs if c["pred_kind"] == PRED_HEADING)
            nl = sum(1 for c in cs if c["pred_kind"] == PRED_LIST)
            tag = "h_rich" if nh >= 4 and nh >= nl else "l_rich" if nl >= 3 else "mixed"
            strata[tag].append(ep)
        picked: list[DiscoveredPage] = []
        for tag in ("h_rich", "l_rich", "mixed"):
            bucket = sorted(strata[tag], key=lambda e: e.key)
            rng.shuffle(bucket)
            sub_q = round(quota * len(strata[tag]) / max(1, len(pool)))
            picked.extend(bucket[:sub_q])
        # 不足 quota 时从本组剩余页随机补齐
        remain = sorted([e for e in pool if e not in picked], key=lambda e: e.key)
        rng.shuffle(remain)
        picked.extend(remain[: max(0, quota - len(picked))])
        selected.extend(picked[: max(quota, 2)])

    # 若四舍五入后总数偏多/偏少，按确定性排序截断到精确 page_count（不重排入分数信息）
    selected.sort(key=lambda e: e.key)
    if len(selected) > page_count:
        # 等距抽样到精确 page_count，保持来源分布
        idxs = (
            [round(i * (len(selected) - 1) / (page_count - 1)) for i in range(page_count)]
            if page_count > 1
            else [0]
        )
        seen_i: set[int] = set()
        uniq_idxs: list[int] = []
        for i in idxs:
            if i not in seen_i:
                uniq_idxs.append(i)
                seen_i.add(i)
        selected = [selected[i] for i in uniq_idxs]
    elif len(selected) < page_count:
        rest = sorted([e for e in disc_pages if e not in selected], key=lambda e: e.key)
        selected.extend(rest[: page_count - len(selected)])

    selected.sort(key=lambda e: (e.source_group, e.key))
    audit_pages: list[dict[str, Any]] = []
    total_c = 0
    for pos, ep in enumerate(selected):
        cs = page_cands_cache[ep.key]
        total_c += len(cs)
        ol_count = sum(1 for o in ctx_by_key[ep.key].outline if o.page_index == ep.page_number - 1)
        audit_pages.append(
            {
                "audit_pos": pos,
                "page_key": ep.key,
                "file_path": str(ep.file_path),
                "file_name": ep.file_path.name,
                "page_number": ep.page_number,
                "source_group": ep.source_group,
                "page_width": raw_by_key[ep.key].width,
                "page_height": raw_by_key[ep.key].height,
                "pdf_outline_entries_on_page": ol_count,
                "n_candidates": len(cs),
                "candidates": cs,
            }
        )
    return {
        "version": "p106_audit_v1",
        "seed": seed,
        "page_count": len(audit_pages),
        "candidate_count": total_c,
        "pages": audit_pages,
    }


def _round_robin_pick(
    pool: Sequence[dict[str, Any]],
    *,
    quota: int,
    per_file_cap: int,
    rng: random.Random,
    already: set[tuple[str, int]],
) -> list[dict[str, Any]]:
    """跨文件轮转抽样（每文件最多 per_file_cap 页，跳过已在 already 中的 (path, pno)）。"""

    by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in pool:
        key = (r["path"], int(r["pno"]))
        if key not in already:
            by_name[r["name"]].append(r)
    names = sorted(by_name)
    rng.shuffle(names)
    for n in names:
        rng.shuffle(by_name[n])
    out: list[dict[str, Any]] = []
    used_names: Counter[str] = Counter()
    # 多轮轮转，第一轮先铺满不同文件，再加深单文件页数（但不超过 per_file_cap）
    max_rounds = per_file_cap
    for rnd in range(max_rounds):
        for name in names:
            if len(out) >= quota:
                break
            bucket = by_name[name]
            if rnd >= len(bucket):
                continue
            cand = bucket[rnd]
            ckey = (cand["path"], int(cand["pno"]))
            if ckey in already:
                continue
            out.append(cand)
            already.add(ckey)
            used_names[name] += 1
        if len(out) >= quota:
            break
    del used_names
    return out


def select_audit_from_raw_scan(
    raw_scan_path: Path,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    *,
    seed: int = 20261230,
    h_quota: int = 34,
    b_quota: int = 26,
    n_quota: int = 18,
    ctrl_quota: int = 12,
) -> dict[str, Any]:
    """基于与模型预测无关的原始文本密度扫描分层抽样核对页。

    - 标题密集层：`h_lines >= 5` 且 `line_count <= 170`（`h_lines` 来自 PyMuPDF 原始 span 统计）；
    - 圆点列表密集层：`l_bullet >= 3` 且 `line_count <= 170`；
    - 数字编号条目密集层：`l_num >= 6` 且 `l_bullet < 3` 且 `line_count <= 170`；
    - 常规切片/低密对照层：从 14 份切片与低预测密度审计页固定抽样，提供负样本与控制基线。

    抽样仅依赖原始 span 计数与固定随机种子、每文件轮转上限（≤3 页/文件），不按模型预测正误挑页。
    """

    rows = json.loads(raw_scan_path.read_text(encoding="utf-8"))
    # 过滤乱码比例极高的原始 span 行（标题池若 span 文本大量不可读控制字符，则其密度计数不可靠）
    rng = random.Random(seed)
    h_pool = [r for r in rows if r["h_lines"] >= 5 and r["line_count"] <= 170]
    b_pool = [r for r in rows if r["l_bullet"] >= 3 and r["line_count"] <= 170]
    n_pool = [r for r in rows if r["l_num"] >= 6 and r["l_bullet"] < 3 and r["line_count"] <= 170]

    already: set[tuple[str, int]] = set()
    specs: list[tuple[Path, int, str]] = []
    for tag, pool, q in (
        ("raw_h_rich", h_pool, h_quota),
        ("raw_bullet_rich", b_pool, b_quota),
        ("raw_numlist_rich", n_pool, n_quota),
    ):
        for r in _round_robin_pick(pool, quota=q, per_file_cap=3, rng=rng, already=already):
            specs.append((Path(r["path"]), int(r["pno"]), tag))

    # 对照层：从常规发现池中固定种子抽 ctrl_quota 个未选中的页
    disc_pages, _, _ = run_discovery(cache_dir)
    disc_candidates = [
        ep for ep in disc_pages if (str(ep.file_path), ep.page_number) not in already
    ]
    rng.shuffle(disc_candidates)
    ctrl_added = 0
    ctrl_by_name: Counter[str] = Counter()
    for ep in disc_candidates:
        if ctrl_added >= ctrl_quota:
            break
        if ctrl_by_name[ep.file_path.name] >= 2:
            continue
        key_pair = (str(ep.file_path), ep.page_number)
        already.add(key_pair)
        specs.append((ep.file_path, ep.page_number, "control_slice_or_low_density"))
        ctrl_by_name[ep.file_path.name] += 1
        ctrl_added += 1

    pages_list, layouts, outlines = layout_for_specs(specs, cache_dir)
    by_file: dict[str, list[DiscoveredPage]] = defaultdict(list)
    for ep in pages_list:
        by_file[ep.group].append(ep)

    classified_all: dict[str, Page] = {}
    ctx_by_key: dict[str, StructureContext] = {}
    for _f, eps in sorted(by_file.items()):
        ordered = sorted(eps, key=lambda e: e.page_number)
        ctx = build_structure_context(
            [layouts[e.key] for e in ordered], outline=outlines[ordered[0].key]
        )
        cls = _classify_file_pages(eps, layouts, outlines)
        for ep in ordered:
            classified_all[ep.key] = cls[ep.key]
            ctx_by_key[ep.key] = ctx

    ordered_pages = sorted(
        pages_list, key=lambda e: (e.source_group, str(e.file_path), e.page_number)
    )
    audit_pages: list[dict[str, Any]] = []
    total_c = 0
    for pos, ep in enumerate(ordered_pages):
        cs = build_page_candidates(
            ep, layouts[ep.key], classified_all[ep.key], ctx_by_key[ep.key], ep.page_number
        )
        total_c += len(cs)
        ol_count = sum(1 for o in ctx_by_key[ep.key].outline if o.page_index == ep.page_number - 1)
        audit_pages.append(
            {
                "audit_pos": pos,
                "page_key": ep.key,
                "file_path": str(ep.file_path),
                "file_name": ep.file_path.name,
                "page_number": ep.page_number,
                "source_group": ep.source_group,
                "page_width": layouts[ep.key].width,
                "page_height": layouts[ep.key].height,
                "pdf_outline_entries_on_page": ol_count,
                "n_candidates": len(cs),
                "candidates": cs,
            }
        )
    return {
        "version": "p106_audit_raw_density_v1",
        "seed": seed,
        "selection_basis": "raw_text_span_density_pools_round_robin_per_file_cap3_plus_slice_controls",
        "quotas": {"h_rich": h_quota, "b_rich": b_quota, "n_rich": n_quota, "control": ctrl_quota},
        "page_count": len(audit_pages),
        "candidate_count": total_c,
        "pages": audit_pages,
    }


def render_audit_overlays(audit: dict[str, Any], out_dir: Path) -> list[dict[str, Any]]:
    """渲染候选编号叠加图：蓝框=预测标题（标 B{id}:L级别），绿框=预测列表（标 L{id}:层级），橙框=预测正文的候选（标 C{id}）。"""

    fitz = load_pymupdf()
    from PIL import Image, ImageDraw, ImageFont

    out_dir.mkdir(parents=True, exist_ok=True)
    font: Any
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", 17)
    except OSError:
        font = ImageFont.load_default()

    COL_H = (29, 78, 216)  # blue-700
    COL_L = (22, 163, 74)  # green-600
    COL_B = (234, 88, 12)  # orange-600
    manifest: list[dict[str, Any]] = []

    pdf_cache: dict[str, Any] = {}
    try:
        for rec in audit["pages"]:
            fp = rec["file_path"]
            if fp not in pdf_cache:
                pdf_cache[fp] = fitz.open(fp)
            doc = pdf_cache[fp]
            pobj = doc[rec["page_number"] - 1]
            dpi = 135
            pix = pobj.get_pixmap(dpi=dpi, alpha=False)
            img_name = f"p{rec['audit_pos']:03d}_pg{rec['page_number']}.png"
            img_path = out_dir / img_name
            pix.save(str(img_path))
            img = Image.open(img_path).convert("RGB")
            draw = ImageDraw.Draw(img)
            scale = dpi / 72.0
            pw = img.width

            for c in rec["candidates"]:
                x0, y0, x1, y1 = [v * scale for v in c["box"]]
                if c["pred_kind"] == PRED_HEADING:
                    col = COL_H
                    label = f"B{c['local_id']}:{c['pred_level']}"
                elif c["pred_kind"] == PRED_LIST:
                    col = COL_L
                    label = f"L{c['local_id']}:{c['pred_list_level']}"
                else:
                    col = COL_B
                    label = f"C{c['local_id']}"

                # 左侧竖括号 + 细矩形框
                draw.rectangle([x0 - 2, y0 - 1, x1 + 2, y1 + 1], outline=col, width=1)
                lx = max(2.0, x0 - 7.0)
                draw.line([(lx, y0), (lx, y1)], fill=col, width=4)
                # 编号底牌放在框左上（若左侧空间够则放左侧栏外，否则放框内左上）
                tw = draw.textlength(label, font=font)
                bx = max(2.0, lx - tw - 10.0)
                if bx + tw + 8 > pw - 2:
                    bx = x0
                by = max(0.0, y0 - 21.0)
                if by < 0:
                    by = y0 + 2
                draw.rectangle([bx, by, bx + tw + 8, by + 21], fill=col)
                draw.text((bx + 4, by + 1), label, fill=(255, 255, 255), font=font)

            img.save(img_path)
            manifest.append(
                {
                    "audit_pos": rec["audit_pos"],
                    "image": img_name,
                    "file_name": rec["file_name"],
                    "page_number": rec["page_number"],
                    "n_candidates": rec["n_candidates"],
                }
            )
    finally:
        for doc in pdf_cache.values():
            doc.close()
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def write_labels_template(audit: dict[str, Any], path: Path) -> None:
    """生成核对标注模板：所有 verified=false，labels 中预填 null 强制核对者填写（防止直接拿预测当真值）。"""

    pages_out = []
    for rec in audit["pages"]:
        labels = {}
        for c in rec["candidates"]:
            labels[str(c["local_id"])] = {
                "gt_kind": None,
                "gt_level": None,
                "gt_list_level": None,
                "pred_snapshot": [c["pred_kind"], c["pred_level"], c["pred_list_level"]],
                "span_ok": True,
            }
        pages_out.append(
            {
                "audit_pos": rec["audit_pos"],
                "page_key": rec["page_key"],
                "verified": False,
                "reviewer": "",
                "labels": labels,
                "extra_gt": [],
                "note": "",
            }
        )
    out = {
        "reviewer_type": "AI_visual_audit_not_user_manual",
        "criteria": "P1-06 AI 叠加图核对（延续 P1-04/P1-05 替代伪真值口径；非用户亲核）",
        "verified_page_count": 0,
        "pages": pages_out,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")


def score_labels(audit: dict[str, Any], labels_doc: dict[str, Any]) -> dict[str, Any]:
    """根据核对后的 labels 计算标题识别 P/R/F1、双口径层级准确率与列表 P/R/F1。

    两套口径同时报告：
    - 主口径（严格块级 clean）：标签可给某候选标 ``span_ok: false``（例如标题折行未并全、
      或框把标题与正文/多条目合并）。严格口径下该候选的预测不计为干净 TP（若预测为标题/列表则计 FP，
      若 GT 为对应结构则同时计 FN）。所有指标默认采用严格块级口径作为门禁判定依据。
    - 参考口径（纯角色分类 role_only）：不检查 ``span_ok``，只看 Paragraph.role/level 判定是否正确。
    """

    labels_by_pos = {p["audit_pos"]: p for p in labels_doc.get("pages", [])}
    missing_verified: list[int] = []
    incomplete: list[str] = []

    # 严格块级计数器
    c_tp_h = c_fp_h = c_fn_h = 0
    c_tp_l = c_fp_l = c_fn_l = 0
    c_h_lv_ok_strict = 0  # 分母为全部 GT 标题
    c_l_lv_ok_strict = 0
    c_l_lv_ok_det = 0

    # 纯角色计数器
    r_tp_h = r_fp_h = r_fn_h = 0
    r_tp_l = r_fp_l = r_fn_l = 0

    gt_h_total = gt_l_total = 0
    pred_h_total = 0
    pred_l_total = 0
    span_issue_count = 0

    confusion: Counter[str] = Counter()
    level_confusion: Counter[str] = Counter()
    error_examples: dict[str, list[dict[str, Any]]] = defaultdict(list)
    strata_stats: dict[str, Counter[str]] = defaultdict(Counter)

    def record_ex(bucket: str, item: dict[str, Any]) -> None:
        if len(error_examples[bucket]) < 50:
            error_examples[bucket].append(item)

    for ap in audit["pages"]:
        pos = ap["audit_pos"]
        lp = labels_by_pos.get(pos)
        if lp is None or not lp.get("verified"):
            missing_verified.append(pos)
            continue
        labs = lp.get("labels", {})
        st = strata_stats[ap["source_group"]]
        for c in ap["candidates"]:
            lid = str(c["local_id"])
            lab = labs.get(lid)
            if lab is None or lab.get("gt_kind") not in VALID_GT_KINDS:
                incomplete.append(f"{ap['page_key']}#{lid}")
                continue
            gk = lab["gt_kind"]
            pk = c["pred_kind"]
            span_ok = bool(lab.get("span_ok", True))
            gl = lab.get("gt_level")
            gll = lab.get("gt_list_level")
            if gk == "heading" and (not isinstance(gl, int) or not (1 <= gl <= 6)):
                incomplete.append(f"{ap['page_key']}#{lid}:bad_gt_level")
                continue
            if gk == "list_item" and (not isinstance(gll, int) or gll < 0):
                incomplete.append(f"{ap['page_key']}#{lid}:bad_gt_list_level")
                continue

            confusion[f"pred={pk}->gt={gk}"] += 1
            if pk == PRED_HEADING:
                pred_h_total += 1
            if pk == PRED_LIST:
                pred_l_total += 1
            if not span_ok and (pk != PRED_BODY or gk in ("heading", "list_item")):
                span_issue_count += 1

            gt_is_h = gk == "heading"
            gt_is_l = gk == "list_item"
            pred_is_h = pk == PRED_HEADING
            pred_is_l = pk == PRED_LIST

            # ---- 纯角色口径 ----
            r_h_hit = pred_is_h and gt_is_h
            if r_h_hit:
                r_tp_h += 1
            elif pred_is_h and not gt_is_h:
                r_fp_h += 1
            if gt_is_h and not r_h_hit:
                r_fn_h += 1

            r_l_hit = pred_is_l and gt_is_l
            if r_l_hit:
                r_tp_l += 1
            elif pred_is_l and not gt_is_l:
                r_fp_l += 1
            if gt_is_l and not r_l_hit:
                r_fn_l += 1

            # ---- 严格块级口径（span_ok=False 时不计干净 TP）----
            c_h_hit = pred_is_h and gt_is_h and span_ok
            if pred_is_h and not c_h_hit:
                c_fp_h += 1
                st["h_fp"] += 1
                record_ex("h_fp", _brief_item(c, lab))
            if gt_is_h:
                gt_h_total += 1
                st["gt_h"] += 1
                level_confusion[
                    f"{gl}->{c['pred_level'] if c_h_hit else ('span_bad' if pred_is_h and gt_is_h else 'miss')}"
                ] += 1
                if c_h_hit:
                    c_tp_h += 1
                    st["h_tp"] += 1
                    if c["pred_level"] == gl:
                        c_h_lv_ok_strict += 1
                    else:
                        record_ex("h_wrong_level", _brief_item(c, lab))
                else:
                    c_fn_h += 1
                    st["h_fn"] += 1
                    record_ex("h_fn_or_span", _brief_item(c, lab))

            c_l_hit = pred_is_l and gt_is_l and span_ok
            if pred_is_l and not c_l_hit:
                c_fp_l += 1
                st["l_fp"] += 1
                record_ex("l_fp", _brief_item(c, lab))
            if gt_is_l:
                gt_l_total += 1
                st["gt_l"] += 1
                if c_l_hit:
                    c_tp_l += 1
                    st["l_tp"] += 1
                    if gll == c["pred_list_level"]:
                        c_l_lv_ok_strict += 1
                        c_l_lv_ok_det += 1
                else:
                    c_fn_l += 1
                    st["l_fn"] += 1
                    record_ex("l_fn_or_span", _brief_item(c, lab))

        for ex in lp.get("extra_gt", []) or []:
            kind = ex.get("kind")
            if kind == "heading":
                c_fn_h += 1
                r_fn_h += 1
                gt_h_total += 1
                st["h_fn"] += 1
                st["gt_h"] += 1
                record_ex("h_fn_extra", {"page": ap["page_key"], **ex})
            elif kind == "list_item":
                c_fn_l += 1
                r_fn_l += 1
                gt_l_total += 1
                st["l_fn"] += 1
                st["gt_l"] += 1
                record_ex("l_fn_extra", {"page": ap["page_key"], **ex})

    if missing_verified or incomplete:
        return {
            "ok": False,
            "error": "存在未核对页面或缺失/非法标签字段，拒绝计分",
            "unverified_pages": missing_verified[:20],
            "incomplete_count": len(incomplete),
            "incomplete_samples": incomplete[:20],
        }

    # 纯角色下已检出 GT 标题的层级准确率（不含 extra FN）
    r_h_role_level_ok_tp = 0
    for ap in audit["pages"]:
        lp = labels_by_pos[ap["audit_pos"]]
        for c in ap["candidates"]:
            lab = lp["labels"][str(c["local_id"])]
            if (
                lab["gt_kind"] == "heading"
                and c["pred_kind"] == PRED_HEADING
                and c["pred_level"] == lab.get("gt_level")
            ):
                r_h_role_level_ok_tp += 1

    def prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
        p = tp / (tp + fp) if (tp + fp) else 0.0
        r = tp / (tp + fn) if (tp + fn) else 0.0
        f = 2 * p * r / (p + r) if (p + r) else 0.0
        return p, r, f

    cp_p, cp_r, cp_f = prf(c_tp_h, c_fp_h, c_fn_h)
    lp_p, lp_r, lp_f = prf(c_tp_l, c_fp_l, c_fn_l)
    rp_p, rp_r, rp_f = prf(r_tp_h, r_fp_h, r_fn_h)
    rlp_p, rlp_r, rlp_f = prf(r_tp_l, r_fp_l, r_fn_l)

    c_lv_strict = c_h_lv_ok_strict / gt_h_total if gt_h_total else 0.0
    c_lv_det = (
        c_h_lv_ok_strict / c_tp_h if c_tp_h else 0.0
    )  # 严格 TP 中层级别对的比例（即“干净检出且层级对”/干净检出）
    r_lv_strict = r_h_role_level_ok_tp / gt_h_total if gt_h_total else 0.0
    r_lv_det = r_h_role_level_ok_tp / r_tp_h if r_tp_h else 0.0

    strict_pass = (
        cp_p >= 0.90
        and cp_r >= 0.90
        and c_lv_strict >= 0.90
        and lp_f >= 0.90
        and gt_h_total >= 200
        and gt_l_total >= 200
    )
    return {
        "ok": True,
        "scope": {
            "audit_pages": len(audit["pages"]),
            "candidate_count": audit["candidate_count"],
            "gt_heading_count": gt_h_total,
            "gt_list_count": gt_l_total,
            "min_required_gt_heading": 200,
            "min_required_gt_list": 200,
            "sample_size_satisfied": gt_h_total >= 200 and gt_l_total >= 200,
            "span_issue_count": span_issue_count,
            "reviewer_note": labels_doc.get("reviewer_type", ""),
        },
        "strict_clean_block_metrics": {
            "description": "主口径：标题/列表跨度残缺或合并（span_ok=false）不计干净检出；同时满足类型与层级正确另见层级项",
            "headings": {
                "tp": c_tp_h,
                "fp": c_fp_h,
                "fn": c_fn_h,
                "precision": round(cp_p, 4),
                "recall": round(cp_r, 4),
                "f1": round(cp_f, 4),
                "level_acc_strict_all_gt": round(c_lv_strict, 4),
                "level_acc_among_clean_tp": round(c_lv_det, 4),
            },
            "lists": {
                "tp": c_tp_l,
                "fp": c_fp_l,
                "fn": c_fn_l,
                "precision": round(lp_p, 4),
                "recall": round(lp_r, 4),
                "f1": round(lp_f, 4),
                "list_level_acc_all_gt": round(c_l_lv_ok_strict / gt_l_total, 4)
                if gt_l_total
                else 0.0,
                "list_level_acc_among_clean_tp": round(c_l_lv_ok_det / c_tp_l, 4)
                if c_tp_l
                else 0.0,
            },
        },
        "role_only_metrics": {
            "description": "参考口径：仅看段落 role/level/list_level，不计跨度合并/残缺问题",
            "headings": {
                "tp": r_tp_h,
                "fp": r_fp_h,
                "fn": r_fn_h,
                "precision": round(rp_p, 4),
                "recall": round(rp_r, 4),
                "f1": round(rp_f, 4),
                "level_acc_strict_all_gt": round(r_lv_strict, 4),
                "level_acc_among_tp": round(r_lv_det, 4),
            },
            "lists": {
                "tp": r_tp_l,
                "fp": r_fp_l,
                "fn": r_fn_l,
                "precision": round(rlp_p, 4),
                "recall": round(rlp_r, 4),
                "f1": round(rlp_f, 4),
            },
        },
        "pass_090_checklist_strict": strict_pass,
        # 兼容旧字段访问：顶层 headings/lists 指向严格主口径
        "headings": {
            "precision": round(cp_p, 4),
            "recall": round(cp_r, 4),
            "f1": round(cp_f, 4),
            "level_acc_strict_all_gt": round(c_lv_strict, 4),
            "pass": cp_p >= 0.90 and cp_r >= 0.90 and c_lv_strict >= 0.90,
        },
        "lists": {
            "precision": round(lp_p, 4),
            "recall": round(lp_r, 4),
            "f1": round(lp_f, 4),
            "pass": lp_f >= 0.90,
        },
        "confusion": dict(sorted(confusion.items())),
        "heading_level_confusion_gt_to_pred": dict(sorted(level_confusion.items())),
        "by_source_group": {k: dict(v) for k, v in sorted(strata_stats.items())},
        "error_examples": error_examples,
    }


def _brief_item(c: dict[str, Any], lab: dict[str, Any]) -> dict[str, Any]:
    return {
        "cid": c["cid"],
        "local_id": c["local_id"],
        "text": c["text"][:80],
        "pred": [c["pred_kind"], c["pred_level"], c["pred_list_level"]],
        "gt": [lab.get("gt_kind"), lab.get("gt_level"), lab.get("gt_list_level")],
        "box": c["box"],
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--discover", action="store_true", help="抽取发现池并输出各页预测统计摘要")
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    ap.add_argument("--summary-out", type=Path, help="发现池各页预测计数摘要 JSON")
    ap.add_argument("--select-audit", action="store_true", help="从发现池固定种子分层抽取核对页")
    ap.add_argument(
        "--raw-scan", type=Path, help="原始文本密度扫描 JSON，指定后按原始密度层抽样核对页"
    )
    ap.add_argument("--page-count", type=int, default=52)
    ap.add_argument("--seed", type=int, default=20261230)
    ap.add_argument("--audit-out", type=Path)
    ap.add_argument("--render-dir", type=Path)
    ap.add_argument("--labels-template-out", type=Path)
    ap.add_argument("--score", action="store_true")
    ap.add_argument("--audit-in", type=Path)
    ap.add_argument("--labels-in", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument(
        "--line-set-gt",
        type=Path,
        help="按精确行下标集合 GT JSON（含 pages 字段）实时运行模型并评分",
    )
    args = ap.parse_args(argv)

    if args.line_set_gt is not None:
        assert args.out, "--line-set-gt 需同时指定 --out"
        lres = run_line_set_eval(args.line_set_gt, args.cache_dir)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(lres, ensure_ascii=False, indent=2), encoding="utf-8")
        for k in ("main90_text", "combined_text", "combined_all"):
            m = lres[k]
            print(
                f"{k}: H strict={m['heading']['strict']} lvl(allGT)={m['heading']['lvl_strict_all_gt']} "
                f"| L strict={m['list_item']['strict']}"
            )
        return 0

    audit_data: dict[str, Any] | None = None
    if args.audit_in and args.audit_in.exists():
        audit_data = json.loads(args.audit_in.read_text(encoding="utf-8"))

    if args.discover or args.select_audit or (args.render_dir and audit_data is None):
        disc_pages, layouts, outlines = run_discovery(args.cache_dir)
        print(f"发现池页数：{len(disc_pages)}")
        by_src = Counter(ep.source_group for ep in disc_pages)
        print(f"来源分组：{dict(sorted(by_src.items()))}")
        if args.summary_out:
            by_file: dict[str, list[DiscoveredPage]] = defaultdict(list)
            for ep in disc_pages:
                by_file[ep.group].append(ep)
            rows: list[dict[str, Any]] = []
            for _, eps in sorted(by_file.items()):
                cls = _classify_file_pages(eps, layouts, outlines)
                for ep in eps:
                    nh = sum(
                        1
                        for r in cls[ep.key].regions
                        if isinstance(r.block, Paragraph) and "p106_heading" in r.reasons
                    )
                    nl = sum(
                        1
                        for r in cls[ep.key].regions
                        if isinstance(r.block, Paragraph) and "p106_list_item" in r.reasons
                    )
                    rows.append(
                        {
                            "page_key": ep.key,
                            "source_group": ep.source_group,
                            "pred_heading": nh,
                            "pred_list": nl,
                        }
                    )
            args.summary_out.parent.mkdir(parents=True, exist_ok=True)
            args.summary_out.write_text(
                json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(
                f"预测总数：heading={sum(r['pred_heading'] for r in rows)}, list={sum(r['pred_list'] for r in rows)}"
            )
    if args.raw_scan is not None:
        audit_data = select_audit_from_raw_scan(args.raw_scan, args.cache_dir, seed=args.seed)
        assert args.audit_out is not None, "--raw-scan 需同时指定 --audit-out"
        args.audit_out.parent.mkdir(parents=True, exist_ok=True)
        args.audit_out.write_text(
            json.dumps(audit_data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            f"[raw-scan] 已选核对页 {audit_data['page_count']} 页，候选总数 {audit_data['candidate_count']}；"
            f"预测标题候选 {sum(1 for p in audit_data['pages'] for c in p['candidates'] if c['pred_kind'] == 'heading')}，"
            f"预测列表候选 {sum(1 for p in audit_data['pages'] for c in p['candidates'] if c['pred_kind'] == 'list_item')}"
        )
    elif args.select_audit:
        disc_pages, layouts, outlines = run_discovery(args.cache_dir)
        audit_data = select_audit_sample(
            disc_pages, layouts, outlines, page_count=args.page_count, seed=args.seed
        )
        assert args.audit_out is not None, "--select-audit 需同时指定 --audit-out"
        args.audit_out.parent.mkdir(parents=True, exist_ok=True)
        args.audit_out.write_text(
            json.dumps(audit_data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            f"已选核对页 {audit_data['page_count']} 页，候选总数 {audit_data['candidate_count']}；"
            f"预测标题候选 {sum(1 for p in audit_data['pages'] for c in p['candidates'] if c['pred_kind'] == 'heading')}，"
            f"预测列表候选 {sum(1 for p in audit_data['pages'] for c in p['candidates'] if c['pred_kind'] == 'list_item')}"
        )

    if audit_data is not None:
        if args.render_dir:
            manifest = render_audit_overlays(audit_data, args.render_dir)
            print(f"已渲染叠加图 {len(manifest)} 张到 {args.render_dir}")
        if args.labels_template_out:
            write_labels_template(audit_data, args.labels_template_out)
            print(f"已写出标注模板 {args.labels_template_out}")

    if args.score:
        assert args.labels_in and args.out, "--score 需指定 --labels-in 与 --out"
        assert audit_data is not None, "--score 需同时用 --audit-in 指定抽样文件"
        labels_doc = json.loads(args.labels_in.read_text(encoding="utf-8"))
        res = score_labels(audit_data, labels_doc)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            json.dumps(
                {k: res[k] for k in ("ok", "scope", "headings", "lists") if k in res},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if res.get("ok") else 2
    return 0


def map_out_line_indices(
    out_lines: Sequence[Line], orig_boxes: Sequence[Sequence[float]]
) -> frozenset[int]:
    """把分类输出区域中的 ``Line`` 几何框映射回原始行下标集合（重叠与基线对齐判定）。"""

    s: set[int] = set()
    for ln in out_lines:
        if ln.box is None:
            continue
        b = (ln.box.x0, ln.box.y0, ln.box.x1, ln.box.y1)
        lh = max(1.0, b[3] - b[1])
        for i, ob in enumerate(orig_boxes):
            oh = max(1.0, ob[3] - ob[1])
            ov_y = max(0.0, min(b[3], ob[3]) - max(b[1], ob[1]))
            ov_x = min(b[2], ob[2]) - max(b[0], ob[0])
            if ov_y / min(lh, oh) >= 0.6 and ov_x > 1.0:
                cy1, cy2 = (b[1] + b[3]) / 2, (ob[1] + ob[3]) / 2
                if min(b[3], ob[3]) >= max(cy1, cy2) or abs(cy1 - cy2) <= 0.45 * min(lh, oh):
                    s.add(i)
    return frozenset(s)


def _prf(tp: int, fp: int, fn: int) -> dict[str, Any]:
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f = 2 * p * r / (p + r) if (p + r) else 0.0
    return dict(tp=tp, fp=fp, fn=fn, precision=round(p, 4), recall=round(r, 4), f1=round(f, 4))


def evaluate_line_set_gt(
    gt_pages: Sequence[dict[str, Any]],
    preds_by_pos: Mapping[int, Sequence[dict[str, Any]]],
) -> dict[str, Any]:
    """按人工核对的精确行下标集合计算标题/列表严格与角色口径指标。

    - ``strict``：预测行集合与 GT ``line_idxs`` 完全相等才计 TP（角色+完整行集同时正确）；
      严格 TP 中 ``level``/``list_level`` 与 GT 相等者计入 ``lvl_strict_all_gt``（分母为全部 GT）与
      ``lvl_strict_tp``（分母为严格 TP）。
    - ``role``：按行集合 IoU≥0.5 贪心一对一配对，衡量段落角色/类型口径表现，用于对照行集粒度损耗。
    - ``*_text`` 子集只计非表格域 GT 项（P1-06 文本标题与正文列表主门禁）；``combined_all`` 含表格域项。
    """

    def score_subset(pages_subset: Sequence[dict[str, Any]], mode: str) -> dict[str, Any]:
        sub_pos = {p["audit_pos"] for p in pages_subset}
        preds_sub = {pos: list(preds_by_pos.get(pos, ())) for pos in sub_pos}
        out: dict[str, Any] = {}
        for kind, lkey in (("heading", "level"), ("list_item", "list_level")):
            gts: list[tuple[int, dict[str, Any]]] = []
            for p in pages_subset:
                items = list(p["gt_items"])
                if mode == "all":
                    seen = {li for g in items for li in g["line_idxs"]}
                    for tg in p["gt_items_table_scope"]:
                        li = [x for x in tg["line_idxs"] if x not in seen]
                        if li:
                            items.append(dict(tg, line_idxs=li))
                            seen.update(li)
                for g in items:
                    if g["kind"] == kind:
                        gts.append((p["audit_pos"], g))
            n_gt = len(gts)
            n_pred = sum(len([x for x in preds_sub[pos] if x["kind"] == kind]) for pos in sub_pos)
            epairs: list[tuple[int, int, int]] = []
            rpairs: list[tuple[float, int, int, int]] = []
            for gi, (pos, g) in enumerate(gts):
                gls = frozenset(g["line_idxs"])
                for pi, p in enumerate(preds_sub[pos]):
                    if p["kind"] != kind:
                        continue
                    pls = frozenset(p["lines"])
                    union = len(gls | pls)
                    ov = len(gls & pls) / union if union else 0.0
                    if ov >= 0.999 and len(gls) == len(pls):
                        epairs.append((gi, pos, pi))
                    if ov >= 0.5:
                        rpairs.append((ov, gi, pos, pi))
            used_g: set[int] = set()
            used_p: set[tuple[int, int]] = set()
            s_lv_ok = 0
            for gi, pos, pi in epairs:
                if gi not in used_g and (pos, pi) not in used_p:
                    used_g.add(gi)
                    used_p.add((pos, pi))
                    if preds_sub[pos][pi][lkey] == gts[gi][1][lkey]:
                        s_lv_ok += 1
            s_tp = len(used_g)
            r_tp, ug2, up2, r_lv_ok = 0, set(), set(), 0
            matched_role: dict[int, tuple[int, int]] = {}
            for _ov, gi, pos, pi in sorted(rpairs, key=lambda x: -x[0]):
                if gi not in ug2 and (pos, pi) not in up2:
                    ug2.add(gi)
                    up2.add((pos, pi))
                    r_tp += 1
                    matched_role[gi] = (pos, pi)
                    if preds_sub[pos][pi][lkey] == gts[gi][1][lkey]:
                        r_lv_ok += 1
            gt_by_pos = {p["audit_pos"]: p for p in pages_subset}
            d: dict[str, Any] = dict(
                n_gt=n_gt,
                n_pred=n_pred,
                strict=_prf(s_tp, n_pred - s_tp, n_gt - s_tp),
                role=_prf(r_tp, n_pred - r_tp, n_gt - r_tp),
                lvl_strict_all_gt=round(s_lv_ok / n_gt, 4) if n_gt else 0.0,
                lvl_strict_tp=round(s_lv_ok / max(1, s_tp), 4),
                lvl_role_tp=round(r_lv_ok / max(1, r_tp), 4),
            )
            if kind == "heading":
                d["detail"] = dict(
                    fp=[
                        dict(
                            pos=pos,
                            text=p["text"][:70],
                            level=p["level"],
                            lines=p["lines"],
                        )
                        for pos in sorted(sub_pos)
                        for pi, p in enumerate(preds_sub[pos])
                        if p["kind"] == kind and (pos, pi) not in used_p
                    ],
                    missed=[
                        dict(
                            pos=pos,
                            level=g["level"],
                            lines=g["lines_text"],
                            line_idxs=g["line_idxs"],
                        )
                        for gi, (pos, g) in enumerate(gts)
                        if gi not in used_g
                    ],
                    wrong_level=[
                        dict(
                            pos=pos,
                            gt=gts[gi][1]["level"],
                            pred=preds_sub[pos][pi]["level"],
                            text=gts[gi][1]["lines_text"][0][:50],
                        )
                        for gi, pos, pi in epairs
                        if gi in used_g
                        and (pos, pi) in used_p
                        and preds_sub[pos][pi][lkey] != gts[gi][1][lkey]
                    ],
                )
            else:
                span_mis = []
                for gi, (pos, pi) in matched_role.items():
                    if gi not in used_g:
                        pgt = gt_by_pos[pos]
                        gls_s = set(gts[gi][1]["line_idxs"])
                        pls_s = set(preds_sub[pos][pi]["lines"])
                        span_mis.append(
                            dict(
                                pos=pos,
                                gt=gts[gi][1]["lines_text"][:2],
                                pred=preds_sub[pos][pi]["text"][:50],
                                only_pred=[
                                    pgt["orig_line_texts"][i][:24] for i in sorted(pls_s - gls_s)
                                ],
                                only_gt=[
                                    pgt["orig_line_texts"][i][:24] for i in sorted(gls_s - pls_s)
                                ],
                            )
                        )
                d["detail"] = dict(
                    strict_fp=[
                        dict(
                            pos=pos,
                            nlines=len(p["lines"]),
                            text=p["text"][:60],
                            lines=p["lines"],
                        )
                        for pos in sorted(sub_pos)
                        for pi, p in enumerate(preds_sub[pos])
                        if p["kind"] == kind and (pos, pi) not in used_p
                    ],
                    strict_fn=[
                        dict(
                            pos=pos,
                            nlines=len(g["line_idxs"]),
                            lines=g["lines_text"][:2],
                            line_idxs=g["line_idxs"],
                        )
                        for gi, (pos, g) in enumerate(gts)
                        if gi not in used_g
                    ],
                    span_mismatches=span_mis,
                )
            out[kind] = d
        return out

    main_pages = [p for p in gt_pages if p["audit_pos"] < 1000]
    extra_pages = [p for p in gt_pages if p["audit_pos"] >= 1000]
    return {
        "main90_text": score_subset(main_pages, "text"),
        "extra40_text": score_subset(extra_pages, "text"),
        "combined_text": score_subset(gt_pages, "text"),
        "combined_all": score_subset(gt_pages, "all"),
    }


def run_line_set_eval(gt_path: Path, cache_dir: Path, *, gt_key: str = "pages") -> dict[str, Any]:
    """读取行集 GT JSON 并实时运行分类器计算指标（不缓存模型预测，保证结果反映当前代码）。"""

    gt_doc = json.loads(gt_path.read_text(encoding="utf-8"))
    gt_pages = gt_doc[gt_key]
    by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in gt_pages:
        by_file[p["file_path"]].append(p)

    preds_all: dict[int, list[dict[str, Any]]] = {}
    for fp, plist in sorted(by_file.items()):
        ordered = sorted(plist, key=lambda e: e["page_number"])
        specs = [(Path(fp), e["page_number"], e.get("source_group", "main")) for e in ordered]
        eps, layouts, outlines = layout_for_specs(specs, cache_dir)
        ep_by_pno = {e.page_number: e for e in eps}
        pgs = [layouts[ep_by_pno[e["page_number"]].key] for e in ordered]
        ol = outlines[ep_by_pno[ordered[0]["page_number"]].key]
        ctx = build_structure_context(pgs, outline=ol)
        orig_b_by_pos = {e["audit_pos"]: e["orig_line_boxes"] for e in ordered}
        for e in ordered:
            pos = e["audit_pos"]
            pg = layouts[ep_by_pno[e["page_number"]].key]
            cls_pg = classify_page_headings_lists(pg, context=ctx)
            orig_b = orig_b_by_pos[pos]
            pr: list[dict[str, Any]] = []
            for reg in cls_pg.regions:
                blk = reg.block
                if isinstance(blk, Paragraph) and blk.role in (
                    ParagraphRole.HEADING,
                    ParagraphRole.LIST_ITEM,
                ):
                    lset = map_out_line_indices(reg.lines, orig_b)
                    if lset:
                        pr.append(
                            {
                                "lines": sorted(lset),
                                "kind": "heading"
                                if blk.role is ParagraphRole.HEADING
                                else "list_item",
                                "level": blk.level or 1,
                                "list_level": blk.list_level or 0,
                                "text": blk.text,
                            }
                        )
            preds_all[pos] = pr

    res = evaluate_line_set_gt(gt_pages, preds_all)
    code_path = ROOT / "convert_tool" / "infrastructure" / "document_ir" / "headings_lists.py"
    res["meta"] = {
        "code_sha1": hashlib.sha1(code_path.read_bytes()).hexdigest(),
        "gt_path": str(gt_path),
        "page_count": len(gt_pages),
    }
    return res


if __name__ == "__main__":
    raise SystemExit(main())
