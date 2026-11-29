"""命令行入口：转换、文档操作、能力查询与错误退出码。"""

from __future__ import annotations

from convert_tool.cli import main


def _pdf(path, text: str = "Body content") -> None:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 60), "Title", fontsize=22)
    page.insert_text((72, 100), text)
    document.save(path)
    document.close()


def test_info_lists_conversions_and_operations(capsys):
    assert main(["info"]) == 0

    output = capsys.readouterr().out
    assert "格式转换" in output
    assert "文档操作" in output
    assert "manage_pages" in output
    assert "content_cleanup" in output


def test_convert_pdf_to_markdown(tmp_path, capsys):
    pdf = tmp_path / "doc.pdf"
    _pdf(pdf)
    out = tmp_path / "out"

    assert main(["convert", str(pdf), "--to", "md", "-o", str(out)]) == 0

    produced = out / "doc.md"
    assert produced.is_file()
    assert produced.read_text(encoding="utf-8").startswith("# Title")
    assert "完成" in capsys.readouterr().out


def test_convert_reports_unsupported_pair(tmp_path, capsys):
    txt = tmp_path / "a.txt"
    txt.write_text("hello", encoding="utf-8")

    assert main(["convert", str(txt), "--to", "docx", "-o", str(tmp_path)]) == 0  # 支持
    other = tmp_path / "b.txt"
    other.write_text("hello", encoding="utf-8")
    assert main(["convert", str(other), "--to", "pptx", "-o", str(tmp_path)]) == 1
    assert "不支持" in capsys.readouterr().err


def test_convert_missing_file_exits_nonzero(tmp_path):
    assert main(["convert", str(tmp_path / "nope.pdf"), "--to", "md"]) == 1


def test_ops_runs_with_params(tmp_path, capsys):
    pdf = tmp_path / "doc.pdf"
    _pdf(pdf)
    target = tmp_path / "numbered.pdf"

    code = main(
        [
            "ops",
            "add_page_numbers",
            str(pdf),
            "-p",
            "position=bottom",
            "-p",
            "start=7",
            "-o",
            str(target),
        ]
    )

    assert code == 0
    import pymupdf

    opened = pymupdf.open(target)
    try:
        assert "7" in opened[0].get_text()
    finally:
        opened.close()


def test_ops_unknown_operation_exits_2(tmp_path, capsys):
    pdf = tmp_path / "doc.pdf"
    _pdf(pdf)

    assert main(["ops", "not_exist", str(pdf)]) == 2
    assert "未知操作" in capsys.readouterr().err


def test_ops_rejects_bad_param_format(tmp_path, capsys):
    pdf = tmp_path / "doc.pdf"
    _pdf(pdf)

    assert main(["ops", "add_page_numbers", str(pdf), "-p", "position"]) == 2
    assert "KEY=VALUE" in capsys.readouterr().err


def test_ops_enforces_file_count(tmp_path, capsys):
    pdf = tmp_path / "doc.pdf"
    _pdf(pdf)

    # pdf_compare 必须正好 2 个文件
    assert main(["ops", "pdf_compare", str(pdf)]) == 2
    assert "需要" in capsys.readouterr().err


def test_ops_uses_capability_default_name(tmp_path):
    pdf = tmp_path / "doc.pdf"
    _pdf(pdf)

    assert main(["ops", "pdf_optimize", str(pdf)]) == 0
    assert (tmp_path / "optimized.pdf").is_file()


def test_ops_propagates_domain_error_as_exit_1(tmp_path, capsys):
    """没有敏感信息时脱敏应报错并返回 1，而不是静默成功。"""
    pdf = tmp_path / "doc.pdf"
    _pdf(pdf)

    assert (
        main(
            [
                "ops",
                "content_cleanup",
                str(pdf),
                "-p",
                "mode=sensitive",
                "-o",
                str(tmp_path / "out.pdf"),
            ]
        )
        == 1
    )
    assert "未检测到" in capsys.readouterr().err


def _template(path, steps) -> None:
    import json

    path.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")


def test_batch_applies_pipeline_to_each_file(tmp_path, capsys):
    sources = []
    for name in ("a", "b"):
        pdf = tmp_path / f"{name}.pdf"
        _pdf(pdf)
        sources.append(pdf)
    tpl = tmp_path / "rules.json"
    _template(
        tpl,
        [
            {"operation": "add_page_numbers", "params": {"start": "1"}},
            # 值里带逗号，验证 JSON 模板不受分隔符歧义影响
            {"operation": "add_watermark", "params": {"text": "内部,资料", "opacity": "15"}},
        ],
    )
    out = tmp_path / "out"

    code = main(["batch", *map(str, sources), "--template", str(tpl), "-o", str(out)])

    assert code == 0
    import pymupdf

    for name in ("a.pdf", "b.pdf"):
        opened = pymupdf.open(out / name)
        try:
            text = opened[0].get_text()
            assert "1" in text
            assert "内部,资料" in text
        finally:
            opened.close()


