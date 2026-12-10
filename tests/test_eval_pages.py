"""P1 页面操作 100% 评测门禁。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _tools():
    from tools import eval_pages

    return eval_pages


def test_eval_pages_standard_is_100_percent(tmp_path):
    """合并/拆分/旋转/裁剪/删页/提取/重排 + 书签保留全部精确匹配。"""
    results = _tools().run(tmp_path)
    assert {row["scenario"] for row in results} == {
        "merge",
        "merge_toc",
        "split",
        "rotate",
        "crop",
        "delete",
        "extract",
        "reorder",
    }
    failures = [row for row in results if row["status"] != "ok"]
    assert not failures, f"页面操作未达 100%: {failures}"


def test_split_handles_more_than_nine_pages(tmp_path):
    """10 页以上拆分的 ZIP 文件名必须是零填充，字典序与页序一致。"""
    import zipfile

    eval_pages = _tools()
    source = tmp_path / "many.pdf"
    eval_pages.make_marked_pdf(source, count=12)
    target = tmp_path / "many.zip"
    from convert_tool.infrastructure.operations.pages import split_pdf

    split_pdf([source], target)
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == [f"page_{i:03d}.pdf" for i in range(1, 13)]
