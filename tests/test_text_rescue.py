"""文字兜底 pass：源 PDF 有、产物没有的段落要补回来，且不能重复补。

判定口径是保守的（12-gram 命中率 ≤0.3 才算整行缺失），所以这里既锁「该补的补上」，
也锁「该跳过的一律跳过」——多补一段比少补更伤用户信任。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pymupdf = pytest.importorskip("pymupdf")
from docx import Document  # noqa: E402

from convert_tool.infrastructure.converters.fidelity.text_rescue import (  # noqa: E402
    rescue_missing_text,
)

PAGE_TEXT = [
    "The first paragraph explains the pipeline in detail and stays in the output.",
    "This middle paragraph is dropped by the layout engine even though it is real body text worth keeping.",
    "The final paragraph closes the section and also stays in the output as usual.",
]


def _pdf(tmp_path: Path, lines: list[str]) -> Path:
    path = tmp_path / "doc.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    y = 80
    for line in lines:
        font = "china-s" if any("\u4e00" <= char <= "\u9fff" for char in line) else "helv"
        page.insert_text((60, y), line, fontsize=11, fontname=font)
        y += 24
    document.save(str(path))
    document.close()
    return path


def _docx(tmp_path: Path, paragraphs: list[str]) -> Path:
    path = tmp_path / "out.docx"
    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    document.save(str(path))
    return path


def test_missing_paragraph_is_inserted_in_reading_order(tmp_path):
    pdf = _pdf(tmp_path, PAGE_TEXT)
    target = _docx(tmp_path, [PAGE_TEXT[0], PAGE_TEXT[2]])

    assert rescue_missing_text(target, pdf) == 1

    texts = [paragraph.text for paragraph in Document(str(target)).paragraphs if paragraph.text]
    assert len(texts) == 3
    assert texts[1].startswith("This middle paragraph"), texts


def test_present_paragraph_is_not_duplicated(tmp_path):
    pdf = _pdf(tmp_path, PAGE_TEXT)
    target = _docx(tmp_path, PAGE_TEXT)

    assert rescue_missing_text(target, pdf) == 0
    assert [p.text for p in Document(str(target)).paragraphs if p.text] == PAGE_TEXT


def test_short_fragment_is_skipped(tmp_path):
    """页码、图注零碎符号这类短片段不补，避免把噪声灌进正文。"""
    lines = [PAGE_TEXT[0], "42", PAGE_TEXT[2]]
    pdf = _pdf(tmp_path, lines)
    target = _docx(tmp_path, [PAGE_TEXT[0], PAGE_TEXT[2]])

    assert rescue_missing_text(target, pdf) == 0


def test_rewritten_paragraph_is_left_alone(tmp_path):
    """命中率在中间区间（有改写/符号折损）时判不准，一律不动。"""
    rewritten = (
        "This middle paragraph is dropped by the layout engine even though it is"
        " real body text worth keeping."
    )
    pdf = _pdf(tmp_path, PAGE_TEXT)
    target = _docx(tmp_path, [PAGE_TEXT[0], rewritten, PAGE_TEXT[2]])

    assert rescue_missing_text(target, pdf) <= 1
    texts = [p.text for p in Document(str(target)).paragraphs if p.text]
    assert texts.count(rewritten) == 1


def test_inserted_run_has_no_page_break_noise(tmp_path):
    """补回的段落不能把锚点段落的分页符、书签一起复制过来。"""
    pdf = _pdf(tmp_path, PAGE_TEXT)
    target = _docx(tmp_path, [PAGE_TEXT[0], PAGE_TEXT[2]])
    rescue_missing_text(target, pdf)

    document = Document(str(target))
    breaks = sum(
        1 for paragraph in document.paragraphs for run in paragraph.runs if "<w:br" in run._r.xml
    )
    assert breaks == 0


DUPLICATED = "禁止迟到考生入场，迟到十五分钟以上的考生一律不得进入考场"


def test_duplicated_sentence_lost_a_copy_is_restored(tmp_path):
    """同一句话在源里出现两次、产物只剩一次时，要补回一份。

    只靠 12-gram 命中率抓不到这种损失：别处有一份同样的文字，命中率就是 1.0。
    """
    lines = [PAGE_TEXT[0], DUPLICATED, PAGE_TEXT[2], DUPLICATED]
    pdf = _pdf(tmp_path, lines)
    target = _docx(tmp_path, [PAGE_TEXT[0], DUPLICATED, PAGE_TEXT[2]])

    assert rescue_missing_text(target, pdf) == 1
    texts = [p.text for p in Document(str(target)).paragraphs if p.text]
    assert texts.count(DUPLICATED) == 2


def test_balanced_duplicates_are_not_touched(tmp_path):
    lines = [PAGE_TEXT[0], DUPLICATED, PAGE_TEXT[2], DUPLICATED]
    pdf = _pdf(tmp_path, lines)
    target = _docx(tmp_path, [PAGE_TEXT[0], DUPLICATED, PAGE_TEXT[2], DUPLICATED])

    assert rescue_missing_text(target, pdf) == 0
    texts = [p.text for p in Document(str(target)).paragraphs if p.text]
    assert texts.count(DUPLICATED) == 2


def test_text_inside_table_is_not_reinserted(tmp_path):
    """表格单元格里的文字也算已在产物中，不能因为 document.paragraphs 不含表格而补重复。"""
    lines = [PAGE_TEXT[0], DUPLICATED, PAGE_TEXT[2]]
    pdf = _pdf(tmp_path, lines)
    path = tmp_path / "table.docx"
    document = Document()
    document.add_paragraph(PAGE_TEXT[0])
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = DUPLICATED
    document.add_paragraph(PAGE_TEXT[2])
    document.save(str(path))

    assert rescue_missing_text(path, pdf) == 0

    produced = Document(str(path))
    body_text = "\n".join(
        paragraph.text for paragraph in produced.paragraphs if paragraph.text.strip()
    )
    table_text = "\n".join(cell.text for row in produced.tables[0].rows for cell in row.cells)
    assert body_text.count(DUPLICATED) + table_text.count(DUPLICATED) == 1


def _pdf_with_sizes(tmp_path: Path, specs: list[tuple[str, float, float]]) -> Path:
    path = tmp_path / "sized.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for text, y, size in specs:
        font = "china-s" if any("\u4e00" <= char <= "\u9fff" for char in text) else "helv"
        page.insert_text((60, y), text, fontsize=size, fontname=font)
    document.save(str(path))
    document.close()
    return path


def test_small_table_note_is_inserted_after_table_not_inside_cell(tmp_path):
    """表下小字注释不能被续写到最后一个单元格，应作为表后正文段落。"""
    table_line = "本表记录系统转换准确率与结构一致性的详细统计结果"
    note = "注：以上结果来自本地回归样本，复杂跨页表格仍需结合人工抽检确认最终版式效果。"
    pdf = _pdf_with_sizes(tmp_path, [(table_line, 140, 11), (note, 190, 8)])

    path = tmp_path / "table_note.docx"
    document = Document()
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = table_line
    document.save(str(path))

    assert rescue_missing_text(path, pdf) == 1

    produced = Document(str(path))
    body = produced.element.body
    table_element = produced.tables[0]._tbl
    note_paragraph = next(p for p in produced.paragraphs if note[:12] in p.text)
    assert list(body).index(table_element) < list(body).index(note_paragraph._p)
    assert note not in produced.tables[0].cell(0, 0).text
    assert note_paragraph.runs[0].font.size.pt == pytest.approx(8)


def test_same_size_missing_cell_line_stays_anchored_in_table(tmp_path):
    """同字号、无表注标记的缺失行按单元格续行处理，避免把表内文字误搬到表外。"""
    first = "第一行单元格内容用于建立足够长的匹配索引文本"
    second = "第二行单元格内容同样属于这张表的内部数据而不是表外注释段落"
    pdf = _pdf_with_sizes(tmp_path, [(first, 140, 11), (second, 158, 11)])

    path = tmp_path / "cell_line.docx"
    document = Document()
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = first
    document.save(str(path))

    assert rescue_missing_text(path, pdf) == 1

    produced = Document(str(path))
    assert second[:12] in produced.tables[0].cell(0, 0).text
    assert all(second[:12] not in p.text for p in produced.paragraphs)