def test_batch_rejects_missing_template(tmp_path, capsys):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf)

    assert main(["batch", str(pdf), "--template", str(tmp_path / "nope.json")]) == 2
    assert "不存在" in capsys.readouterr().err


def test_batch_rejects_invalid_json(tmp_path, capsys):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf)
    tpl = tmp_path / "rules.json"
    tpl.write_text("{not json", encoding="utf-8")

    assert main(["batch", str(pdf), "--template", str(tpl)]) == 2
    assert "合法 JSON" in capsys.readouterr().err


def test_batch_rejects_empty_rules(tmp_path, capsys):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf)
    tpl = tmp_path / "rules.json"
    _template(tpl, [])

    assert main(["batch", str(pdf), "--template", str(tpl)]) == 2
    assert "非空数组" in capsys.readouterr().err


def test_batch_rejects_unknown_operation(tmp_path, capsys):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf)
    tpl = tmp_path / "rules.json"
    _template(tpl, [{"operation": "not_exist"}])

    assert main(["batch", str(pdf), "--template", str(tpl)]) == 2
    assert "无效" in capsys.readouterr().err


def test_batch_rejects_multi_input_operation(tmp_path, capsys):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf)
    tpl = tmp_path / "rules.json"
    _template(tpl, [{"operation": "pdf_compare"}])

    assert main(["batch", str(pdf), "--template", str(tpl)]) == 2
    assert "多个输入" in capsys.readouterr().err


def test_batch_continues_after_one_file_fails(tmp_path, capsys):
    good = tmp_path / "good.pdf"
    _pdf(good)
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4 broken")  # 无法解析
    tpl = tmp_path / "rules.json"
    _template(tpl, [{"operation": "pdf_optimize"}])
    out = tmp_path / "out"

    code = main(["batch", str(bad), str(good), "--template", str(tpl), "-o", str(out)])

    assert code == 1  # 有失败
    assert (out / "good.pdf").is_file()  # 但好的文件仍被处理


def test_ops_rejects_unaccepted_format(tmp_path, capsys):
    """CLI 与 Web 共用格式白名单：rotate_pdf 只接受 pdf，docx 必须被拒而非跑进处理器。"""
    docx = tmp_path / "note.docx"
    docx.write_bytes(b"PK\x03\x04 fake docx")
    target = tmp_path / "out.pdf"

    code = main(["ops", "rotate_pdf", str(docx), "-p", "angle=90", "-o", str(target)])

    assert code == 2
    assert "只接受" in capsys.readouterr().err
    assert not target.exists()


def test_batch_rejects_unaccepted_format(tmp_path, capsys):
    """批量模板同样执行格式白名单：txt 进 pdf_optimize 应跳过并计失败。"""
    txt = tmp_path / "a.txt"
    txt.write_text("hello", encoding="utf-8")
    tpl = tmp_path / "rules.json"
    _template(tpl, [{"operation": "pdf_optimize"}])
    out = tmp_path / "out"

    code = main(["batch", str(txt), "--template", str(tpl), "-o", str(out)])

    assert code == 1
    assert "只接受" in capsys.readouterr().err
    assert not (out / "a.pdf").exists()


def test_convert_replaces_existing_renamed_output(tmp_path):
    """多页 PDF→PNG 打包 ZIP；输出目录已有同名 zip 时不应崩溃（Windows rename 陷阱）。"""
    import pymupdf

    pdf = tmp_path / "doc.pdf"
    document = pymupdf.open()
    for _ in range(2):
        document.new_page().insert_text((72, 72), "page")
    document.save(pdf)
    document.close()
    out = tmp_path / "out"
    out.mkdir()
    (out / "doc.zip").write_bytes(b"stale")

    assert main(["convert", str(pdf), "--to", "png", "-o", str(out)]) == 0
    assert (out / "doc.zip").read_bytes() != b"stale"


def test_registry_run_paths_available(tmp_path):
    from convert_tool.domain.value_objects import OperationType
    from convert_tool.infrastructure.operations.factory import build_operation_registry

    pdf = tmp_path / "doc.pdf"
    _pdf(pdf)
    out = tmp_path / "out.pdf"

    registry = build_operation_registry()
    registry.run_paths(OperationType.PDF_OPTIMIZE, [pdf], out, {})

    assert out.is_file() and out.stat().st_size > 0
