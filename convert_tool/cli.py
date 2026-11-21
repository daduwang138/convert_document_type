"""命令行入口：无需启动 Web 服务即可转换、执行文档操作与查看能力。

设计上直接装配基础设施（注册表 + 探针），不经过 HTTP 层，
因此与 Web 界面共用同一套能力定义与探测结果。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from convert_tool.domain.exceptions import DomainError
from convert_tool.domain.value_objects import ConversionKey, FileFormat, OperationType
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.operations.factory import build_operation_registry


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
    target = FileFormat(args.to.strip().lstrip(".").lower())
    args.output.mkdir(parents=True, exist_ok=True)
    failures = 0
    for source in args.inputs:
        if not source.is_file():
            print(f"跳过（文件不存在）：{source}", file=sys.stderr)
            failures += 1
            continue
        key = ConversionKey(FileFormat.from_filename(source.name), target)
        capability = registry.find(key)
        if capability is None:
            print(
                f"不支持：{source.name} → {target.value}（用 `info` 查看可用组合）",
                file=sys.stderr,
            )
            failures += 1
            continue
        if not capability.available:
            print(
                f"不可用：{source.name} → {target.value}（{capability.reason or '缺少依赖'}）",
                file=sys.stderr,
            )
            failures += 1
            continue
        destination = args.output / f"{source.stem}{target.extension}"
        try:
            extension = registry.resolve(key).convert(ConversionContext(key, source, destination))
        except DomainError as error:
            print(f"失败：{source.name}（{error}）", file=sys.stderr)
            failures += 1
            continue
        if extension and extension != target.extension:
            # 转换器改变了实际输出格式（如多页 PNG 打包 ZIP）
            renamed = destination.with_suffix(extension)
            destination.rename(renamed)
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
    if not capability.available:
        print(f"不可用：{capability.label}（{capability.reason or '缺少依赖'}）", file=sys.stderr)
        return 1
    count = len(args.inputs)
    if count < capability.min_files or (
        capability.max_files is not None and count > capability.max_files
    ):
        upper = capability.max_files if capability.max_files is not None else "不限"
        print(
            f"{capability.label} 需要 {capability.min_files}–{upper} 个文件，实际 {count} 个",
            file=sys.stderr,
        )
        return 2

    missing = [str(item) for item in args.inputs if not item.is_file()]
    if missing:
        print(f"输入文件不存在：{', '.join(missing)}", file=sys.stderr)
        return 2

    if args.output is not None:
        destination = args.output
        destination.parent.mkdir(parents=True, exist_ok=True)
    else:
        destination = args.inputs[0].parent / capability.result_name

    try:
        registry.run_paths(operation, list(args.inputs), destination, params)
    except DomainError as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1
    print(f"完成：{destination}")
    return 0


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


_COMMANDS = {"convert": _cmd_convert, "ops": _cmd_ops, "info": _cmd_info}


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return _COMMANDS[args.command](args)
    except DomainError as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
