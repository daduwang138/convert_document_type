"""统一开发验证入口 tools.dev 的选测与命令组装测试。"""

from __future__ import annotations

from types import SimpleNamespace

from tools import dev


def _names(steps: list[dev.Step]) -> list[str]:
    return [step.name for step in steps]


def test_select_changed_tests_matches_converter_module():
    selected, escalate = dev.select_changed_tests(
        ["convert_tool/infrastructure/converters/docx_pdf.py"]
    )
    assert escalate is False
    assert "tests/test_docx_pdf.py" in selected
    assert "tests/test_docs_consistency.py" in selected
    assert "tests/test_benchmark_gate.py" in selected


def test_select_changed_tests_matches_web_and_explicit_test():
    selected, escalate = dev.select_changed_tests(["web/app.js", "tests/test_cli.py"])
    assert escalate is False
    assert "tests/test_cli.py" in selected
    assert "tests/test_frontend_capabilities.py" in selected
    assert "tests/test_frontend_render.py" in selected
    assert "tests/test_e2e_playwright.py" in selected


def test_select_changed_tests_escalates_unmapped_core_module():
    selected, escalate = dev.select_changed_tests(["convert_tool/unknown_new_module.py"])
    assert escalate is True
    assert "tests/test_docs_consistency.py" in selected


def test_quick_plan_runs_static_and_targeted_tests():
    steps, escalated = dev.build_quick_plan(["convert_tool/infrastructure/converters/docx_pdf.py"])
    names = _names(steps)
    assert escalated is False
    assert "ruff check" in names
    assert "ruff format --check" in names
    assert "mypy" in names
    assert "benchmark gate" in names
    assert "compileall" not in names
    pytest_step = next(step for step in steps if step.name == "pytest (related)")
    assert "tests/test_docx_pdf.py" in pytest_step.command
    assert "-q" in pytest_step.command


def test_quick_plan_escalates_to_full_without_smoke():
    steps, escalated = dev.build_quick_plan(["convert_tool/unknown_new_module.py"])
    names = _names(steps)
    assert escalated is True
    assert "compileall" in names
    assert "pytest (full)" in names
    assert "doctor --smoke" not in names


def test_full_plan_matches_ci_gate():
    names = _names(dev.build_full_plan())
    for expected in (
        "compileall",
        "ruff check",
        "ruff format --check",
        "mypy",
        "benchmark dashboard",
        "benchmark gate",
        "structure gate",
        "pytest (full)",
        "doctor --smoke",
    ):
        assert expected in names
    assert "doctor --smoke" not in _names(dev.build_full_plan(include_smoke=False))


def test_fix_plan_formats_then_checks():
    assert _names(dev.build_fix_plan()) == ["ruff format (apply)", "ruff check --fix"]


def test_run_plan_stops_at_first_failure(monkeypatch, capsys):
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(dev.subprocess, "run", fake_run)
    code = dev.run_plan(
        [dev.Step("first", ["a"]), dev.Step("second", ["b"]), dev.Step("third", ["c"])]
    )
    assert code == 1
    assert calls == [["a"]]
    assert "[FAIL] first" in capsys.readouterr().out


def test_run_plan_reports_success(monkeypatch, capsys):
    monkeypatch.setattr(
        dev.subprocess, "run", lambda command, **kwargs: SimpleNamespace(returncode=0)
    )
    assert dev.run_plan([dev.Step("ok", ["x"])]) == 0
    assert "[PASS]" in capsys.readouterr().out


def test_changed_files_staged_and_worktree(monkeypatch):
    commands: list[list[str]] = []

    def fake_run(command, **kwargs):
        commands.append(list(command))
        if "--cached" in command:
            return SimpleNamespace(returncode=0, stdout="a.py\n")
        if "ls-files" in command:
            return SimpleNamespace(returncode=0, stdout="new.py\n")
        return SimpleNamespace(returncode=0, stdout="b.py\n")

    monkeypatch.setattr(dev.subprocess, "run", fake_run)
    assert dev.changed_files(staged=True) == ["a.py"]
    assert dev.changed_files() == ["b.py", "new.py"]
    assert len(commands) == 3
