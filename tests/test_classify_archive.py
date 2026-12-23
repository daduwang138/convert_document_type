"""智能分类归档：按模板命中数分类并打包 ZIP。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.classify import MANIFEST_NAME, classify
from convert_tool.infrastructure.operations.extraction_ops import classify_archive


def _pdf(path, lines: list[str]) -> Path:
    """中文需用 china-s 字体，默认 helv 不含 CJK 会丢字。"""
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    for index, text in enumerate(lines):
        page.insert_text((60, 60 + index * 24), text, fontsize=11, fontname="china-s")
    document.save(path)
    document.close()
    return path


INVOICE = [
    "发票号码: 11112222",
    "开票日期: 2026年11月01日",
    "价税合计: 1130.00",
    "税额: 130.00",
    "金额: 1000.00",
    "购买方名称: 甲公司",
    "销售方名称: 乙公司",
]
CONTRACT = [
    "合同编号: HT-2026-0012",
    "合同名称: 技术服务合同",
    "甲方（委托方）: 甲公司",
    "乙方（受托方）: 乙公司",
    "签订日期: 2026-11-01",
    "合同金额: 58000.00",
]
RESUME = ["姓名: 张三", "电话 13812345678", "邮箱 zs@example.com", "学历: 硕士", "工作年限: 5年"]


def test_classify_detects_each_template(tmp_path):
    invoice = _pdf(tmp_path / "inv.pdf", INVOICE)
    contract = _pdf(tmp_path / "con.pdf", CONTRACT)
    resume = _pdf(tmp_path / "res.pdf", RESUME)

    assert classify(invoice, 2)[0] == "发票"
    assert classify(contract, 2)[0] == "合同"
    assert classify(resume, 2)[0] == "简历"


def test_classify_marks_unknown_document(tmp_path):
    other = _pdf(tmp_path / "misc.pdf", ["这是一份普通说明文档"])

    category, score, reason = classify(other, 2)

    assert category == "未分类"
    assert score == 0
    assert "低于阈值" in reason


def test_classify_respects_threshold(tmp_path):
    partial = _pdf(tmp_path / "partial.pdf", ["发票号码: 11112222"])

    assert classify(partial, 1)[0] == "发票"  # 阈值 1 时能识别
    assert classify(partial, 3)[0] == "未分类"  # 提高阈值后不再归类


def test_classify_marks_scan_without_text_layer(tmp_path):
    import pymupdf

    scan = tmp_path / "scan.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(scan)
    document.close()

    category, _, reason = classify(scan, 2)

    assert category == "未分类"
    assert "OCR" in reason


def test_archive_groups_files_and_writes_manifest(tmp_path):
    invoice = _pdf(tmp_path / "inv.pdf", INVOICE)
    contract = _pdf(tmp_path / "con.pdf", CONTRACT)
    other = _pdf(tmp_path / "misc.pdf", ["普通文档"])
    out = tmp_path / "classified.zip"

    classify_archive([invoice, contract, other], out, {})

    with zipfile.ZipFile(out) as archive:
        names = archive.namelist()
        assert "发票/inv.pdf" in names
        assert "合同/con.pdf" in names
        assert "未分类/misc.pdf" in names
        manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))

    assert manifest["total"] == 3
    assert manifest["summary"]["发票"] == 1
    assert manifest["summary"]["未分类"] == 1


def test_archive_dedupes_same_name_in_same_category(tmp_path):
    first_dir = tmp_path / "a"
    second_dir = tmp_path / "b"
    first_dir.mkdir()
    second_dir.mkdir()
    first = _pdf(first_dir / "invoice.pdf", INVOICE)
    second = _pdf(second_dir / "invoice.pdf", INVOICE)
    out = tmp_path / "classified.zip"

    classify_archive([first, second], out, {})

    with zipfile.ZipFile(out) as archive:
        names = [name for name in archive.namelist() if name.startswith("发票/")]
    assert len(names) == 2  # 同名文件不互相覆盖
    assert names == ["发票/invoice.pdf", "发票/invoice(2).pdf"]


def test_archive_rejects_bad_threshold(tmp_path):
    pdf = _pdf(tmp_path / "inv.pdf", INVOICE)
    with pytest.raises(InvalidOperationInputError, match="min_fields"):
        classify_archive([pdf], tmp_path / "out.zip", {"min_fields": "0"})


def test_classify_archive_is_registered():
    from convert_tool.domain.value_objects import OperationType
    from convert_tool.infrastructure.operations.factory import build_operation_registry

    items = {item.operation: item for item in build_operation_registry().capabilities()}
    capability = items[OperationType.CLASSIFY_ARCHIVE]
    assert capability.category == "数据抽取"
    assert capability.result_format.value == "zip"
    assert capability.max_files is None


def test_archive_uses_original_filenames_in_entries_and_manifest(tmp_path):
    from convert_tool.infrastructure.operations.source_names import bind_source_names

    stored = tmp_path / "006353a59c.pdf"
    _pdf(stored, INVOICE)
    out = tmp_path / "classified.zip"
    with bind_source_names([(stored, "11月发票.pdf")]):
        classify_archive([stored], out, {})
    with zipfile.ZipFile(out) as archive:
        assert "发票/11月发票.pdf" in archive.namelist()
        manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
    assert manifest["files"][0]["file"] == "11月发票.pdf"
