"""真实样本转换保真门禁：真实文档的「文字不丢 / 关键内容在」必须达标。

真值配置在 `tests/测试文件/fidelity_truth.json`（含个人信息，该目录已
gitignore）。配置或样本缺失时按约定 skip，不伪造通过。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TRUTH_FILE = ROOT / "tests" / "测试文件" / "fidelity_truth.json"


def test_real_samples_meet_conversion_fidelity_gate():
    from tools import eval_real_fidelity

    if not TRUTH_FILE.is_file():
        import pytest

        pytest.skip("未找到真实样本真值文件（tests/测试文件/fidelity_truth.json）")
    if not eval_real_fidelity.load_truth():
        import pytest

        pytest.skip("真值文件为空")

    payload = eval_real_fidelity.run()
    assert payload["status"] != "skipped", payload.get("reason")

    failures = {
        name: row for name, row in payload["results"].items() if row.get("status") == "fail"
    }
    assert not failures, f"转换保真退化: {failures}"
    for name, row in payload["results"].items():
        assert row.get("status") == "ok", f"{name} 未通过: {row}"


def test_char_recall_ignores_line_boundary_differences():
    """字符级召回只看「有没有」，换行/重排不应被判成丢字。"""
    from tools.eval_conversion import char_recall, ordered_ngram_recall

    reference = "第一行内容\n第二行内容\n第三行内容"
    rearranged = "第三行内容\n第一行内容\n第二行内容"

    assert char_recall(reference, rearranged) == 1.0
    # 保序指标能捕捉顺序错乱
    assert ordered_ngram_recall(reference, rearranged) < 1.0


def test_char_recall_detects_real_loss():
    from tools.eval_conversion import char_recall

    assert char_recall("完整的一段文字内容", "完整的一段文字") < 1.0
    assert char_recall("完整的一段文字内容", "完整的一段文字内容") == 1.0


def test_docx_text_includes_omml_visible_text(tmp_path):
    import zipfile

    from tools.eval_real_fidelity import docx_text

    path = tmp_path / "formula.docx"
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
        "<w:body><w:p><m:oMath><m:r><m:t>∆Z = å</m:t></m:r></m:oMath></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)

    assert "∆Z = å" in docx_text(path)
