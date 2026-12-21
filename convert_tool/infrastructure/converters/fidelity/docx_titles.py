"""DOCX 标题居中修复：按字号倍比与行长判定标题并拆分 run 居中。

从 ``docx_layout_fidelity`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from ..docx_session import commit_docx, load_docx

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


# 标题拆分判定：必须相对本段正文字号，否则「大字号公文」会把正文全拆成居中标题。
_TITLE_MIN_PT = 12.0


_TITLE_RATIO = 1.5


_TITLE_MAX_CHARS = 40


def restore_title_center(docx_path: Path | DocumentObject) -> int:
    """把大字号标题从混合段落中拆出并居中，返回拆分数。

    pdf2docx 会把同一 y 行附近的文字合并成一个段落用 tab 分隔——标题「电子发票
    （普通发票）」(20pt) 与发票号/开票日期(9.5pt) 被塞进同一个 ``align=left``
    段落，标题既不居中也不独立。

    判定必须**相对本段正文**而不是绝对字号：卫生标准这类公文的正文本身就是 17–20 pt，
    按「≥15pt 即标题」会把每一行都拆成独立居中段落，实测把 61 页文档撑成 4371 段、
    336 页，且正文全被居中。现在只有同时满足三条才拆：

    1. 该 run 字号 ≥ ``max(_TITLE_MIN_PT, _TITLE_RATIO × 本段正文字号)``；
    2. 该 run 文字不超过 ``_TITLE_MAX_CHARS``（标题短，正文长）；
    3. 段内确实存在更小的正文 run（否则只可能整段是标题）。

    相邻的标题 run 合并成一个段落，避免一个标题被样式切碎后拆成多个空行。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    split = 0
    body = document.element.body
    for paragraph in list(body.findall(f"{_W}p")):
        split += _split_title_runs(paragraph, body)
    if split:
        commit_docx(document, docx_path, owned=owned)
    return split


def _split_title_runs(paragraph, body) -> int:
    """把段落内「明显大于本段正文」的连续 run 拆成独立居中段落；返回拆出的段落数。"""
    runs = paragraph.findall(f"{_W}r")
    if len(runs) < 2:
        return 0
    sizes = [(index, _run_font_size(run), _run_text(run)) for index, run in enumerate(runs)]
    sized = [(size, len(text.strip())) for _, size, text in sizes if size > 0]
    if not sized:
        return 0
    body_size = _weighted_median_size(sized)
    threshold = max(_TITLE_MIN_PT, _TITLE_RATIO * body_size)
    title_indices = [
        index
        for index, size, text in sizes
        if size >= threshold and 2 <= len(text.strip()) <= _TITLE_MAX_CHARS
    ]
    if not title_indices:
        return 0
    if len(title_indices) == len(runs):
        # 整段都是标题字号：只有本段本身很短（就是一条标题）才居中，长段不动。
        text_length = sum(len(text.strip()) for _, _, text in sizes)
        if text_length <= _TITLE_MAX_CHARS:
            _set_alignment(paragraph, "center")
        return 0

    from docx.oxml import OxmlElement

    parent = paragraph.getparent()
    if parent is None:
        return 0
    # 标题应排在原段落之前（PDF 中标题在最上方，发票号/日期在下方右侧）。
    anchor = paragraph
    split_count = 0
    for group in _consecutive_groups(title_indices):
        new_p = OxmlElement("w:p")
        new_pPr = OxmlElement("w:pPr")
        jc = OxmlElement("w:jc")
        jc.set(f"{_W}val", "center")
        new_pPr.append(jc)
        new_p.append(new_pPr)
        for index in group:
            new_p.append(runs[index])
        anchor.addprevious(new_p)
        split_count += 1
    if split_count:
        _remove_leading_tabs(paragraph)
    return split_count


def _consecutive_groups(indices: list[int]) -> list[list[int]]:
    """把 [1,2,5,6,7] 切成 [[1,2],[5,6,7]]。"""
    groups: list[list[int]] = []
    for index in indices:
        if groups and index == groups[-1][-1] + 1:
            groups[-1].append(index)
        else:
            groups.append([index])
    return groups


def _run_text(run) -> str:
    """取 run 的可见文字（``w:t`` 直接子节点）。"""
    text = run.find(f"{_W}t")
    return (text.text or "") if text is not None else ""


def _weighted_median_size(sized: list[tuple[float, int]]) -> float:
    """按字符数加权的字号中位数——正文占比大，标题只有一个 run 时不会被算成正文。"""
    ordered = sorted(sized)
    total = sum(weight for _, weight in ordered) or 1
    running = 0
    for size, weight in ordered:
        running += weight
        if running * 2 >= total:
            return size
    return ordered[-1][0]


def _run_font_size(run) -> float:
    """取 run 的字号（磅）；无显式字号时返回 0。"""
    rPr = run.find(f"{_W}rPr")
    if rPr is None:
        return 0.0
    sz = rPr.find(f"{_W}sz")
    if sz is None:
        return 0.0
    try:
        return int(sz.get(f"{_W}val", "0")) / 2
    except ValueError:
        return 0.0


def _set_alignment(paragraph, value: str) -> None:
    """设置段落对齐方式。"""
    from docx.oxml import OxmlElement

    pPr = paragraph.find(f"{_W}pPr")
    if pPr is None:
        pPr = OxmlElement("w:pPr")
        paragraph.insert(0, pPr)
    jc = pPr.find(f"{_W}jc")
    if jc is None:
        jc = OxmlElement("w:jc")
        pPr.append(jc)
    jc.set(f"{_W}val", value)


def _remove_leading_tabs(paragraph) -> None:
    """删除段落开头的空 run 和 tab run（标题拆出后留下的前导 tab）。"""
    for run in list(paragraph.findall(f"{_W}r")):
        has_text = run.find(f"{_W}t") is not None and (run.find(f"{_W}t").text or "").strip()
        has_tab = run.find(f"{_W}tab") is not None
        if not has_text and has_tab:
            paragraph.remove(run)
        elif has_text or not has_tab:
            break
