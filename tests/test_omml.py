from __future__ import annotations

import zipfile

import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.analysis.formula import to_latex
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.omml import latex_to_omml
from convert_tool.infrastructure.converters.text import TextToDocxConverter

MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"


def _tags(element) -> set[str]:
    return {node.tag.rsplit("}", 1)[-1] for node in element.iter()}


def _text(element) -> str:
    return "".join(node.text or "" for node in element.iter())


def test_latex_to_omml_builds_structured_scripts():
    omml = latex_to_omml("E = mc^{2} \\pm x_{i}")

    tags = _tags(omml)
    assert "oMathPara" in tags and "oMath" in tags
    assert "sSup" in tags and "sSub" in tags
    assert "sup" in tags and "sub" in tags
    assert "±" in _text(omml)
    assert "mc" in _text(omml)


def test_latex_fraction_and_radical_are_structured():
    omml = latex_to_omml("\\frac{a}{b} + \\sqrt{x}")

    tags = _tags(omml)
    assert {"f", "num", "den", "rad", "deg", "e"} <= tags
    assert "a" in _text(omml) and "b" in _text(omml)


def test_unknown_command_degrades_to_text():
    omml = latex_to_omml("\\unknown x")

    assert "unknown" in _text(omml)
    assert "oMath" in _tags(omml)


def test_empty_latex_still_produces_omml():
    assert "oMath" in _tags(latex_to_omml(""))


def test_text_to_docx_writes_editable_formula(tmp_path):
    pytest.importorskip("docx")
    source = tmp_path / "formula.md"
    target = tmp_path / "formula.docx"
    source.write_text(
        "普通说明文字\nE = mc^2 ± 2 / x_i = y_1 ± 3\n结尾段落\n",
        encoding="utf-8",
    )
    context = ConversionContext(
        key=ConversionKey(FileFormat("md"), FileFormat("docx")),
        source_path=source,
        target_path=target,
    )

    TextToDocxConverter().convert(context)

    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert MATH_NS in xml
    assert "<m:oMath" in xml
    assert "<m:sSup" in xml
    assert "普通说明文字" in xml
    assert "结尾段落" in xml

    from docx import Document as DocxDocument

    paragraphs = [item.text for item in DocxDocument(str(target)).paragraphs]
    assert "普通说明文字" in paragraphs
    assert "结尾段落" in paragraphs


def test_plain_text_does_not_create_formula_objects(tmp_path):
    pytest.importorskip("docx")
    source = tmp_path / "plain.txt"
    target = tmp_path / "plain.docx"
    source.write_text("第一行\n第二行\n", encoding="utf-8")
    TextToDocxConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("txt"), FileFormat("docx")),
            source_path=source,
            target_path=target,
        )
    )

    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" not in xml


def test_formula_candidate_pipeline_is_reproducible():
    latex = to_latex("E = mc^2 ± 2 / x_i = y_1 ± 3")

    assert "mc^{2}" in latex
    assert r"\pm" in latex
    assert "oMath" in _tags(latex_to_omml(latex))


def test_sanitize_latex_strips_style_and_delimiter_commands():
    from convert_tool.infrastructure.converters.omml import sanitize_latex

    cleaned = sanitize_latex(r"\textstyle{\dfrac{1}{2}} \left( g h^{2} \right) \, \quad")

    assert cleaned == r"{\frac{1}{2}} ( g h^{2} )"
    omml = latex_to_omml(r"\textstyle{\frac{1}{2}} \left( g h^{2} \right)")
    text = _text(omml)
    assert "textstyle" not in text
    assert "left" not in text
    assert "h2" in text and "g" in text
    assert {"f", "num", "den", "sSup"} <= _tags(omml)


def test_sanitize_latex_keeps_unknown_command_text():
    from convert_tool.infrastructure.converters.omml import sanitize_latex

    assert sanitize_latex(r"\foo + x") == r"\foo + x"


def test_sanitize_latex_rewrites_plain_tex_scripts_and_escaped_braces():
    from convert_tool.infrastructure.converters.omml import sanitize_latex

    assert sanitize_latex(r"\bigr|\sp{r}\sb{i,j}") == r"|^{r}_{i,j}"
    assert sanitize_latex(r"\{a, b\}") == r"\lbrace a, b\rbrace"
    assert sanitize_latex(r"\operatorname*{max}~x") == r"{max} x"
    assert sanitize_latex(r"\bf{v} + \cal{O}") == r"{v} + {O}"


def test_escaped_braces_render_as_literal_text():
    text = _text(latex_to_omml(r"\{a, b\}"))

    assert "{" in text and "}" in text and "lbrace" not in text


def test_scripts_parse_nested_commands():
    """上下标里的命令要映射/解析，而不是把 \\alpha、\\mathrm 原样输出。"""
    text = _text(latex_to_omml(r"x_{\alpha} + h_{\mathrm{min}}"))

    assert "α" in text
    assert r"\alpha" not in text
    assert "min" in text
    assert "mathrm" not in text
    assert "{{" not in text


def test_matrix_environments_are_structured():
    for env, begin, end in (
        ("array", "", ""),
        ("matrix", "", ""),
        ("pmatrix", "(", ")"),
        ("bmatrix", "[", "]"),
        ("Bmatrix", "{", "}"),
        ("vmatrix", "|", "|"),
        ("Vmatrix", "‖", "‖"),
    ):
        spec = "{cc}" if env == "array" else ""
        latex = rf"\begin{{{env}}}{spec} a & b \\ c & \frac{{1}}{{2}} \end{{{env}}}"
        omml = latex_to_omml(latex)
        tags = _tags(omml)
        assert {"m", "mr", "e"} <= tags, env
        assert omml.xpath(".//*[local-name()='mr']").__len__() == 2, env
        if begin or end:
            assert "d" in tags, env
            values = [
                node.get(f"{{{MATH_NS}}}val")
                for node in omml.xpath(".//*[local-name()='begChr' or local-name()='endChr']")
            ]
            assert values == [begin, end], env
        assert "f" in tags, env
        assert r"\begin" not in _text(omml) and "array" not in _text(omml)


def test_matrix_handles_nested_envs_and_hline():
    latex = (
        r"\begin{array}{c|c} 1 & 2 \\\hline "
        r"3 & \begin{pmatrix} x & y \\ z & w \end{pmatrix} \end{array}"
    )
    omml = latex_to_omml(latex)

    matrices = omml.xpath(".//*[local-name()='m']")
    assert len(matrices) == 2
    text = _text(omml)
    assert "hline" not in text and "begin" not in text and "end" not in text
    assert {"1", "2", "3", "x", "y", "z", "w"} <= set(text)


def test_matrix_row_spacing_and_escaped_braces():
    omml = latex_to_omml(r"\begin{matrix} a & b \\[2pt] c & d \end{matrix}")
    rows = omml.xpath(".//*[local-name()='mr']")
    assert len(rows) == 2
    text = _text(omml)
    assert "\\[" not in text and "2pt" not in text


def test_overset_underset_stackrel_are_structured():
    omml = latex_to_omml(r"\overset{a}{b} + \underset{c}{d} + \stackrel{def}{=} x")
    tags = _tags(omml)
    assert "limUpp" in tags and "limLow" in tags
    upper = omml.xpath(".//*[local-name()='limUpp']")[0]
    assert upper.xpath(".//*[local-name()='lim']/*")
    text = _text(omml)
    assert "overset" not in text and "stackrel" not in text
    assert "a" in text and "def" in text


def test_display_math_wrapper_is_preserved():
    assert "oMathPara" in _tags(latex_to_omml(r"\begin{matrix} 1 \end{matrix}"))
