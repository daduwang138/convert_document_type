"""规模体检：把大文件丢进各条导出链，暴露超时、静默失败、页数上限与分页漂移。

为什么需要：常规单测只验证「小样本能不能转对」，不验证「大文件会不会卡死、
被上限挡住、或者转回来页数翻倍」。911 页样本就是在没有任何测试覆盖的情况下
卡了 4 分钟才发现的。

用法：
    py -3.12 tools/audit_scale.py --pdf "tests/测试文件/AI系统：原理与架构--911页.pdf"
    py -3.12 tools/audit_scale.py --pdf big.pdf --docx big.docx --pagination 20

退出码非 0 表示有链路失败，可直接挂到 CI 或发布前检查。
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from convert_tool.domain.value_objects import ConversionKey, FileFormat  # noqa: E402
from convert_tool.infrastructure.converters.contracts import ConversionContext  # noqa: E402
from convert_tool.infrastructure.converters.factory import build_converter_registry  # noqa: E402

# 超过这个秒数就标「慢」：大文件不该出现无反馈的长尾
SLOW_SECONDS = 180.0


def _slug(source: Path) -> str:
    return source.stem[:20].replace(" ", "_")


def _run(registry, source: Path, target_format: str, folder: Path) -> tuple[bool, str]:
    key = ConversionKey(FileFormat(source.suffix), FileFormat(target_format))
    stem = f"{_slug(source)}_{target_format}"
    target = folder / f"{stem}.{target_format}"
    started = time.monotonic()
    try:
        result = registry.resolve(key).convert(
            ConversionContext(key=key, source_path=source, target_path=target)
        )
    except Exception as error:  # 体检工具：所有失败都要变成一行报告
        cost = time.monotonic() - started
        return (
            False,
            f"{target_format:5} {cost:7.1f}s  FAIL  {type(error).__name__}: {str(error)[:120]}",
        )
    cost = time.monotonic() - started
    # 转换器直接写 target_path；返回的扩展名只表示「实际格式」（如多页 PNG 打包成 ZIP）
    produced = target
    actual = result or f".{target_format}"
    if not produced.exists() or produced.stat().st_size == 0:
        return False, f"{target_format:5} {cost:7.1f}s  FAIL  产物为空"
    size = produced.stat().st_size / 1024 / 1024
    flag = "SLOW" if cost > SLOW_SECONDS else "ok  "
    return cost <= SLOW_SECONDS, f"{target_format:5} {cost:7.1f}s  {flag}  {size:.1f} MB ({actual})"


def _pagination(registry, pdf: Path, pages: int, folder: Path) -> str:
    """分页保真：切前 N 页 → DOCX → PDF，比较页数是否漂移。"""
    import pymupdf

    source = pymupdf.open(str(pdf))
    piece = pymupdf.open()
    try:
        piece.insert_pdf(source, from_page=0, to_page=min(pages, source.page_count) - 1)
        sliced = folder / "pagination_src.pdf"
        piece.save(str(sliced))
        source_count = piece.page_count
    finally:
        piece.close()
        source.close()

    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    docx = folder / "pagination.docx"
    registry.resolve(key).convert(ConversionContext(key=key, source_path=sliced, target_path=docx))
    key = ConversionKey(FileFormat("docx"), FileFormat("pdf"))
    back = folder / "pagination_back.pdf"
    registry.resolve(key).convert(ConversionContext(key=key, source_path=docx, target_path=back))
    document = pymupdf.open(str(back))
    try:
        produced = document.page_count
        blank = sum(
            0 if document[index].get_text().strip() else 1 for index in range(document.page_count)
        )
    finally:
        document.close()
    ratio = produced / source_count if source_count else 0
    verdict = "ok  " if produced == source_count else "DRIFT"
    return f"页数 {source_count} -> {produced}（{ratio:.2f}x，纯文字空页 {blank}）  {verdict}"


def main() -> int:
    parser = argparse.ArgumentParser(description="大文件规模体检")
    parser.add_argument("--pdf", type=Path, help="用于测 PDF 出口链的大 PDF")
    parser.add_argument("--docx", type=Path, help="用于测 Office 出口链的大 DOCX")
    parser.add_argument("--pagination", type=int, default=0, help="分页保真抽样页数（0 关闭）")
    parser.add_argument("--targets", default="txt,md,png,pptx,docx", help="PDF 出口，逗号分隔")
    args = parser.parse_args()
    if not args.pdf and not args.docx:
        parser.error("至少给 --pdf 或 --docx")

    registry = build_converter_registry()
    failures = 0
    with tempfile.TemporaryDirectory() as raw:
        folder = Path(raw)
        if args.pdf:
            pdf = args.pdf.resolve()
            print(f"[PDF] {pdf.name}（{pdf.stat().st_size / 1024 / 1024:.1f} MB）")
            for target_format in [item.strip() for item in args.targets.split(",") if item.strip()]:
                ok, line = _run(registry, pdf, target_format, folder)
                failures += 0 if ok else 1
                print("  " + line)
            if args.pagination:
                print("  分页保真 " + _pagination(registry, pdf, args.pagination, folder))
        if args.docx:
            docx = args.docx.resolve()
            print(f"[DOCX] {docx.name}（{docx.stat().st_size / 1024 / 1024:.1f} MB）")
            for target_format in ("pdf",):
                ok, line = _run(registry, docx, target_format, folder)
                failures += 0 if ok else 1
                print("  " + line)
    print("完成" if not failures else f"有 {failures} 条链路失败")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
