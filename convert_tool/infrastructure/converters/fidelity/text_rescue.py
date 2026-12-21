"""兜底 pass：把源 PDF 里有、产物里没有的文字补回正文。

为什么需要：pdf2docx 的版面分析是**有损**的——它会把图注、公式标签、跨界段落整段判成
「图形的一部分」而只留一张图，也会在密集双栏里丢掉判定重叠的行。`docs/baselines`
的实测里，英文 arXiv 论文的字符召回只有 0.90（中文报告 0.99+），丢的正是这些段。
字丢了但没人报错，是保真工具最不可接受的失败方式。

判定口径（保守优先，宁可少补也不要重复）：

1. 源页每行取「正文实义字符」（字母/数字/中日韩），按 12-gram 在产物里查；
2. 一行的 12-gram 命中率 **≥ 0.7 视为已在产物里**，**≤ 0.3 视为整行缺失**，
   中间区间（改写、公式符号折损）一律跳过——判不准就不要动；
3. 连续缺失行合段，段内实义字符少于 `MIN_RUN_CHARS` 不补（页码、图注零碎符号）；
4. 插入位置按上下文锚定：找前一行在产物里所在的段落插入其后，找不到就找后一行插入其前；
5. 新段落的段落属性与首 run 的字体属性复制自锚点段落，版面观感与原正文一致。

适用范围：只在 pdf2docx 正文引擎上跑；固定版式/表单引擎用文本框落版，补段落会破坏坐标。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from ..docx_session import DocxTarget

from ..source_cache import active_cache_for

NGRAM = 12
PRESENT_RATIO = 0.7
ABSENT_RATIO = 0.3
MIN_RUN_CHARS = 40
ANCHOR_CHARS = 24
# 重复副本补齐：只认 16–60 字符的整行（短的是标签，长的是大段正文），
# 同句最多补 3 份——再多说明判定口径出了问题，宁可少补也不要堆重复。
DUP_MIN_KEY = 16
DUP_MAX_KEY = 60
DUP_MAX_COPIES = 3
_CONTENT = re.compile(r"[0-9A-Za-z\u4e00-\u9fff]")
_TABLE_NOTE_MARK = re.compile(
    r"^\s*(?:注|备注|资料来源|数据来源|来源|note|source)\s*[:：]?", re.IGNORECASE
)


class _SourceLine(str):
    """携带源坐标/字号的文本行；字符串行为保持不变，便于复用归一化逻辑。"""

    x0: float
    y0: float
    y1: float
    size: float

    def __new__(
        cls,
        text: str,
        *,
        x0: float = 0.0,
        y0: float = 0.0,
        y1: float = 0.0,
        size: float = 0.0,
    ) -> _SourceLine:
        instance = str.__new__(cls, text)
        instance.x0 = x0
        instance.y0 = y0
        instance.y1 = y1
        instance.size = size
        return instance


def rescue_missing_text(
    document: DocxTarget,
    source_pdf: Path,
    *,
    max_pages: int = 2000,
) -> int:
    """把源 PDF 有、DOCX 没有的文字按阅读顺序插回。返回插入的段数。"""
    from ..docx_session import commit_docx, load_docx

    target, owned = load_docx(document)
    try:
        changed = _rescue(target, Path(source_pdf), max_pages=max_pages)
    finally:
        if owned:
            commit_docx(target, document, owned=owned)
    return changed


def _body_paragraphs(document: Any) -> list[Any]:
    """正文与表格单元格里的全部段落（按文档顺序）。

    python-docx 的 ``document.paragraphs`` 只包含正文顶层段落，**不含表格单元格里的
    段落**。专利扉页/发票等文档的大量正文（摘要、抬头）在表格中，若只索引顶层段落，
    兜底会把表格里已有的文字误判为缺失，再在别处补一遍，造成重复段落。
    """
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    body = document.element.body
    return [Paragraph(element, document._body) for element in body.iter(qn("w:p"))]


def _rescue(document: Any, source_pdf: Path, *, max_pages: int) -> int:
    paragraphs = _body_paragraphs(document)
    if not paragraphs:
        return 0
    index = _ParagraphIndex(paragraphs)
    if not index.grams:
        return 0

    cache = active_cache_for(source_pdf)
    inserted = 0
    if cache is not None:
        pages = [
            _reading_lines_from_blocks(cache.page_dict(number)["blocks"])
            for number in range(min(cache.page_count, max_pages))
        ]
        inserted = _rescue_pages(document, index, pages)
        inserted += _restore_copies(document, index, pages, _band_keys(source_pdf))
        return inserted

    pymupdf = _pymupdf()
    pdf = pymupdf.open(str(source_pdf))
    try:
        pages = [_reading_lines(pdf[number]) for number in range(min(pdf.page_count, max_pages))]
        inserted = _rescue_pages(document, index, pages)
        inserted += _restore_copies(document, index, pages, _band_keys(source_pdf))
    finally:
        pdf.close()
    return inserted


def _rescue_pages(document: Any, index: _ParagraphIndex, pages: list[list[_SourceLine]]) -> int:
    """按源页逐页把产物里缺失的整段文字插回锚点。"""
    inserted = 0
    for lines in pages:
        if not lines:
            continue
        status = [_line_status(index, text) for text in lines]
        for start, stop in _absent_runs(status):
            run = lines[start:stop]
            text = _join(run)
            if len(_content_only(text)) < MIN_RUN_CHARS:
                continue
            anchor = _anchor(index, lines, status, start, stop)
            if anchor is None:
                continue
            paragraph, where, anchor_position = anchor
            anchor_line = lines[anchor_position] if 0 <= anchor_position < len(lines) else None
            _insert(
                document,
                paragraph,
                text,
                where,
                anchor_line=anchor_line,
                incoming_line=run[0],
            )
            index.add(text)
            inserted += 1
    return inserted


def _band_keys(source_pdf: Path) -> set[str]:
    """源 PDF 的重复页眉页脚键——这些行由 page_header pass 负责，不在这里补副本。"""
    from .page_header import repeated_band_keys

    return set(repeated_band_keys(source_pdf))


def _restore_copies(
    document: Any,
    index: _ParagraphIndex,
    pages: Sequence[Sequence[str]],
    skip_keys: set[str],
) -> int:
    """补齐「同一句话在源里出现多次、产物里只剩一次」的那几份。

    为什么单靠上面的整段兜底抓不到：`_line_status` 判的是「这段话在产物里有没有」，
    只要别处有一份同样的文字，12-gram 命中率就是 1.0。可真实文档里同一句话出现在两处
    是常态——题库的题干在正文里讲过一遍、选项块又抄一遍，两段监考流程各自写一遍
    「禁止迟到考生入场」。少一份就是少一份内容，靠命中率永远发现不了。

    判定：取源页每行（16–60 个实义字符，太短是标签、太长是大段正文），按**子串**统计
    它在源里的总次数与产物里的总次数，少几份就补几份，插入位置取该行最后一次出现的
    上下文（前面几份视为已经落进产物）。页眉页脚键不参与——那部分已搬进 Word 页眉区。
    """
    from .page_header import band_key

    spots: dict[str, list[tuple[int, int]]] = {}
    for number, lines in enumerate(pages):
        for position, text in enumerate(lines):
            key = _normalize(text)
            if not DUP_MIN_KEY <= len(key) <= DUP_MAX_KEY:
                continue
            if band_key(text) in skip_keys:
                continue
            spots.setdefault(key, []).append((number, position))
    if not spots:
        return 0

    # 拼文本时不加分隔符：源页里一句话常被行尾折断，产物里则是整段，只有去掉折行
    # 才能按「同一句话出现几次」对齐（评测口径的 `content_only` 也是这么算的）。
    source_text = "".join(_normalize(text) for lines in pages for text in lines)
    product_text = "".join(index.texts)
    added = 0
    for key, where_seen in spots.items():
        need = source_text.count(key) - product_text.count(key)
        if need <= 0:
            continue
        number, position = where_seen[-1]
        anchor = _anchor_for_line(index, pages[number], position)
        if anchor is None:
            continue
        paragraph, side, anchor_position = anchor
        page_lines = pages[number]
        anchor_line = page_lines[anchor_position] if anchor_position is not None else None
        for _ in range(min(need, DUP_MAX_COPIES)):
            _insert(
                document,
                paragraph,
                page_lines[position],
                side,
                anchor_line=anchor_line,
                incoming_line=page_lines[position],
            )
            index.add(pages[number][position])
            added += 1
    return added


def _anchor_for_line(
    index: _ParagraphIndex,
    lines: Sequence[str],
    position: int,
) -> tuple[Any, str, int] | None:
    """给某一行找插入锚点：就近向前找已在产物中的行插其后，其次向后找插其前。"""
    for offset in range(position - 1, max(-1, position - 4), -1):
        if offset < 0:
            break
        needle = _normalize(lines[offset])[-ANCHOR_CHARS:]
        paragraph = index.find(needle, from_end=True)
        if paragraph is not None:
            return paragraph, "after", offset
    for offset in range(position + 1, min(len(lines), position + 4)):
        needle = _normalize(lines[offset])[:ANCHOR_CHARS]
        paragraph = index.find(needle)
        if paragraph is not None:
            return paragraph, "before", offset
    return None


class _ParagraphIndex:
    """产物正文的 n-gram 索引 + 段落级缓存，用于判定「这段文字在不在产物里」。"""

    def __init__(self, paragraphs: Sequence[Any]) -> None:
        self._paragraphs = list(paragraphs)
        self._texts = [_normalize(paragraph.text) for paragraph in self._paragraphs]
        self._inserted: list[str] = []
        self.grams: set[str] = set()
        for text in self._texts:
            self._add_grams(text)

    def _add_grams(self, text: str) -> None:
        if len(text) < NGRAM:
            return
        for start in range(len(text) - NGRAM + 1):
            self.grams.add(text[start : start + NGRAM])

    @property
    def texts(self) -> list[str]:
        """产物全文（含本次补进来的段落），用于统计某句话出现了几次。"""
        return [*self._texts, *self._inserted]

    def add(self, text: str) -> None:
        normalized = _normalize(text)
        self._inserted.append(normalized)
        self._add_grams(normalized)

    def hit_ratio(self, text: str) -> float:
        if len(text) < NGRAM:
            return 1.0
        total = len(text) - NGRAM + 1
        hit = sum(1 for i in range(total) if text[i : i + NGRAM] in self.grams)
        return hit / total

    def find(self, needle: str, *, from_end: bool = False) -> Any:
        """找包含 needle 的段落；`from_end` 用尾部匹配（前一行锚点用）。"""
        if not needle:
            return None
        for paragraph, text in zip(
            reversed(self._paragraphs) if from_end else self._paragraphs,
            reversed(self._texts) if from_end else self._texts,
            strict=True,
        ):
            if not text:
                continue
            if (from_end and text.endswith(needle)) or (not from_end and text.startswith(needle)):
                return paragraph
        for paragraph, text in zip(self._paragraphs, self._texts, strict=True):
            if needle in text:
                return paragraph
        return None


def _anchor(
    index: _ParagraphIndex,
    lines: Sequence[str],
    status: Sequence[str],
    start: int,
    stop: int,
) -> tuple[Any, str, int] | None:
    """缺失段落的插入锚点：优先「前一行所在段落之后」，其次「后一行所在段落之前」。"""
    for position in range(start - 1, -1, -1):
        if status[position] != "present":
            continue
        needle = _normalize(lines[position])[-ANCHOR_CHARS:]
        paragraph = index.find(needle, from_end=True)
        if paragraph is not None:
            return paragraph, "after", position
        break
    for position in range(stop, len(lines)):
        if status[position] != "present":
            continue
        needle = _normalize(lines[position])[:ANCHOR_CHARS]
        paragraph = index.find(needle)
        if paragraph is not None:
            return paragraph, "before", position
        break
    return None


def _insert(
    document: Any,
    anchor: Any,
    text: str,
    where: str,
    *,
    anchor_line: str | None = None,
    incoming_line: str | None = None,
) -> None:
    """在锚点段落前/后插入一段纯文本，样式复制自锚点。"""
    import copy

    from docx.shared import Pt
    from docx.text.paragraph import Paragraph

    element = copy.deepcopy(anchor._p)
    for child in list(element):
        if (
            child.tag.endswith("}r")
            or child.tag.endswith("}hyperlink")
            or child.tag.endswith("}bookmarkStart")
        ):
            element.remove(child)
    paragraph = Paragraph(element, anchor._parent)
    run = paragraph.add_run(text)
    source_run = next((item for item in anchor.runs if item.text.strip()), None)
    if source_run is not None and source_run._r.rPr is not None:
        run._r.insert(0, copy.deepcopy(source_run._r.rPr))

    incoming_size = getattr(incoming_line, "size", 0.0)
    if incoming_size > 0:
        run.font.size = Pt(incoming_size)

    table = None
    if where == "after" and _looks_like_table_note(anchor, anchor_line, incoming_line):
        table = _last_cell_table(anchor)
    if table is not None:
        table.addnext(element)
    elif where == "after":
        anchor._p.addnext(element)
    else:
        anchor._p.addprevious(element)


def _last_cell_table(paragraph: Any) -> Any | None:
    """段落是某张表最后一行最后一个单元格的最后一段时，返回该表 XML 节点。"""
    from docx.oxml.ns import qn

    cell = paragraph._p.getparent()
    if cell is None or cell.tag != qn("w:tc"):
        return None
    row = cell.getparent()
    table = row.getparent() if row is not None else None
    if table is None or table.tag != qn("w:tbl"):
        return None
    rows = table.findall(qn("w:tr"))
    cells = row.findall(qn("w:tc"))
    paragraphs = cell.findall(qn("w:p"))
    if not rows or row is not rows[-1] or not cells or cell is not cells[-1]:
        return None
    if not paragraphs or paragraph._p is not paragraphs[-1]:
        return None
    return table


def _looks_like_table_note(
    anchor: Any,
    anchor_line: str | None,
    incoming_line: str | None,
) -> bool:
    """判断缺失行是否应作为表注放到表外，而不是续写到最后一个单元格。

    保守口径：必须落在末单元格锚点，且满足“明显小字 + 有纵向间隔”或“注/Source 标记
    + 表后间隔”。普通单元格内折行字号相同、行距连续，不会被搬走。
    """
    if _last_cell_table(anchor) is None or incoming_line is None:
        return False
    anchor_size = getattr(anchor_line, "size", 0.0)
    incoming_size = getattr(incoming_line, "size", 0.0)
    gap = getattr(incoming_line, "y0", 0.0) - getattr(anchor_line, "y1", 0.0)
    if anchor_size <= 0 or incoming_size <= 0:
        return False
    separated = gap >= max(5.0, 1.1 * anchor_size)
    smaller_note = incoming_size <= anchor_size - 1.0 and gap >= 0.35 * anchor_size
    marked_note = bool(_TABLE_NOTE_MARK.match(str(incoming_line))) and separated
    return smaller_note or marked_note


def _line_status(index: _ParagraphIndex, text: str) -> str:
    content = _normalize(text)
    if len(content) < NGRAM:
        return "present"  # 太短的行（页码、单字）不参与判定
    ratio = index.hit_ratio(content)
    if ratio >= PRESENT_RATIO:
        return "present"
    if ratio <= ABSENT_RATIO:
        return "absent"
    return "ambiguous"


def _absent_runs(status: Sequence[str]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for position, value in enumerate(status):
        if value == "absent":
            if start is None:
                start = position
        elif start is not None:
            runs.append((start, position))
            start = None
    if start is not None:
        runs.append((start, len(status)))
    return runs


def _reading_lines(page: Any) -> list[_SourceLine]:
    """按页内阅读顺序取行文本（块顺序即 PyMuPDF 的阅读顺序，块内按纵坐标）。"""
    return _reading_lines_from_blocks(page.get_text("dict")["blocks"])


def _reading_lines_from_blocks(blocks: Any) -> list[_SourceLine]:
    """同 :func:`_reading_lines`，但直接吃已解析的文本块（复用缓存时用）。"""
    lines: list[_SourceLine] = []
    for block in blocks:
        if block.get("type") != 0:
            continue
        for line in sorted(block.get("lines", []), key=lambda item: item["bbox"][1]):
            spans = line.get("spans", [])
            text = "".join(span.get("text", "") for span in spans)
            if not _content_only(text):
                continue
            x0, y0, x1, y1 = line.get("bbox", (0.0, 0.0, 0.0, 0.0))
            sizes = [float(span.get("size", 0.0)) for span in spans if span.get("text", "").strip()]
            lines.append(
                _SourceLine(
                    text,
                    x0=float(x0),
                    y0=float(y0),
                    y1=float(y1),
                    size=max(sizes, default=0.0),
                )
            )
    return lines


def _join(lines: Sequence[str]) -> str:
    """行合并：中日韩直接相连，拉丁文之间补空格。"""
    parts = [line.strip() for line in lines if line.strip()]
    if not parts:
        return ""
    joined = parts[0]
    for part in parts[1:]:
        cjk = _is_cjk(joined[-1:]) or _is_cjk(part[:1])
        joined += ("" if cjk else " ") + part
    # 行尾连字符断词：`con-` + `tainer` → `container`
    return re.sub(r"(\w)- (?=\w)", r"\1", joined)


def _is_cjk(char: str) -> bool:
    return bool(char) and "\u2e80" <= char <= "\u9fff"


def _content_only(text: str) -> str:
    return "".join(_CONTENT.findall(text))


def _normalize(text: str) -> str:
    return _content_only(text).lower()


def _pymupdf():
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    return load_pymupdf()
