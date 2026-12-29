"""单入口开发验证流程（修改完成后直接运行）。

用法：
    py -3.12 -m tools.dev            # 默认 quick：静态检查 + 契约守卫 + 关联测试
    py -3.12 -m tools.dev quick      # 同上，可加 --staged 按暂存区改动选测试
    py -3.12 -m tools.dev full       # 等价 CI 全量门禁（含全量 pytest 与 doctor smoke）
    py -3.12 -m tools.dev fix        # 先自动修复格式/lint，再跑 quick
    py -3.12 -m tools.dev fix --full # 先自动修复，再跑 full
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON_TARGETS = ("convert_tool", "tests", "tools", "main.py", "build_server.py")
MYPY_TARGETS = ("convert_tool", "main.py", "build_server.py")
GUARD_TESTS = (
    "tests/test_p0_operations.py",
    "tests/test_endpoint_deps.py",
    "tests/test_api.py",
    "tests/test_structure_governance.py",
    "tests/test_operation_fields_shared.py",
    "tests/test_docs_consistency.py",
    "tests/test_benchmark_gate.py",
    "tests/test_benchmark_dashboard.py",
)
FRONTEND_TESTS = (
    "tests/test_frontend_capabilities.py",
    "tests/test_frontend_render.py",
    "tests/test_e2e_playwright.py",
    "tests/test_operation_fields_shared.py",
)
MAX_RELATED_TESTS = 15


@dataclass(frozen=True)
class Step:
    """一个可执行检查步骤。"""

    name: str
    command: list[str]


def _python() -> str:
    return sys.executable


def _git_lines(arguments: list[str]) -> list[str]:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        return []
    return [line.strip() for line in completed.stdout.splitlines() if line.strip()]


def changed_files(*, staged: bool = False) -> list[str]:
    """返回本次改动的文件（相对仓库根目录）。"""
    if staged:
        return _git_lines(["diff", "--cached", "--name-only", "--diff-filter=ACMR"])
    tracked = _git_lines(["diff", "--name-only", "--diff-filter=ACMR", "HEAD"])
    untracked = _git_lines(["ls-files", "--others", "--exclude-standard"])
    return sorted(set(tracked) | set(untracked))


def _test_files() -> list[str]:
    return sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").glob("test_*.py"))


def _related_tests(stem: str, test_files: Sequence[str], text_cache: dict[str, str]) -> set[str]:
    if not stem or stem == "__init__":
        return set()
    matched: set[str] = set()
    import_pattern = re.compile(
        rf"(?:from\s+[A-Za-z0-9_.]*\b{re.escape(stem)}\b\s+import"
        rf"|import\s+[^\n]*\b{re.escape(stem)}\b"
        rf"|[\"'][^\"']*\.{re.escape(stem)}(?:[.\"']))"
    )
    for relative in test_files:
        if not (ROOT / relative).is_file():
            continue
        if stem in Path(relative).stem:
            matched.add(relative)
            continue
        if len(stem) < 4:
            continue
        if relative not in text_cache:
            text_cache[relative] = (ROOT / relative).read_text(encoding="utf-8", errors="replace")
        if import_pattern.search(text_cache[relative]):
            matched.add(relative)
    return matched


def select_changed_tests(changed: Sequence[str]) -> tuple[list[str], bool]:
    """根据改动文件选择守卫/关联测试；返回 (测试文件列表, 是否升级全量)。

    核心运行时（convert_tool / main.py / build_server.py）无法映射关联测试时，
    或关联测试超过 MAX_RELATED_TESTS 时升级为全量 pytest，避免漏测。
    """
    selected = {path for path in GUARD_TESTS if (ROOT / path).is_file()}
    extra: set[str] = set()
    test_files = _test_files()
    text_cache: dict[str, str] = {}
    escalate = False
    for raw in changed:
        path = raw.replace("\\", "/").lstrip("./")
        if path.startswith("tests/") and Path(path).name.startswith("test_"):
            if path.endswith(".py") and (ROOT / path).is_file():
                extra.add(path)
            continue
        if path.startswith("web/") and path.endswith((".js", ".css", ".html")):
            extra.update(item for item in FRONTEND_TESTS if (ROOT / item).is_file())
            continue
        if not path.endswith(".py"):
            continue
        if path in ("main.py", "build_server.py") or path.startswith("convert_tool/"):
            stem = Path(path).stem
            matched = _related_tests(stem, test_files, text_cache)
            if matched:
                extra.update(matched)
            else:
                escalate = True
        elif path.startswith("tools/"):
            stem = Path(path).stem
            extra.update(_related_tests(stem, test_files, text_cache))
    if len(extra) > MAX_RELATED_TESTS:
        escalate = True
    selected.update(extra)
    return sorted(selected), escalate


def _node_steps() -> list[Step]:
    node = shutil.which("node")
    if node is None:
        return []
    return [
        Step(f"node --check {path.name}", [node, "--check", str(path.relative_to(ROOT))])
        for path in sorted((ROOT / "web").glob("*.js"))
    ]


def _static_steps(*, include_compile: bool) -> list[Step]:
    python = _python()
    steps: list[Step] = []
    if include_compile:
        steps.append(Step("compileall", [python, "-m", "compileall", "-q", *PYTHON_TARGETS]))
    steps.extend(
        [
            Step("ruff check", [python, "-m", "ruff", "check", *PYTHON_TARGETS]),
            Step(
                "ruff format --check",
                [python, "-m", "ruff", "format", "--check", *PYTHON_TARGETS],
            ),
            Step("mypy", [python, "-m", "mypy", *MYPY_TARGETS]),
            *_node_steps(),
            Step(
                "benchmark dashboard",
                [python, "-m", "tools.build_benchmark_dashboard", "--check"],
            ),
            Step("benchmark gate", [python, "-m", "tools.benchmark_gate", "--check"]),
            Step("structure gate", [python, "-m", "tools.eval_structure", "--check"]),
        ]
    )
    return steps


def build_full_plan(*, include_smoke: bool = True) -> list[Step]:
    python = _python()
    steps = _static_steps(include_compile=True)
    steps.append(Step("pytest (full)", [python, "-m", "pytest", "-q"]))
    if include_smoke:
        steps.append(Step("doctor --smoke", [python, "-m", "convert_tool.doctor", "--smoke"]))
    return steps


def build_quick_plan(changed: Sequence[str]) -> tuple[list[Step], bool]:
    selected, escalate = select_changed_tests(changed)
    if escalate:
        return build_full_plan(include_smoke=False), True
    python = _python()
    steps = _static_steps(include_compile=False)
    steps.append(Step("pytest (related)", [python, "-m", "pytest", "-q", *selected]))
    return steps, False


def build_fix_plan() -> list[Step]:
    python = _python()
    return [
        Step("ruff format (apply)", [python, "-m", "ruff", "format", *PYTHON_TARGETS]),
        Step("ruff check --fix", [python, "-m", "ruff", "check", "--fix", *PYTHON_TARGETS]),
    ]


def run_plan(steps: Sequence[Step]) -> int:
    for step in steps:
        print(f"\n==> {step.name}: {' '.join(step.command)}", flush=True)
        try:
            completed = subprocess.run(step.command, cwd=ROOT, check=False)
        except FileNotFoundError as error:
            print(f"[FAIL] {step.name}: 找不到可执行文件（{error}）", flush=True)
            return 1
        if completed.returncode != 0:
            print(f"[FAIL] {step.name}（退出码 {completed.returncode}）", flush=True)
            return completed.returncode or 1
    print(f"\n[PASS] 全部 {len(steps)} 个步骤通过", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        nargs="?",
        choices=("quick", "full", "fix"),
        default="quick",
        help="quick（默认）/ full / fix",
    )
    parser.add_argument(
        "--staged", action="store_true", help="按 git 暂存区改动选择测试（pre-commit 用）"
    )
    parser.add_argument("--no-smoke", action="store_true", help="full 跳过 doctor --smoke")
    parser.add_argument("--full", action="store_true", help="与 fix 同用：自动修复后执行 full")
    args = parser.parse_args(argv)

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    if args.command == "full":
        return run_plan(build_full_plan(include_smoke=not args.no_smoke))
    if args.command == "fix":
        code = run_plan(build_fix_plan())
        if code != 0:
            return code
        if args.full:
            return run_plan(build_full_plan(include_smoke=not args.no_smoke))
    changes = changed_files(staged=args.staged)
    plan, escalated = build_quick_plan(changes)
    if escalated:
        print("改动涉及核心模块或关联测试过多，自动升级为 full 全量门禁。", flush=True)
    return run_plan(plan)


if __name__ == "__main__":
    raise SystemExit(main())
