"""P1-05 段落切分伪真值构建、F1 评测与 Word 强制换行占比评测工具。

伪真值方案（用户确认的「Acrobat + 交叉筛选 + 抽检」）：
- 复用本机 Acrobat 导出的 Word（`audit_20261222/acrobat/{idx}.docx`），不依赖 Acrobat 分节/分页符；
- 输入行严格采用 P1-05 的真实契约数据：P1-04 `extract_page_layout` 产出的 `Region.lines`
  （已合并同一基线碎片、按栏归入区域），区域类型取 `BODY` / `LIST`（段落合并主对象）；
- 用全局单调段落游标把 Acrobat 非文本框 `<w:p>` 段落对齐到页内区域行序列的紧凑字符流；
- 客观交叉筛选（不使用 P1-05 的预测结果，避免循环验证）：
  1. 只统计物理纵向相邻行（基线差为正且不超过区域典型行距 2.6 倍，剔除跨栏跳行）；
  2. 段首切点要求段落紧凑文本在源行内起始偏移 <= max(2, 8% 行长)，避免段中错位当段首；
  3. 内部延续标签只取段落覆盖区间内部行对，跨行投票冲突（既被某段包含又被另一段开头切断）一律不评分；
  4. 表格行覆盖或未被非表格段落覆盖的边界不评分；单页需同时有足够切点与非切点样本。

段落切分 F1（`paragraph_f1` 供 P1-07 直接复用）：
- 对相邻行位置 `i`（行 `i` 与 `i+1` 之间）判断是否切段；`pred_breaks`/`gt_breaks` 为切点行下标集合；
- 传入 `valid` 时只在 `valid` 集合内计算 TP/FP/FN（可评分位置之外不罚分）；
- 汇总微平均：`P = sum(TP)/(sum(TP)+sum(FP))`，`R = sum(TP)/(sum(TP)+sum(FN))`，`F1 = 2PR/(P+R)`。

用法：
1. 构建伪真值 + 渲染抽检叠加图：
   `py -3.12 -m tools.eval_paragraphs --build-gt --gt-out <gt.json> --render-dir <dir> --audit-render-count 20`
2. 离线复现评测（只依赖 GT JSON 与 PDF 源文件，不需要本机安装 Acrobat）：
   `py -3.12 -m tools.eval_paragraphs --eval --gt-in <gt.json> --out <result.json> --docx-out <out.docx>`
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import random
import re
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from statistics import median
from typing import Any, NamedTuple

from convert_tool.infrastructure.converters.fidelity.flow_match import (
    _group_lines as legacy_group_lines,
)
from convert_tool.infrastructure.document_ir.model import (
    Line,
    Paragraph,
    ParagraphRole,
    RegionType,
)
from convert_tool.infrastructure.document_ir.paragraphs import (
    group_line_indices,
    lines_to_paragraph,
    merge_page_paragraphs,
)
from convert_tool.infrastructure.document_ir.regions import extract_page_layout
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf
from tools.eval_regions import LOCAL_TEST_DIR, SLICES

ROOT = Path(__file__).resolve().parents[1]
ACRO_DIR = ROOT / "audit_20261222" / "acrobat"
AUDIT_JSONL = ROOT / "audit_20261228" / "results.jsonl"
DEFAULT_SEED = 20261229
DEFAULT_MAX_PAGES_PER_FILE = 18
DEFAULT_MAX_GT_PAGES = 140
DEFAULT_PER_FILE_CAP = 5
DEFAULT_AUDIT_RENDER_COUNT = 20

# P1-05 段落合并的主要区域输入（纯文本段落与列表项区域）。
EVAL_REGION_TYPES = frozenset({RegionType.BODY, RegionType.LIST})


def paragraph_f1(
    pred_breaks: set[int] | Sequence[int],
    gt_breaks: set[int] | Sequence[int],
    valid: set[int] | Sequence[int] | None = None,
) -> dict[str, Any]:
    """计算相邻行切分边界的 Precision / Recall / F1（传入 valid 时只在该集合内统计）。"""
    p = set(pred_breaks)
    g = set(gt_breaks)
    if valid is not None:
        v = set(valid)
        p &= v
        g &= v
    tp = len(p & g)
    fp = len(p - g)
    fn = len(g - p)
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = 2.0 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }


def _norm_compact(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in t if not ch.isspace() and ch != "\u00ad")


def _line_baseline_size(line: Line) -> tuple[float, float]:
    non_space = [ch for ch in line.chars if not ch.text.isspace()]
    origins = [ch.origin[1] for ch in (non_space or list(line.chars))]
    sizes = [float(ch.size) for ch in non_space if ch.size and ch.size > 0]
    baseline = float(median(origins)) if origins else (line.box.y1 if line.box else 0.0)
    size = float(median(sizes)) if sizes else (line.box.height if line.box else 10.0)
    return baseline, size


def _line_fingerprint(line: Line) -> str:
    box = line.box
    assert box is not None
    raw = f"{box.x0:.1f},{box.y0:.1f},{box.x1:.1f},{box.y1:.1f}|{_norm_compact(line.text)}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


def _page_eval_groups(pdf_page: Any, pno: int) -> tuple[list[list[Line]], Any]:
    """返回 P1-04 中参与段落合并的区域行列表 `groups`（每组为一个 Region.lines）与整页布局 Page。"""
    layout = extract_page_layout(pdf_page, pno)
    groups = [
        list(reg.lines) for reg in layout.regions if reg.type in EVAL_REGION_TYPES and reg.lines
    ]
    return groups, layout


_TERMINAL_END_CHARS = frozenset("。！？；.!?;:%…")
_CLOSING_WRAP_CHARS = frozenset("\"'”’）)]】")
_BRACKET_ITEM_START_RE = re.compile(r"^\s*\[\d{1,3}\](?=\D)")
_LINE_SENT_END_RE = re.compile(r"[。！？.!?][\"'”’）)\]】\s]*$")
_NUMERIC_LABEL_RE = re.compile(r"^[0-9.,%+\-−]+$")


def _ends_with_terminal_punct(nc: str) -> bool:
    t = nc.rstrip()
    while t and t[-1] in _CLOSING_WRAP_CHARS:
        t = t[:-1]
    return bool(t) and t[-1] in _TERMINAL_END_CHARS


def _is_cjk_char(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"


def _acro_paragraph_stream(docx_path: Path) -> list[tuple[str, bool]]:
    """返回 [(compact_text, excluded_from_voting), ...]（排除文本框外，表格内或内部含分栏符的段不参与投票）。"""
    import docx
    from docx.oxml.ns import qn

    document = docx.Document(str(docx_path))
    items: list[tuple[str, bool]] = []
    for el in document.element.body.iter(qn("w:p")):
        if any(a.tag == qn("w:txbxContent") for a in el.iterancestors()):
            continue
        in_table = any(a.tag == qn("w:tc") for a in el.iterancestors())
        has_col_br = any(b.get(qn("w:type")) == "column" for b in el.iter(qn("w:br")))
        txt = "".join(t.text or "" for t in el.iter(qn("w:t"))).strip()
        nc = _norm_compact(txt)
        if len(nc) >= 3:
            items.append((nc, bool(in_table or has_col_br)))
    return items


def _match_paragraph(
    nc: str, stream: str, cursor: int, window: int = 900
) -> tuple[int, int, list[tuple[int, int]]] | None:
    """在 stream 中从 cursor 起定位 <w:p>，返回 (起始, 结束, 页内连续匹配字符区间列表)。"""
    lo = cursor
    hi = min(len(stream), cursor + window + len(nc))
    hit = stream.find(nc, lo, hi)
    if hit != -1:
        return hit, hit + len(nc), [(hit, hit + len(nc))]
    anchor_len = min(16, len(nc))
    anchor = nc[:anchor_len]
    pos = lo
    tries = 0
    while tries < 8:
        a_hit = stream.find(anchor, pos, hi)
        if a_hit == -1:
            return None
        tries += 1
        win_end = min(len(stream), a_hit + int(len(nc) * 1.5) + 40)
        cand = stream[a_hit:win_end]
        sm = difflib.SequenceMatcher(None, nc, cand, autojunk=False)
        blocks = [b for b in sm.get_matching_blocks() if b.size >= 2]
        cov = sum(b.size for b in blocks)
        if blocks and cov >= 0.88 * len(nc):
            end = a_hit + blocks[-1].b + blocks[-1].size
            start = a_hit + blocks[0].b
            if end - start <= len(nc) * 1.5 + 25 and end - start >= len(nc) * 0.5:
                intervals = [(a_hit + b.b, a_hit + b.b + b.size) for b in blocks]
                return start, end, intervals
        pos = a_hit + max(1, anchor_len)
    return None


class _Span(NamedTuple):
    gi: int
    l0: int
    l1: int
    off: int
    excl: bool
    st: int
    en: int
    intervals: tuple[tuple[int, int], ...]
    nc: str


def extract_page_pseudo_gt(
    line_groups: Sequence[Sequence[Line]],
    acro_stream: Sequence[tuple[str, bool]],
    g_cursor: int,
) -> tuple[dict[str, Any] | None, int]:
    """在一页的分区域源行 `line_groups` 上对齐 Acrobat 段落并做交叉筛选，返回（GT 记录或 None，新游标）。"""
    s_lines: list[Line] = []
    group_id: list[int] = []
    for gi, grp in enumerate(line_groups):
        for ln in grp:
            s_lines.append(ln)
            group_id.append(gi)
    comp = [_norm_compact(ln.text) for ln in s_lines]
    text = "".join(comp)
    n_lines = len(s_lines)
    if len(text) < 120 or n_lines < 8:
        return None, g_cursor

    pos_to_line: list[int] = []
    line_start: list[int] = []
    acc = 0
    for i, c in enumerate(comp):
        line_start.append(acc)
        pos_to_line.extend([i] * len(c))
        acc += len(c)

    page_matches: list[_Span] = []
    local_cursor = 0
    skipped_g = 0
    gi = g_cursor
    last_g_matched = g_cursor - 1
    while gi < len(acro_stream) and skipped_g < 120 and gi < g_cursor + 400:
        nc, excl = acro_stream[gi]
        m = _match_paragraph(nc, text, local_cursor, window=700)
        if m is not None:
            st, en, intervals = m
            if st - local_cursor > 1400:
                break
            l0 = pos_to_line[st]
            l1 = pos_to_line[min(en - 1, len(pos_to_line) - 1)]
            start_off = st - line_start[l0]
            page_matches.append(_Span(gi, l0, l1, start_off, excl, st, en, tuple(intervals), nc))
            local_cursor = en
            last_g_matched = gi
            skipped_g = 0
        else:
            skipped_g += 1
        gi += 1
    next_cursor = last_g_matched + 1 if last_g_matched >= g_cursor else g_cursor
    if not page_matches:
        return None, next_cursor

    # 非重叠单调行跨度过滤：去掉跨页衔接或重复短语造成的局部行跨度冲突。
    clean: list[_Span] = []
    last_line_end = -1
    for pm in page_matches:
        if pm.l1 < pm.l0 or (pm.l0 <= last_line_end and pm.l1 > pm.l0):
            continue
        last_line_end = pm.l1
        clean.append(pm)

    baselines_sizes = [_line_baseline_size(ln) for ln in s_lines]
    # 典型行距：同区域内相邻正基线差的稳健中位数（剔除跨栏/跨段跳距）。
    deltas = []
    for k in range(n_lines - 1):
        if group_id[k] == group_id[k + 1]:
            d = baselines_sizes[k + 1][0] - baselines_sizes[k][0]
            if 0 < d < 2.5 * max(4.0, baselines_sizes[k][1]):
                deltas.append(d)
    pitch = float(median(deltas)) if deltas else 14.0

    # 各区域 25% 分位左边界与 85% 分位右边界，用于识别满宽行与非首行缩进正文续行（GT 碎片拼接判据）。
    group_left: dict[int, float] = {}
    group_right: dict[int, float] = {}
    for g in range(len(line_groups)):
        x0s = sorted(
            bx.x0 for k in range(n_lines) if group_id[k] == g and (bx := s_lines[k].box) is not None
        )
        x1s = sorted(
            bx.x1 for k in range(n_lines) if group_id[k] == g and (bx := s_lines[k].box) is not None
        )
        if x0s and x1s:
            group_left[g] = x0s[max(0, len(x0s) // 4)]
            group_right[g] = x1s[min(len(x1s) - 1, int(len(x1s) * 0.85))]

    # 交叉筛选 C1（纯 <w:p> 文本与物理衔接判据，不看模型预测）：
    # Acrobat 偶把同一满宽段落从句中/词中劈成相邻两个 <w:p>（前段 >=12 字且不以终止标点结尾）。
    # 满足「后段小写字母起/非缩进汉字起」，或满足更严物理条件（前后行直接相邻 + 前段末行满宽 +
    # 后段首行无缩进且非编号列表标记，兼容后段以大写字母/数字/左括号起）时合并为一个逻辑 GT 段。
    merged_units: list[_Span] = []
    for s in clean:
        nc = s.nc
        if merged_units and not s.excl and not merged_units[-1].excl:
            last = merged_units[-1]
            non_term = len(last.nc) >= 12 and not _ends_with_terminal_punct(last.nc)
            next_first = nc[0]
            box_l0 = s_lines[s.l0].box
            box_prev_last = s_lines[last.l1].box
            gid_last = group_id[s.l0]
            next_indent = (
                (box_l0.x0 - group_left.get(gid_last, box_l0.x0)) if box_l0 is not None else 0.0
            )
            indent_thr = max(5.0, baselines_sizes[s.l0][1] * 0.6)
            tight_cont = ("a" <= next_first <= "z") or (
                _is_cjk_char(next_first) and next_indent <= indent_thr
            )
            prev_full_width = (
                box_prev_last is not None
                and gid_last in group_right
                and group_right[gid_last] - box_prev_last.x1
                <= max(6.0, baselines_sizes[last.l1][1] * 0.8)
            )
            not_marker = not (_BRACKET_ITEM_START_RE.match(nc) or next_first in "•·▪◦")
            wide_cont = (
                s.l0 == last.l1 + 1
                and next_indent <= indent_thr
                and prev_full_width
                and not_marker
                and (next_first.isalnum() or _is_cjk_char(next_first) or next_first in "（([\"'“")
            )
            if (
                non_term
                and (tight_cont or wide_cont)
                and s.st - last.en <= 30
                and 0 <= s.l0 - last.l1 <= 2
            ):
                merged_units[-1] = _Span(
                    last.gi,
                    last.l0,
                    max(last.l1, s.l1),
                    last.off,
                    False,
                    last.st,
                    s.en,
                    last.intervals + s.intervals,
                    last.nc + s.nc,
                )
                continue
        merged_units.append(s)

    # 字符级真实匹配覆盖：防止模糊匹配跳过表格/标题后把中间未匹配文本整段标成 nobreak。
    char_cov = bytearray(len(text))
    char_excl = bytearray(len(text))
    for s in merged_units:
        buf = char_excl if s.excl else char_cov
        for ia, ib in s.intervals:
            buf[ia:ib] = b"\x01" * max(0, ib - ia)

    line_text_cov: list[bool] = []
    line_table_cov: list[bool] = []
    for k in range(n_lines):
        c_lo, c_hi = line_start[k], line_start[k] + len(comp[k])
        n_ch = max(1, c_hi - c_lo)
        line_text_cov.append(c_hi > c_lo and sum(char_cov[c_lo:c_hi]) * 2 >= n_ch)
        line_table_cov.append(c_hi > c_lo and sum(char_excl[c_lo:c_hi]) * 2 >= n_ch)

    break_votes: set[int] = set()
    nobreak_votes: set[int] = set()
    internal_item_conflicts: set[int] = set()

    for s in merged_units:
        if s.excl:
            continue
        for k in range(s.l0, s.l1):
            p = line_start[k + 1]
            # 边界两侧相邻字符均被连续匹配（中间无模糊匹配跳过的文本）才投段内不切票。
            if p <= 0 or not (char_cov[p - 1] and char_cov[p]):
                continue
            nobreak_votes.add(k)
            # 交叉筛选 C2：<w:p> 内部若出现「前一行句末结束 + 下一行显式 [n] 编号起行」，
            # 说明 Acrobat 把多条独立编号项（脚注/参考文献）并成了一个段落，此 nobreak 标签不可靠，标为不评分。
            if _LINE_SENT_END_RE.search(s_lines[k].text or "") and _BRACKET_ITEM_START_RE.match(
                s_lines[k + 1].text or ""
            ):
                internal_item_conflicts.add(k)
        max_start_off = max(2, int(0.08 * len(comp[s.l0])))
        if s.l0 > 0 and s.off <= max_start_off:
            break_votes.add(s.l0 - 1)

    conflict = break_votes & nobreak_votes
    valid: list[int] = []
    for k in range(n_lines - 1):
        if (
            group_id[k] != group_id[k + 1]
            or k in conflict
            or k in internal_item_conflicts
            or (k not in break_votes and k not in nobreak_votes)
            or not (line_text_cov[k] and line_text_cov[k + 1])
            or line_table_cov[k]
            or line_table_cov[k + 1]
            or (len(comp[k]) <= 5 and bool(_NUMERIC_LABEL_RE.match(comp[k])))
            or (len(comp[k + 1]) <= 5 and bool(_NUMERIC_LABEL_RE.match(comp[k + 1])))
        ):
            continue
        b_gap = baselines_sizes[k + 1][0] - baselines_sizes[k][0]
        # 必须是同一区域内正常的物理纵向相邻行（排除跨栏拼接与版面跳行）。
        if not (0 < b_gap <= 2.6 * pitch):
            continue
        valid.append(k)

    valid_set = set(valid)
    gt_breaks = sorted(k for k in valid if k in break_votes)
    non_breaks = sorted(k for k in valid if k in nobreak_votes)
    assert not (set(gt_breaks) & set(non_breaks))

    total_chars = max(1, sum(len(c) for c in comp))
    cover_ratio = sum(len(comp[k]) for k in range(n_lines) if line_text_cov[k]) / total_chars
    # 页面级交叉筛选：覆盖充分、两类样本充足。
    if len(valid) < 6 or len(gt_breaks) < 2 or len(non_breaks) < 3 or cover_ratio < 0.6:
        return None, next_cursor

    return (
        {
            "fingerprints": [_line_fingerprint(ln) for ln in s_lines],
            "region_sizes": [len(g) for g in line_groups],
            "n_lines": n_lines,
            "gt_breaks": gt_breaks,
            "non_breaks": non_breaks,
            "valid": sorted(valid_set),
            "cover_ratio": round(cover_ratio, 4),
            "n_gt_breaks": len(gt_breaks),
            "n_non_breaks": len(non_breaks),
        },
        next_cursor,
    )


def _rebuild_groups_from_layout(layout: Any) -> tuple[list[list[Line]], list[Line]]:
    groups = [
        list(reg.lines) for reg in layout.regions if reg.type in EVAL_REGION_TYPES and reg.lines
    ]
    flat = [ln for g in groups for ln in g]
    return groups, flat


def load_gt_groups(
    rec: dict[str, Any], pdf_cache: dict[str, Any]
) -> tuple[list[list[Line]], list[Line], Any]:
    """按页与指纹把 GT 记录还原为 P1-04 的真实区域行分组（校验指纹与区域行数完全吻合）。"""
    pdf_path = rec["pdf_path"]
    if pdf_path not in pdf_cache:
        pdf_cache[pdf_path] = load_pymupdf().open(pdf_path)
    pdf = pdf_cache[pdf_path]
    groups, layout = _page_eval_groups(pdf[rec["page_index"]], rec["page_index"])
    _, flat = _rebuild_groups_from_layout(layout)
    fps = [_line_fingerprint(ln) for ln in flat]
    if fps != rec["fingerprints"] or [len(g) for g in groups] != rec["region_sizes"]:
        raise ValueError(
            f"GT 还原与 P1-04 区域行不一致：{rec['file_name']}#p{rec['page_index'] + 1}"
        )
    return groups, flat, layout


def build_pseudo_gt_dataset(
    *,
    max_pages_per_file: int = DEFAULT_MAX_PAGES_PER_FILE,
    max_pages: int = DEFAULT_MAX_GT_PAGES,
    per_file_cap: int = DEFAULT_PER_FILE_CAP,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    pymupdf = load_pymupdf()
    rows = [
        json.loads(s) for s in AUDIT_JSONL.read_text(encoding="utf-8").splitlines() if s.strip()
    ]

    # 切片文件名（去掉可能的“公开-”前缀）映射到审计行，用于标记哪些 GT 页属于 14 份切片页区间。
    slice_pages_by_stem: dict[str, set[int]] = defaultdict(set)
    for fname, start, end in SLICES:
        stem = fname.removesuffix(".pdf")
        for p in range(start, end + 1):
            slice_pages_by_stem[stem].add(p - 1)  # 0-based

    candidates: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda r: str(r.get("name", ""))):
        idx = str(row.get("idx") or "")
        name = str(row.get("name") or "")
        text_chars = int((row.get("source") or {}).get("text_chars") or 0)
        acro_docx = ACRO_DIR / f"{idx}.docx"
        pdf_path = LOCAL_TEST_DIR / name
        if (
            not name.lower().endswith(".pdf")
            or text_chars < 2000
            or not acro_docx.exists()
            or not pdf_path.exists()
        ):
            continue
        stem = name.removesuffix(".pdf")
        plain_stem = stem.removeprefix("公开-")
        slice_target = slice_pages_by_stem.get(stem) or slice_pages_by_stem.get(plain_stem) or set()
        acro_stream = _acro_paragraph_stream(acro_docx)
        pdf = pymupdf.open(str(pdf_path))
        g_cursor = 0
        try:
            n_check = min(len(pdf), max_pages_per_file)
            for pno in range(n_check):
                page_obj = pdf[pno]
                groups, _ = _page_eval_groups(page_obj, pno)
                flat = [ln for g in groups for ln in g]
                if sum(len(_norm_compact(ln.text)) for ln in flat) < 120:
                    continue
                rec, next_cursor = extract_page_pseudo_gt(groups, acro_stream, g_cursor)
                g_cursor = next_cursor
                if rec is not None:
                    rec.update(
                        {
                            "idx": idx,
                            "file_name": name,
                            "pdf_path": str(pdf_path),
                            "page_index": pno,
                            "is_slice_page": pno in slice_target,
                        }
                    )
                    candidates.append(rec)
        finally:
            pdf.close()

    # 分层均衡抽样：每个文件最多 per_file_cap 页（切片区间页最多优先 2 页），固定随机种子可复现。
    rng = random.Random(seed)
    by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in candidates:
        by_file[c["idx"]].append(c)
    selected: list[dict[str, Any]] = []
    for idx in sorted(by_file):
        pool = sorted(by_file[idx], key=lambda r: r["page_index"])
        slice_pool = [p for p in pool if p["is_slice_page"]]
        normal_pool = [p for p in pool if not p["is_slice_page"]]
        rng.shuffle(normal_pool)
        chosen = slice_pool[:2] + normal_pool[: max(0, per_file_cap - min(2, len(slice_pool)))]
        chosen.sort(key=lambda r: r["page_index"])
        selected.extend(chosen[:per_file_cap])
    rng.shuffle(selected)
    selected = selected[:max_pages]
    selected.sort(key=lambda r: (r["file_name"], r["page_index"]))

    # 按文件粒度确定性划分 dev（约 2/3 文件）与 heldout（约 1/3 文件），避免同文档跨子集泄漏。
    for rec in selected:
        h = int(hashlib.md5(rec["file_name"].encode("utf-8")).hexdigest()[:8], 16)
        rec["split"] = "heldout" if h % 3 == 0 else "dev"

    return {
        "seed": seed,
        "metric": "boundary paragraph F1 on cross-filtered within-region non-table vertical adjacencies of P1-04 Region.lines (BODY/LIST)",
        "gt_source": "Acrobat exported DOCX non-textbox paragraphs aligned to P1-04 Region.lines via global monotonic cursor + char-contiguous matched blocks; excludes table/internal-column-break paragraphs; merges non-terminal broken paragraph fragments; unscores internal [n] item conflicts and numeric label boundaries",
        "count_pages": len(selected),
        "count_files": len({r["file_name"] for r in selected}),
        "count_slice_pages": sum(1 for r in selected if r["is_slice_page"]),
        "count_slice_files": len({r["file_name"] for r in selected if r["is_slice_page"]}),
        "counts_by_split": {
            "dev": sum(1 for r in selected if r["split"] == "dev"),
            "heldout": sum(1 for r in selected if r["split"] == "heldout"),
        },
        "pages": selected,
    }


def _legacy_group_breaks(lines: Sequence[Line]) -> set[int]:
    """把现有生产 `flow_match._group_lines` 规则适配到区域行序列，作为对照基线。"""
    legacy_dicts = []
    for ln in lines:
        box = ln.box
        if box is None:
            continue
        sizes = [ch.size for ch in ln.chars if ch.size and ch.size > 0 and not ch.text.isspace()]
        size = sorted(sizes)[len(sizes) // 2] if sizes else box.height
        origins = [ch.origin[1] for ch in ln.chars]
        by = sorted(origins)[len(origins) // 2] if origins else box.y1
        legacy_dicts.append(
            {
                "x": box.x0,
                "by": by,
                "size": float(size),
                "raw": {"bbox": [box.x0, box.y0, box.x1, box.y1]},
            }
        )
    groups = legacy_group_lines(legacy_dicts)
    non_empty_indices = [i for i, ln in enumerate(lines) if ln.box is not None and ln.text.strip()]
    breaks: set[int] = set()
    pos = 0
    for g in groups[:-1]:
        pos += len(g)
        if 0 < pos < len(non_empty_indices):
            breaks.add(non_empty_indices[pos - 1])
    return breaks


def _group_end_breaks(groups_idx: Sequence[Sequence[int]]) -> set[int]:
    breaks: set[int] = set()
    for g in groups_idx[:-1]:
        if g:
            breaks.add(max(g))
    return breaks


def _region_role(region_type: RegionType) -> ParagraphRole:
    return ParagraphRole.LIST_ITEM if region_type is RegionType.LIST else ParagraphRole.BODY


def _render_gt_overlays(
    records: Sequence[dict[str, Any]], out_dir: Path, gt_indices: Sequence[int] | None = None
) -> list[dict[str, Any]]:
    import pymupdf as fitz
    from PIL import Image, ImageDraw

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    pdf_cache: dict[str, Any] = {}
    palette = [
        (220, 38, 38),
        (37, 99, 235),
        (22, 163, 74),
        (147, 51, 234),
        (234, 88, 12),
        (13, 148, 136),
        (190, 24, 93),
        (79, 70, 229),
    ]
    for pos, rec in enumerate(records):
        _, flat, _ = load_gt_groups(rec, pdf_cache)
        pdf = fitz.open(rec["pdf_path"])
        try:
            page = pdf[rec["page_index"]]
            pix = page.get_pixmap(dpi=130, alpha=False)
            img_path = out_dir / f"gt_{pos:03d}_p{rec['page_index'] + 1}.png"
            pix.save(str(img_path))
        finally:
            pdf.close()

        img = Image.open(img_path).convert("RGB")
        draw = ImageDraw.Draw(img)
        scale = 130 / 72.0
        gt_set = set(rec["gt_breaks"])
        valid_set = set(rec["valid"])
        groups: list[list[int]] = []
        cur: list[int] = []
        for i in range(len(flat)):
            cur.append(i)
            if i in gt_set or i == len(flat) - 1:
                groups.append(cur)
                cur = []
        for gi, g in enumerate(groups):
            b_first = flat[g[0]].box
            b_last = flat[g[-1]].box
            if b_first is None or b_last is None:
                continue
            color = palette[gi % len(palette)]
            y0, y1 = b_first.y0 * scale, b_last.y1 * scale
            x_line = max(14.0, b_first.x0 * scale - 26.0)
            draw.line([(x_line, y0), (x_line, y1)], fill=color, width=4)
            draw.line([(x_line, y0), (x_line + 10, y0)], fill=color, width=3)
            draw.line([(x_line, y1), (x_line + 12, y1)], fill=(220, 38, 38), width=3)
            draw.text((max(2.0, x_line - 14), y0), str(gi % 100), fill=color)
        for v in range(len(flat) - 1):
            if v not in valid_set:
                b = flat[v].box
                if b is None:
                    continue
                y = b.y1 * scale
                x = max(4.0, b.x0 * scale - 4.0)
                draw.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(160, 160, 160))
        img.save(img_path)
        orig_idx = gt_indices[pos] if gt_indices is not None else pos
        manifest.append(
            {
                "audit_pos": pos,
                "gt_index": orig_idx,
                "image": img_path.name,
                "file_name": rec["file_name"],
                "page_index": rec["page_index"],
                "n_lines": len(flat),
                "gt_breaks": rec["gt_breaks"],
                "non_breaks": rec["non_breaks"],
                "valid": rec["valid"],
                "line_texts": [ln.text for ln in flat],
            }
        )
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def _write_paragraphs_docx(paragraphs: Sequence[Any], docx_path: Path) -> dict[str, Any]:
    """把段落 `Paragraph` 写入真实 `.docx`，重新打开统计带 `<w:br>` 的正文段落占比。"""
    import docx
    from docx.oxml.ns import qn

    document = docx.Document()
    for p in paragraphs:
        dp = document.add_paragraph()
        if p.align is not None and p.align.value != "unknown":
            from docx.enum.text import WD_ALIGN_PARAGRAPH

            amap = {
                "left": WD_ALIGN_PARAGRAPH.LEFT,
                "center": WD_ALIGN_PARAGRAPH.CENTER,
                "right": WD_ALIGN_PARAGRAPH.RIGHT,
                "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
            }
            if p.align.value in amap:
                dp.alignment = amap[p.align.value]
        for run in p.runs:
            r = dp.add_run(run.text)
            if run.bold:
                r.bold = True
            if run.italic:
                r.italic = True
            if run.size:
                from docx.shared import Pt

                r.font.size = Pt(float(run.size))
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(docx_path))

    reopened = docx.Document(str(docx_path))
    total_body_p = 0
    with_br_p = 0
    for el in reopened.element.body.iter(qn("w:p")):
        txt = "".join(t.text or "" for t in el.iter(qn("w:t")))
        if not txt.strip():
            continue
        total_body_p += 1
        brs = [b for b in el.iter(qn("w:br")) if b.get(qn("w:type")) in (None, "textWrapping")]
        if brs:
            with_br_p += 1
    ratio = with_br_p / total_body_p if total_body_p else 0.0
    return {
        "docx_path": str(docx_path),
        "body_paragraphs": total_body_p,
        "body_paragraphs_with_forced_break": with_br_p,
        "forced_break_ratio": round(ratio, 6),
        "pass_lt_010": ratio < 0.10,
    }


def evaluate_gt_dataset(
    gt_data: dict[str, Any],
    *,
    docx_out: Path,
    audit_labels_path: Path | None = None,
) -> dict[str, Any]:
    pdf_cache: dict[str, Any] = {}
    pages = gt_data["pages"]
    model_names = ("ours_region", "ours_page", "legacy_region", "line_per_para")
    scopes = ("all", "dev", "heldout", "slice")
    acc: dict[str, dict[str, dict[str, int]]] = {
        s: {m: defaultdict(int) for m in model_names} for s in scopes
    }
    all_body_paras: list[Any] = []
    newlines_in_paras = 0
    compact_src_chars = 0
    compact_pred_chars = 0

    for rec in pages:
        groups, flat, layout = load_gt_groups(rec, pdf_cache)
        valid = set(rec["valid"])
        gt_b = set(rec["gt_breaks"])
        region_types = [
            reg.type for reg in layout.regions if reg.type in EVAL_REGION_TYPES and reg.lines
        ]

        # 1) 区域内分组（P1-05 规则直接作用于每个 Region.lines）。
        ours_region_b: set[int] = set()
        leg_region_b: set[int] = set()
        offset = 0
        paras_this_page: list[Any] = []
        for grp, rtype in zip(groups, region_types, strict=True):
            role = _region_role(rtype)
            gs = group_line_indices(grp, role=role)
            for g in gs:
                paras_this_page.append(
                    lines_to_paragraph([grp[i] for i in g], page=rec["page_index"], role=role)
                )
            # 组边界映射到 flat 全局相邻下标（只保留组内相邻位置）
            for g in gs[:-1]:
                if g:
                    ours_region_b.add(offset + max(g))
            leg_b_local = _legacy_group_breaks(grp)
            for lb in leg_b_local:
                leg_region_b.add(offset + lb)
            offset += len(grp)

        # 2) 整页 merge_page_paragraphs 输出（含跨 BODY 区域续接）映射回相邻源行对。
        merged = merge_page_paragraphs(layout, merge_cross_region=True)
        line_to_block: dict[int, int] = {}
        blk_no = 0
        for reg in merged.regions:
            if isinstance(reg.block, Paragraph):
                for ln in reg.lines:
                    line_to_block[id(ln)] = blk_no
                blk_no += 1
        ours_page_b: set[int] = set()
        for k in range(len(flat) - 1):
            id0, id1 = id(flat[k]), id(flat[k + 1])
            if (
                id0 not in line_to_block
                or id1 not in line_to_block
                or line_to_block[id0] != line_to_block[id1]
            ):
                ours_page_b.add(k)

        # 3) 每行一段（现行源行锁定锁行的段落效果基线）
        line_b = set(range(len(flat) - 1))

        targets = ["all", rec["split"]]
        if rec.get("is_slice_page"):
            targets.append("slice")
        preds_map = {
            "ours_region": ours_region_b,
            "ours_page": ours_page_b,
            "legacy_region": leg_region_b,
            "line_per_para": line_b,
        }
        for t in targets:
            for mname, pb in preds_map.items():
                m = paragraph_f1(pb, gt_b, valid)
                d = acc[t][mname]
                d["tp"] += m["tp"]
                d["fp"] += m["fp"]
                d["fn"] += m["fn"]

        for p in paras_this_page:
            all_body_paras.append(p)
            if "\n" in p.text or "\r" in p.text:
                newlines_in_paras += 1
        src_c = "".join(ch for ln in flat for ch in ln.text if not ch.isspace() and ch != "\u00ad")
        pred_c = "".join(
            ch for p in paras_this_page for ch in p.text if not ch.isspace() and ch != "\u00ad"
        )
        compact_src_chars += len(src_c)
        compact_pred_chars += len(pred_c)

    summary: dict[str, Any] = {}
    for s in scopes:
        summary[s] = {}
        for mname in model_names:
            d = acc[s][mname]
            tp, fp, fn = d["tp"], d["fp"], d["fn"]
            prec = tp / (tp + fp) if (tp + fp) else 0.0
            rec_v = tp / (tp + fn) if (tp + fn) else 0.0
            f1 = 2 * prec * rec_v / (prec + rec_v) if (prec + rec_v) else 0.0
            summary[s][mname] = {
                "precision": round(prec, 4),
                "recall": round(rec_v, 4),
                "f1": round(f1, 4),
                "tp": tp,
                "fp": fp,
                "fn": fn,
            }

    docx_check = _write_paragraphs_docx(all_body_paras, docx_out)
    result: dict[str, Any] = {
        "gt_pages": len(pages),
        "gt_files": len({r["file_name"] for r in pages}),
        "gt_slice_pages": sum(1 for r in pages if r.get("is_slice_page")),
        "gt_slice_files": len({r["file_name"] for r in pages if r.get("is_slice_page")}),
        "split_counts": gt_data.get("counts_by_split"),
        "scope_definition": {
            "ours_region": "primary: group_line_indices on each P1-04 BODY/LIST Region.lines",
            "ours_page": "secondary: merge_page_paragraphs(layout, merge_cross_region=True) paragraph assignment on the same valid within-region adjacencies",
            "valid": "cross-filtered vertical adjacencies within same P1-04 region, non-table, non-conflict",
        },
        "metrics": summary,
        "pass_f1_090_all": summary["all"]["ours_region"]["f1"] >= 0.90,
        "pass_f1_090_heldout": summary["heldout"]["ours_region"]["f1"] >= 0.90,
        "paragraph_text_newline_count": newlines_in_paras,
        "compact_char_ratio_vs_source": round(compact_pred_chars / max(1, compact_src_chars), 4),
        "docx_forced_break_check": docx_check,
    }

    if audit_labels_path and audit_labels_path.exists():
        labels = json.loads(audit_labels_path.read_text(encoding="utf-8"))
        items = labels["items"] if isinstance(labels, dict) and "items" in labels else labels
        n = len(items)
        page_ok = sum(1 for x in items if x.get("page_ok"))
        audit_block: dict[str, Any] = {
            "checked_pages": n,
            "total_gt_pages": len(pages),
            "audit_fraction": round(n / max(1, len(pages)), 4),
            "page_ok": page_ok,
            "page_ok_ratio": round(page_ok / n, 4) if n else 0.0,
            "note": labels.get("note", "AI 看图抽检（非用户亲核）")
            if isinstance(labels, dict)
            else "AI 看图抽检（非用户亲核）",
        }
        if isinstance(labels, dict):
            full_clean = sum(1 for x in items if x.get("full_span_clean"))
            audit_block["full_span_clean"] = full_clean
            audit_block["full_span_clean_ratio"] = round(full_clean / n, 4) if n else 0.0
            if isinstance(labels.get("summary"), dict):
                audit_block["label_summary"] = labels["summary"]
        result["ai_visual_audit"] = audit_block
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P1-05 段落切分伪真值与 Word 强换行评测")
    parser.add_argument("--build-gt", action="store_true")
    parser.add_argument("--gt-out", type=Path)
    parser.add_argument("--gt-in", type=Path)
    parser.add_argument("--render-dir", type=Path)
    parser.add_argument("--audit-render-count", type=int, default=DEFAULT_AUDIT_RENDER_COUNT)
    parser.add_argument("--eval", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--docx-out", type=Path)
    parser.add_argument("--audit-labels", type=Path)
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_GT_PAGES)
    parser.add_argument("--per-file-cap", type=int, default=DEFAULT_PER_FILE_CAP)
    parser.add_argument("--max-pages-per-file", type=int, default=DEFAULT_MAX_PAGES_PER_FILE)
    args = parser.parse_args(argv)

    gt_data = None
    if args.build_gt:
        gt_data = build_pseudo_gt_dataset(
            max_pages_per_file=args.max_pages_per_file,
            max_pages=args.max_pages,
            per_file_cap=args.per_file_cap,
        )
        print(
            f"GT 页面 {gt_data['count_pages']}（{gt_data['count_files']} 份文件，其中切片页 {gt_data['count_slice_pages']}，"
            f"覆盖切片 {gt_data['count_slice_files']} 份），划分 {gt_data['counts_by_split']}"
        )
        if args.gt_out:
            args.gt_out.parent.mkdir(parents=True, exist_ok=True)
            args.gt_out.write_text(
                json.dumps(gt_data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    if args.gt_in:
        gt_data = json.loads(args.gt_in.read_text(encoding="utf-8"))
    if args.render_dir and gt_data:
        pages = gt_data["pages"]
        rng = random.Random(gt_data.get("seed", DEFAULT_SEED))
        indices = sorted(rng.sample(range(len(pages)), min(args.audit_render_count, len(pages))))
        subset = [pages[i] for i in indices]
        manifest = _render_gt_overlays(subset, args.render_dir, gt_indices=indices)
        (args.render_dir / "audit_selection.json").write_text(
            json.dumps(
                {"gt_indices": indices, "count": len(indices)}, ensure_ascii=False, indent=2
            ),
            encoding="utf-8",
        )
        print(f"已渲染 {len(manifest)} 张伪真值抽检叠加图到 {args.render_dir}")
        for m in manifest:
            print(
                f"  audit_pos={m['audit_pos']} gt_index={m['gt_index']} {m['image']} {m['file_name']}#p{m['page_index'] + 1}"
            )

    if args.eval:
        assert gt_data is not None
        assert args.docx_out is not None
        result = evaluate_gt_dataset(
            gt_data, docx_out=args.docx_out, audit_labels_path=args.audit_labels
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
