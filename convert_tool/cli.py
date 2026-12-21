"""命令行入口：无需启动 Web 服务即可转换、执行文档操作与查看能力。

准入校验复用应用层规则（与 HTTP 入口同一实现）；执行直接装配基础设施
（注册表 + 探针），不经过 HTTP 层，因此与 Web 界面共用同一套能力定义与探测结果。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from convert_tool.application.use_cases.operations import ensure_operation_accepts
from convert_tool.domain.exceptions import (
    DomainError,
    UnsupportedConversionError,
    UnsupportedOperationError,
)
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import ConversionKey, FileFormat, OperationType
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.operations.params import validate_operation_params


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="convert-tool",
        description="本地文档格式转换工具（与 Web 界面共用同一套能力）",
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="命令")

    convert = sub.add_parser("convert", help="格式转换（按 --to 指定目标格式）")
    convert.add_argument("inputs", nargs="+", type=Path, help="输入文件")
    convert.add_argument("--to", required=True, help="目标格式，如 docx / pdf / png / md")
    convert.add_argument("-o", "--output", type=Path, default=Path("."), help="输出目录")

    ops = sub.add_parser("ops", help="执行文档操作（合并、加密、脱敏等）")
    ops.add_argument("operation", help="操作名，用 `info` 查看全部")
    ops.add_argument("inputs", nargs="+", type=Path, help="输入文件")
    ops.add_argument(
        "-p",
        "--param",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="操作参数，可重复，如 -p pages=1-3 -p action=extract",
    )
    ops.add_argument(
        "-o", "--output", type=Path, default=None, help="输出文件（默认用能力自带文件名）"
    )

    batch = sub.add_parser("batch", help="按模板对多个文件批量套用一组操作")
    batch.add_argument("inputs", nargs="+", type=Path, help="输入文件（PDF）")
    batch.add_argument(
        "--template",
        required=True,
        type=Path,
        help='规则文件（JSON 数组），如 [{"operation":"add_page_numbers","params":{"start":"1"}}]',
    )
    batch.add_argument("-o", "--output", type=Path, default=Path("."), help="输出目录")

    sub.add_parser("info", help="列出当前环境可用的转换与操作")
    return parser


def _collect_params(items: Sequence[str]) -> dict[str, str]:
    params: dict[str, str] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise ValueError(f"参数格式应为 KEY=VALUE，收到 {item!r}")
        params[key.strip()] = value
    return params


def _cmd_convert(args: argparse.Namespace) -> int:
    registry = build_converter_registry()
    policy = ConversionPolicy(registry)
    target = FileFormat(args.to.strip().lstrip(".").lower())
    args.output.mkdir(parents=True, exist_ok=True)
    failures = 0
    for source in args.inputs:
        if not source.is_file():
            print(f"跳过（文件不存在）：{source}", file=sys.stderr)
            failures += 1
            continue
        key = ConversionKey(FileFormat.from_filename(source.name), target)
        try:
            policy.require(key)
        except UnsupportedConversionError as error:
            print(f"不支持：{source.name} → {target.value}（{error}）", file=sys.stderr)
            failures += 1
            continue
        destination = args.output / f"{source.stem}{target.extension}"
        try:
            extension = registry.resolve(key).convert(ConversionContext(key, source, destination))
        except Exception as error:  # 第三方库对损坏文件抛的异常类型不可枚举
            print(f"失败：{source.name}（{type(error).__name__}: {error}）", file=sys.stderr)
            failures += 1
            continue
        if extension and extension != target.extension:
            # 转换器改变了实际输出格式（如多页 PNG 打包 ZIP）；
            # replace 而非 rename：Windows 下目标已存在时 rename 会抛 FileExistsError。
            # 非 PNG 的打包结果带上目标格式，避免同一份源同时导出 jpg/jp2 时同名覆盖。
            tag = f"_{target.value}" if target.value not in ("png", "zip") else ""
            renamed = destination.with_suffix(extension)
            if tag:
                renamed = renamed.with_name(f"{source.stem}{tag}{extension}")
            destination.replace(renamed)
            destination = renamed
        print(f"完成：{source.name} → {destination}")
    return 1 if failures else 0


def _cmd_ops(args: argparse.Namespace) -> int:
    try:
        operation = OperationType(args.operation.strip())
    except ValueError:
        print(f"未知操作：{args.operation}（用 `info` 查看可用操作）", file=sys.stderr)
        return 2
    try:
        params = _collect_params(args.param)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    registry = build_operation_registry()
    capability = registry.require(operation)
    try:
        ensure_operation_accepts(capability, [item.name for item in args.inputs])
    except UnsupportedOperationError as error:
        print(f"不可用：{capability.label}（{error}）", file=sys.stderr)
        return 1
    except DomainError as error:
        print(str(error), file=sys.stderr)
        return 2

    missing = [str(item) for item in args.inputs if not item.is_file()]
    if missing:
        print(f"输入文件不存在：{', '.join(missing)}", file=sys.stderr)
        return 2

    try:
        validate_operation_params(operation, params)
    except DomainError as error:
        print(f"参数错误：{error}", file=sys.stderr)
        return 2

    if args.output is not None:
        destination = args.output
        destination.parent.mkdir(parents=True, exist_ok=True)
    else:
        destination = args.inputs[0].parent / capability.result_name

    try:
        registry.run_paths(operation, list(args.inputs), destination, params)
    except Exception as error:
        print(f"失败：{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(f"完成：{destination}")
    return 0


def _load_template(path: Path) -> list[tuple[OperationType, dict[str, str]]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError(f"规则文件不存在：{path}") from error
    except ValueError as error:
        raise ValueError(f"规则文件不是合法 JSON：{error}") from error
    if not isinstance(payload, list) or not payload:
        raise ValueError('规则文件应为非空数组，每项形如 {"operation": ..., "params": {...}}')

    steps: list[tuple[OperationType, dict[str, str]]] = []
    for index, item in enumerate(payload, start=1):
        if not isinstance(item, dict) or "operation" not in item:
            raise ValueError(f"第 {index} 条规则缺少 operation 字段")
        try:
            operation = OperationType(str(item["operation"]))
        except ValueError as error:
            raise ValueError(f"第 {index} 条规则的操作名无效：{item['operation']}") from error
        raw_params = item.get("params") or {}
        if not isinstance(raw_params, dict):
            raise ValueError(f"第 {index} 条规则的 params 必须是对象")
        steps.append((operation, {str(k): str(v) for k, v in raw_params.items()}))
    return steps


def _cmd_batch(args: argparse.Namespace) -> int:
    try:
        steps = _load_template(args.template)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    registry = build_operation_registry()
    # 先整体校验：避免跑到一半才发现某步不可用、参数非法或需要多文件。
    for operation, params in steps:
        capability = registry.require(operation)
        if not capability.available:
            print(
                f"不可用：{capability.label}（{capability.reason or '缺少依赖'}）",
                file=sys.stderr,
            )
            return 1
        if capability.min_files != 1 or capability.max_files != 1:
            print(
                f"{capability.label} 需要多个输入，不能放进批量模板",
                file=sys.stderr,
            )
            return 2
        try:
            validate_operation_params(operation, params)
        except DomainError as error:
            print(f"{capability.label} 参数错误：{error}", file=sys.stderr)
            return 2

    args.output.mkdir(parents=True, exist_ok=True)
    final_suffix = registry.require(steps[-1][0]).result_name.rsplit(".", 1)[-1]
    failures = 0
    for source in args.inputs:
        if not source.is_file():
            print(f"跳过（文件不存在）：{source}", file=sys.stderr)
            failures += 1
            continue
        try:
            for operation, _ in steps:
                ensure_operation_accepts(registry.require(operation), [source.name])
        except DomainError as error:
            print(f"跳过（{error}）：{source.name}", file=sys.stderr)
            failures += 1
            continue
        with tempfile.TemporaryDirectory() as workspace:
            current = source
            failed = False
            for index, (operation, params) in enumerate(steps):
                intermediate = Path(workspace) / f"step{index}.pdf"
                try:
                    registry.run_paths(operation, [current], intermediate, params)
                except Exception as error:
                    detail = f"{type(error).__name__}: {error}"
                    print(f"失败：{source.name} 第 {index + 1} 步（{detail}）", file=sys.stderr)
                    failures += 1
                    failed = True
                    break
                current = intermediate
            if failed:
                continue
            destination = args.output / f"{source.stem}.{final_suffix}"
            shutil.copyfile(current, destination)
            print(f"完成：{source.name} → {destination}")
    return 1 if failures else 0


def _cmd_info(_: argparse.Namespace) -> int:
    converters = build_converter_registry()
    print("== 格式转换 ==")
    for conversion in converters.capabilities():
        state = "可用" if conversion.available else f"不可用（{conversion.reason}）"
        source = conversion.key.source.value
        target = conversion.key.target.value
        print(f"  {source:6s} → {target:6s}  {state}  {conversion.label}")

    operations = build_operation_registry()
    print("\n== 文档操作 ==")
    for operation in operations.capabilities():
        state = "可用" if operation.available else f"不可用（{operation.reason}）"
        print(
            f"  [{operation.category}] {operation.operation.value:18s} {state}  {operation.label}"
        )
    return 0


_COMMANDS = {
    "convert": _cmd_convert,
    "ops": _cmd_ops,
    "batch": _cmd_batch,
    "info": _cmd_info,
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return _COMMANDS[args.command](args)
    except DomainError as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    except Exception as error:  # CLI 面向终端用户：兜底为退出码，不抛栈
        print(f"错误：{type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
