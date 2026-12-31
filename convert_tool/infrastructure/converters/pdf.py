from __future__ import annotations

import io
import logging
import shutil
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from convert_tool.domain.exceptions import ConversionError, TaskCancelledError
from convert_tool.domain.value_objects import LayoutMode
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .contracts import ConversionContext, ScannedPdfFallback
from .input_guard import guard_pdf
from .source_cache import SourceTextCache, activate, active_cache_for
from .text_layer import (
    has_usable_text_layer,
    informative_chars,
    judge_text_layer,
    page_image_coverage,
)

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查，运行期仍按需延迟导入
    from .fidelity.decision import DocxFacts, DocxPlan
    from .fidelity.engine import EngineKind
    from .fidelity.ir import DocumentIR

logger = logging.getLogger(__name__)

# 兼容既有测试与调用方的导入路径。
_pymupdf = load_pymupdf

# 多页 TIFF 必须把全部页面位图同时驻留内存（PIL save_all 的约束），
# 因此使用比通用单任务页数上限更保守的独立上限。
_MAX_TIFF_PAGES = 50

# 计划执行结果：产物已定稿 / 继续走保真链（流式初稿）/ 继续走保真链（固定版式初稿）。
_PLAN_DONE = "done"
_PLAN_FLOW = "flow"
_PLAN_FIXED = "fixed"

PngPages = Iterator[bytes]


def _ensure_decryptable(document) -> None:
    """加密 PDF 需要用户先解密，否则后续在没有文本层的分支会被误判成扫描件。"""
    if getattr(document, "needs_pass", False):
        raise ConversionError(
            "该 PDF 已加密，无法直接转换；请先用「PDF 密码」操作解密，或用 PDF 阅读器另存为未加密副本"
        )


def _page_count(document, target: str, max_pages: int) -> int:
    count = document.page_count
    if count == 0:
        raise ConversionError("PDF 中没有可导出的页面")
    if count > max_pages:
        env_hint = {
            "png": "CONVERT_MAX_IMAGE_PAGES",
            "jpg": "CONVERT_MAX_IMAGE_PAGES",
            "jp2": "CONVERT_MAX_IMAGE_PAGES",
            "tiff": "CONVERT_MAX_IMAGE_PAGES",
            "pptx": "CONVERT_MAX_PPTX_PAGES",
        }.get(target, "CONVERT_MAX_PDF_PAGES")
        raise ConversionError(
            f"PDF 共 {count} 页，超过单任务上限 {max_pages} 页，请先拆分后再转换"
            f"（需要一次全转可调大 {env_hint}）"
        )
    if target == "tiff" and count > _MAX_TIFF_PAGES:
        raise ConversionError(
            f"多页 TIFF 一次最多导出 {_MAX_TIFF_PAGES} 页"
            f"（当前 {count} 页），请改用「PDF → PNG（多页自动打包 ZIP）」"
        )
    return count


def _render_pages(
    document,
    zoom: float,
    count: int,
    abort: Callable[[], None],
    report: Callable[[int], None] | None = None,
) -> PngPages:
    matrix = _pymupdf().Matrix(zoom, zoom)
    for index in range(count):
        abort()
        pixmap = document[index].get_pixmap(matrix=matrix, alpha=False)
        yield pixmap.tobytes("png")
        if report is not None and count:
            report(int((index + 1) * 100 / count))


def _encode_page(pixmap, target: str, jpeg_quality: int, jp2_lossless: bool) -> bytes:
    """把像素图编码成目标格式字节；PNG 走 PyMuPDF 内置编码（最快）。"""
    if target == "png":
        return pixmap.tobytes("png")
    import io as _io

    from PIL import Image

    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    buffer = _io.BytesIO()
    if target == "jpg":
        # 文档以文字为主，4:4:4 不做色度抽样，避免黑字边缘出现彩色杂边。
        image.save(buffer, format="JPEG", quality=jpeg_quality, subsampling=0, optimize=True)
    else:
        image.save(buffer, format="JPEG2000", irreversible=not jp2_lossless)
    return buffer.getvalue()


def _render_encoded_pages(
    document,
    zoom: float,
    count: int,
    target: str,
    jpeg_quality: int,
    jp2_lossless: bool,
    abort: Callable[[], None],
    report: Callable[[int], None] | None = None,
):
    matrix = _pymupdf().Matrix(zoom, zoom)
    for index in range(count):
        abort()
        pixmap = document[index].get_pixmap(matrix=matrix, alpha=False)
        yield _encode_page(pixmap, target, jpeg_quality, jp2_lossless)
        if report is not None and count:
            report(int((index + 1) * 100 / count))


def _write_png(pages: PngPages, target: Path) -> None:
    first = next(pages, None)
    if first is None:
        raise ConversionError("PDF 中没有可导出的页面")
    target.write_bytes(first)


def _write_tiff(pages: PngPages, target: Path) -> None:
    from PIL import Image

    images = []
    for data in pages:
        with io.BytesIO(data) as stream:
            images.append(Image.open(stream).convert("RGB"))
    images[0].save(
        target,
        format="TIFF",
        save_all=True,
        append_images=images[1:],
        compression="tiff_lzw",
    )


def _write_zip(pages: PngPages, target: Path, extension: str = "png") -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as archive:
        for index, data in enumerate(pages, start=1):
            archive.writestr(f"page_{index:03d}.{extension}", data)


_WRITERS = {"png": _write_png, "tiff": _write_tiff, "zip": _write_zip}


class PdfToImageConverter:
    """PDF → 位图：PNG / JPEG / JPEG2000 / 多页 TIFF。

    单页输出一张图；多页 PNG/JPEG/JPEG2000 无法装进单张图片，自动打 ZIP；
    TIFF 本身就是多页容器，直接写多页文件。
    """

    def __init__(
        self,
        zoom: float = 1.6,
        max_pages: int = 200,
        jpeg_quality: int = 90,
        jp2_lossless: bool = True,
    ) -> None:
        self._zoom = zoom
        self._max_pages = max_pages
        self._jpeg_quality = jpeg_quality
        self._jp2_lossless = jp2_lossless

    @guard_pdf
    def convert(self, context: ConversionContext) -> str | None:
        target = context.key.target.value
        if target not in ("png", "jpg", "jp2", "tiff"):
            raise ConversionError(f"不支持的图片目标格式: {target}")

        document = _pymupdf().open(context.source_path)
        try:
            _ensure_decryptable(document)
            count = _page_count(document, target, self._max_pages)
            if target == "tiff":
                pages = _render_pages(
                    document, self._zoom, count, context.abort_if_requested, context.progress
                )
                _write_tiff(pages, context.target_path)
                return None
            pages = _render_encoded_pages(
                document,
                self._zoom,
                count,
                target,
                self._jpeg_quality,
                self._jp2_lossless,
                context.abort_if_requested,
                context.progress,
            )
            if count == 1:
                first = next(pages, None)
                if first is None:
                    raise ConversionError("PDF 中没有可导出的页面")
                context.target_path.write_bytes(first)
                return None
            _write_zip(pages, context.target_path, target)
            return ".zip"
        finally:
            document.close()


def _ordered_page_text(blocks: list) -> str:
    """按空间阅读顺序重排文本块（多栏/乱序内容流），保持块内换行。"""
    from .reading_order import order_blocks

    elements: list[dict[str, object]] = []
    for block in blocks:
        if len(block) >= 7 and block[6] != 0:
            continue
        content = block[4] if len(block) > 4 else ""
        if not isinstance(content, str) or not content.strip():
            continue
        bbox = (float(block[0]), float(block[1]), float(block[2]), float(block[3]))
        elements.append({"bbox": bbox, "spans": [], "spanning": False, "block_text": content})
    if len(elements) <= 1:
        return "".join(str(element["block_text"]) for element in elements)
    ordered = order_blocks(elements)
    return "".join(str(element["block_text"]) for element in ordered)


class PdfToTextConverter:
    def __init__(self, scanned_fallback: ScannedPdfFallback | None = None) -> None:
        self._scanned_fallback = scanned_fallback

    @guard_pdf
    def convert(self, context: ConversionContext) -> None:
        # 文本层判定与逐页取文本共用同一次打开：原先先抽一遍全文、再为判定
        # 重开文档重抽一遍，等于把整份文本提取做了两次。
        with SourceTextCache(context.source_path) as cache:
            document = cache.document
            _ensure_decryptable(document)
            pages = []
            total = cache.page_count
            coverage = 0.0
            for index in range(total):
                context.abort_if_requested()
                pages.append(_ordered_page_text(cache.page_blocks(index)))
                coverage += page_image_coverage(document[index])
                context.progress((index + 1) * 100 / total if total else 100)
            text = "".join(pages)
            if not judge_text_layer(text, informative_chars(text), coverage, total):
                if self._scanned_fallback is not None:
                    self._scanned_fallback.convert(context)
                    return
                raise ConversionError(
                    "该 PDF 没有文本层（疑似扫描件或纯图片，或文本层只剩零星几个字）；"
                    "请先进行 OCR，或改用 PNG / TIFF / ZIP 导出"
                )
            context.target_path.write_text("\n\n".join(pages), encoding="utf-8")


# pdf2docx 用 OpenCV 轮廓检测圈出页面上的「图形区域」：区域内路径若全为横平竖直
# 的线就当表格，否则整块渲染成图片。电子发票是矢量绘制的（二维码模块、章文笔画
# 各是独立小图形），被轮廓检测切成 20+ 个区域，于是转 Word 后散成大量碎片小图
# （用户在 Word 里看到的就是「一堆乱码」）。
#
# 提高最小矢量尺寸阈值可让这些区域被判回表格线：发票样本图片数 25 → 2，
# 而 7 份真实样本的字符级召回**完全不变**（零内容损失）。
SVG_FILTER = {"min_svg_w": 10.0, "min_svg_h": 10.0}


@contextmanager
def _pdf2docx_progress(context: ConversionContext):
    """把 pdf2docx 的页级日志转成进度上报。

    pdf2docx 用 root logger 输出 `(%d/%d) Page %d`，分「解析页」与「创建页」
    两轮，两轮各自从 1 数到 N。直接映射会让进度先满再回退，因此按出现顺序
    切分阶段：解析占 0–50%，创建占 50–100%。
    """
    state = {"phase": 0, "last": 0, "seen_start": 0}

    class _Handler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            args = record.args
            if not (isinstance(args, tuple) and len(args) == 3):
                return
            index, count = args[0], args[1]
            if not isinstance(index, int) or not isinstance(count, int) or count <= 0:
                return
            if index == 1:
                # 第一轮是「解析页」，第二轮是「创建页」。
                state["seen_start"] += 1
                state["phase"] = 1 if state["seen_start"] >= 2 else 0
            base = 50 if state["phase"] == 1 else 0
            percent = min(base + int(index * 50 / count), 99)
            if percent > state["last"]:
                state["last"] = percent
                context.progress(percent)

    handler = _Handler()
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield
    finally:
        root.removeHandler(handler)


def _convert_range(
    pdf_path: str,
    target_docx: str,
    multi_column: bool,
    *,
    raw_exceptions: bool = True,
) -> None:
    """pdf2docx 转换一段页面。

    `raw_exceptions=True` 让单页解析失败直接抛出，而不是像默认那样只在日志里打
    「Ignore page N」随后把这一页静默丢掉——那等于用户拿到少一页的 Word 却毫无提示。
    抛出的错误由上层逐页修复。
    """
    from pdf2docx import Converter

    converter = Converter(pdf_path)
    options = dict(SVG_FILTER)
    if multi_column:
        options["parse_stream_table"] = False
    if raw_exceptions:
        options["raw_exceptions"] = True
    try:
        converter.convert(target_docx, start=0, end=None, **options)
    finally:
        converter.close()


def _convert_page_by_page(pdf_path: Path, target_docx: Path, multi_column: bool) -> None:
    """逐页转换并合并；pdf2docx 解析不了的单页改用固定版式落版，避免整页丢失。"""
    import tempfile

    from .docx_chunks import merge_docx, split_pdf
    from .pdf_fixed_layout import build_fixed_layout

    with tempfile.TemporaryDirectory(prefix="pdf-repair-") as folder:
        root = Path(folder)
        parts: list[Path] = []
        for index, single in enumerate(split_pdf(pdf_path, root, 1)):
            part = root / f"page_{index:05d}.docx"
            try:
                _convert_range(str(single), str(part), multi_column)
            except Exception:  # 单页解析失败是 pdf2docx 的已知缺陷
                logger.warning("第 %d 页 pdf2docx 解析失败，改用固定版式落版", index + 1)
                build_fixed_layout(single, part)
            parts.append(part)
        merge_docx(parts, target_docx)


def _convert_slice(pdf_slice: str, target_docx: str, multi_column: bool) -> None:
    """把单个切片转成 DOCX（进程池 worker，必须顶层可 pickle）。"""
    try:
        _convert_range(pdf_slice, target_docx, multi_column)
    except Exception:  # 切片里有坏页时逐页修复
        logger.warning("切片 %s 含解析失败页，改为逐页转换修复", Path(pdf_slice).name)
        _convert_page_by_page(Path(pdf_slice), Path(target_docx), multi_column)


def _dense_single_page_from_blocks(blocks) -> bool:
    """按文本块统计行数与非空白字符数，判定是否高密度单页。"""
    line_count = 0
    chars = 0
    for block in blocks:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = "".join(str(span.get("text") or "") for span in line.get("spans", []))
            compact = "".join(text.split())
            if compact:
                line_count += 1
                chars += len(compact)
    return line_count >= 100 or chars >= 1000


def _snapshot(target: Path) -> Path | None:
    """为之后可能要退回的产物留一份副本；复制失败不影响主流程。"""
    copy = target.with_name(f".{target.stem}.pre-ocr{target.suffix}")
    try:
        shutil.copy2(target, copy)
    except OSError:
        logger.debug("留存可编辑稿副本失败", exc_info=True)
        return None
    return copy


def _restore(copy: Path, target: Path) -> None:
    copy.replace(target)


class PdfToDocxConverter:
    """PDF → Word。

    pdf2docx 逐页版面还原，单进程约 0.9 秒/页；本项目按页切片丢给多进程并行后，
    16 逻辑核实测 100 页文本层约 13 秒（6 进程）、911 页 111 MB 约 110 秒。
    数字与复现命令见 `docs/baselines/README.md` §17 / `tools/bench_perf.py`。
    """

    def __init__(
        self,
        scanned_fallback: ScannedPdfFallback | None = None,
        max_pages: int = 1500,
        max_scanned_pages: int = 500,
        docx_page_counter: Callable[[Path], int | None] | None = None,
    ) -> None:
        self._scanned_fallback = scanned_fallback
        self._max_pages = max_pages
        self._max_scanned_pages = max_scanned_pages
        self._docx_page_counter = docx_page_counter

    def _guard_page_count(self, path: Path, scanned: bool) -> int:
        cache = active_cache_for(path)
        if cache is not None:
            count = cache.page_count
        else:
            pymupdf = _pymupdf()
            document = pymupdf.open(path)
            try:
                count = document.page_count
            finally:
                document.close()
        # 实测速率（超限提示用）：文本层分块并行后约 0.15 秒/页（16 核 6 进程，
        # 911 页 110 秒、100 页 13 秒，重页文档会偏慢，这里取保守值）；扫描件走 OCR
        # 约 4.1 秒/页（OCR 单页已占满多核，并行不提速）。
        if scanned:
            limit = self._max_scanned_pages
            rate = 4.1
            path_hint = "扫描件需逐页 OCR"
        else:
            limit = self._max_pages
            rate = 0.15
            path_hint = "Word 还原需逐页解析版面"
        if count > limit:
            minutes = count * rate / 60
            raise ConversionError(
                f"该 PDF 共 {count} 页，超出单次转 Word 的上限 {limit} 页。"
                f"{path_hint}，按本机实测速率约需 {minutes:.0f} 分钟；"
                "建议先拆分后转换，或改用 PDF → Markdown / 纯文本（快 10 倍以上）"
            )
        return count

    @guard_pdf
    def convert(self, context: ConversionContext) -> None:
        # 源 PDF 全程只开一次：入口的加密探测、文本层判定、页数、版面画像与
        # 双栏判定共享同一个缓存对象，保真链各 pass 也通过线程局部变量复用它
        # （实测整份 get_text("dict") 约 80 ms/页，重复打开并重解析是主要浪费）。
        with SourceTextCache(context.source_path) as cache, activate(cache):
            _ensure_decryptable(cache.document)
            scanned = not has_usable_text_layer(context.source_path)
            source_pages = self._guard_page_count(context.source_path, scanned)
            # 三段式：事实采集 → 纯函数决策 → 按计划执行。
            from .fidelity import profile_document
            from .fidelity.decision import decide

            facts = self._collect_facts(context, source_pages, scanned)
            # 扫描件不画像：画像只服务于引擎选择，扫描件直接走 OCR 回退。
            ir = None if facts.scanned else profile_document(context.source_path)
            plan = decide(facts, ir)
            logger.info("PDF→DOCX 计划：%s（%s）", plan.route.value, plan.reason)

            metrics: dict[str, int | None] = {}
            outcome, engine = self._run_plan(context, ir, plan, source_pages, metrics=metrics)
            self._finish(context, ir, outcome, engine, source_pages, metrics=metrics)
            self._report_artifact(context, source_pages, metrics)

    def _finish(
        self,
        context: ConversionContext,
        ir: DocumentIR | None,
        outcome: str,
        engine: EngineKind,
        source_pages: int,
        *,
        metrics: dict[str, int | None] | None = None,
    ) -> None:
        """保真链与页数/版面守护；入口事实已在缓存内采集完毕。

        用户显式选择可编辑（flow）时不做页数回退：页数可能多于源文件，以可编辑优先。
        自动模式先看初稿页数；初稿不一致时先跑完除公式识别外的全部修复，再过页数与
        版面质量门，仍不达标才回退保留原版式——修复分页的步骤（行距、源行锁定）本身
        就在保真链里，只看初稿会把修复后能达标的可编辑稿一并换掉。达标的稿子才做公式
        识别；识别若改变了分页，退回识别前的稿子。
        """
        from .fidelity import FidelityChain, FidelityContext

        # 扫描件路线不画像（ir 为 None），且在 _run_plan 里就已定稿返回。
        if outcome == _PLAN_DONE or ir is None:
            return
        fixed_start = outcome == _PLAN_FIXED
        editable_only = context.layout is LayoutMode.FLOW

        chain = FidelityChain()
        fidelity = FidelityContext(
            docx_path=context.target_path,
            source_pdf=context.source_path,
            ir=ir,
            engine=engine,
        )
        # verified：初稿页数一致的那条路线在保真链之后还要做一次最终质量门。
        verified = False
        if fixed_start or editable_only:
            results = chain.run(fidelity)
        else:
            # pdf2docx 每页一个 nextPage 分节，满页时分节承载空段落会溢出成空白页；
            # 计页前先把这类空段落压到最小高度（专利样本 17→16 的唯一多余页）。
            try:
                from .section_marks import normalize_pdf2docx_sections

                compacted, removed_spacers = normalize_pdf2docx_sections(context.target_path)
                if compacted or removed_spacers:
                    logger.info(
                        "分节区整理：压缩空段落 %d 个，移除空白衬底图 %d 个",
                        compacted,
                        removed_spacers,
                    )
            except Exception:  # 整理失败不应阻断转换，页数守护仍会兜底
                logger.debug("分节区整理失败", exc_info=True)

            counter = self._docx_page_counter
            if counter is None:
                from .page_guard import rendered_docx_page_count

                counter = rendered_docx_page_count
            draft_pages = counter(context.target_path)
            if metrics is not None:
                metrics["output_pages"] = draft_pages
            if draft_pages is None or draft_pages == source_pages:
                # 初稿页数一致（或本机无法核验）：按原顺序跑完整条保真链。
                results = chain.run(fidelity)
                verified = draft_pages is not None
            else:
                results = chain.run(fidelity, include_deferred=False)
                # 修复后先过页数与版面质量门：达标才值得花时间做公式识别。
                status = self._enforce_page_count(
                    context, source_pages, quality_gate=True, metrics=metrics
                )
                if status in {"fixed", "raster"}:
                    context.progress(99)
                    return
                pre_ocr = _snapshot(context.target_path) if status == "matched" else None
                pre_ocr_pages: int | None = source_pages if pre_ocr is not None else None
                if pre_ocr is not None:
                    logger.info(
                        "初稿 %d 页与源 PDF 的 %d 页不一致，保真链修复后已达标，保留可编辑结果",
                        draft_pages,
                        source_pages,
                    )
                try:
                    results += chain.run_deferred(fidelity)
                    if pre_ocr is None:
                        # 没能留下副本：按原规则以页数为准。
                        self._enforce_page_count(context, source_pages, metrics=metrics)
                    else:
                        # 推迟的公式识别排在源行锁定之后，识别出的公式段落可能不再适配分页。
                        # 页数被改变时退回识别前已达标的可编辑稿，不退回文本框。
                        pages = counter(context.target_path)
                        if metrics is not None:
                            metrics["output_pages"] = pages
                        if pages is not None and pages != source_pages:
                            _restore(pre_ocr, context.target_path)
                            logger.info("公式识别改变了分页，已退回公式识别前的可编辑结果")
                            if metrics is not None:
                                metrics["output_pages"] = pre_ocr_pages
                finally:
                    if pre_ocr is not None:
                        pre_ocr.unlink(missing_ok=True)

        changed = {result.pass_name: result.changed for result in results if result.changed}
        if changed:
            logger.info("保真链改写：%s", changed)
        if fixed_start:
            # 固定版式结果在保真链后再核验一次。
            self._enforce_page_count(context, source_pages, fixed_already=True, metrics=metrics)
        elif verified:
            # 最终保真链可能改变行距/断行；即使页数仍一致，也要在默认自动模式下
            # 做一次保守版面质量门。用户显式选择流式时尊重其可编辑优先选择。
            status = self._enforce_page_count(
                context, source_pages, quality_gate=True, metrics=metrics
            )
            if status in {"fixed", "raster"}:
                context.progress(99)

    def _collect_facts(
        self, context: ConversionContext, source_pages: int, scanned: bool
    ) -> DocxFacts:
        """采集决策事实；只有单页才做密度与多栏探测，避免大文档无谓读全文。"""
        from .fidelity.decision import DocxFacts as _DocxFacts

        dense_single = False
        multi_column = False
        if source_pages == 1:
            dense_single = self._is_dense_single_page(context.source_path)
            multi_column = dense_single and self._is_multi_column(context.source_path)
        try:
            size_mb = context.source_path.stat().st_size / (1024 * 1024)
        except OSError:
            size_mb = 0.0
        return _DocxFacts(
            source_pages=source_pages,
            scanned=scanned,
            fixed_requested=self._use_fixed_layout(context),
            auto_mode=context.layout is None,
            file_size_mb=size_mb,
            dense_single_page=dense_single,
            multi_column=multi_column,
        )

    def _run_plan(
        self,
        context: ConversionContext,
        ir: DocumentIR | None,
        plan: DocxPlan,
        source_pages: int,
        *,
        metrics: dict[str, int | None] | None = None,
    ) -> tuple[str, EngineKind]:
        """按计划执行一条路线；返回（_PLAN_* 结果, 实际引擎类型）。"""
        from .fidelity import EngineKind
        from .fidelity.decision import Route

        engine = EngineKind.COORDINATE if plan.route is Route.COORDINATE else EngineKind.PDF2DOCX

        if plan.route is Route.SCANNED:
            if self._scanned_fallback is None:
                raise ConversionError(
                    "该 PDF 是扫描件（无文本层），无法转为可编辑 Word；请先用 OCR 或改用图片导出"
                )
            self._scanned_fallback.convert(context)
            if context.target_path.exists():
                # OCR 已经给出可编辑结果：即使页数略超也保留编辑能力，不许再覆盖成整页图片。
                self._enforce_page_count(
                    context, source_pages, allow_degrade=False, metrics=metrics
                )
            return _PLAN_DONE, engine

        if plan.route is Route.FIXED:
            # 「保留原始版式」是用户的**显式选择**，优先于引擎启发式：票据坐标重建虽然能给出
            # 可编辑表格，但页数会随表格撑高漂移（1 页回执转出 2 页），与该模式的承诺冲突。
            from .pdf_fixed_layout import build_fixed_layout

            logger.info("PDF→DOCX 使用固定版式引擎（页数严格对齐）")
            build_fixed_layout(
                context.source_path,
                context.target_path,
                progress=context.progress,
                should_abort=context.should_abort,
            )
            self._enforce_page_count(context, source_pages, fixed_already=True, metrics=metrics)
            context.progress(99)
            return _PLAN_DONE, engine

        if plan.route is Route.COORDINATE:
            from .pdf_form_layout import convert_form_document

            try:
                convert_form_document(context)
            except Exception:  # 坐标重建失败不应阻断转换，回退到 pdf2docx
                logger.warning("票据按坐标重建失败，回退 pdf2docx", exc_info=True)
                engine = EngineKind.PDF2DOCX
                self._convert_pdf2docx(context, ir)
            return _PLAN_FLOW, engine

        if plan.route is Route.FIXED_GUARD:
            from .page_guard import _fallback_fixed, rendered_docx_page_count

            logger.info("跳过流式试错，直接定位式落版：%s", plan.reason)
            if _fallback_fixed(
                context.source_path,
                context.target_path,
                source_pages,
                self._docx_page_counter or rendered_docx_page_count,
                reason=plan.reason,
                on_pages=(
                    (lambda pages: metrics.__setitem__("output_pages", pages))
                    if metrics is not None
                    else None
                ),
            ):
                context.progress(99)
                return _PLAN_DONE, engine
            logger.warning("保守固定落版失败，回退流式引擎（%s）", plan.reason)
            self._convert_pdf2docx(context, ir)
            return _PLAN_FLOW, engine

        if plan.route is Route.FIXED_LAYOUT:
            from .page_guard import _fallback_fixed, rendered_docx_page_count
            from .pdf_fixed_layout import build_fixed_layout

            logger.info("单页高密度多栏优先尝试可重排/混合渲染，避免整份文本框落版")
            if _fallback_fixed(
                context.source_path,
                context.target_path,
                source_pages,
                self._docx_page_counter or rendered_docx_page_count,
                reason=plan.reason,
                on_pages=(
                    (lambda pages: metrics.__setitem__("output_pages", pages))
                    if metrics is not None
                    else None
                ),
            ):
                context.progress(99)
                return _PLAN_DONE, engine
            logger.warning("自动可重排/混合兜底失败，退回定位式固定版式")
            build_fixed_layout(
                context.source_path,
                context.target_path,
                progress=context.progress,
                should_abort=context.should_abort,
            )
            return _PLAN_FIXED, engine

        self._convert_pdf2docx(context, ir)
        return _PLAN_FLOW, engine

    def _enforce_page_count(
        self,
        context: ConversionContext,
        source_pages: int,
        *,
        fixed_already: bool = False,
        quality_gate: bool = False,
        allow_degrade: bool = True,
        metrics: dict[str, int | None] | None = None,
    ) -> str:
        from .page_guard import enforce_page_count

        def record_rendered(rendered: int | None) -> None:
            if metrics is not None:
                metrics["output_pages"] = rendered

        return enforce_page_count(
            context.source_path,
            context.target_path,
            source_pages,
            self._docx_page_counter,
            fixed_already=fixed_already,
            quality_gate=quality_gate,
            allow_degrade=allow_degrade,
            on_rendered=record_rendered if metrics is not None else None,
        )

    def _report_artifact(
        self,
        context: ConversionContext,
        source_pages: int,
        metrics: dict[str, int | None],
    ) -> None:
        """产物定稿后上报形态摘要；页数复用守护已测结果，不为上报额外调用计数器/Office。"""
        from .docx_structure import artifact_info_from_docx

        try:
            info = artifact_info_from_docx(
                context.target_path,
                source_pages=source_pages,
                output_pages=metrics.get("output_pages"),
            )
            if info is not None:
                context.publish_artifact(info)
        except Exception:  # 展示信息绝不能反过来让已成功的转换失败
            logger.warning("统计 PDF→Word 产物形态失败", exc_info=True)

    def _use_fixed_layout(self, context: ConversionContext | None = None) -> bool:
        """是否走「保留原始版式」引擎。

        优先级：任务自带的模式（UI 二选一）> 环境变量 `CONVERT_PDF_FIXED_LAYOUT`。
        """
        from .pdf_fixed_layout import is_enabled

        if context is not None and context.layout is not None:
            return context.layout is LayoutMode.FIXED
        return is_enabled()

    def _convert_pdf2docx(self, context: ConversionContext, ir) -> None:
        """通用引擎：pdf2docx 生成初稿；所有修复交给统一保真链。"""
        from .docx_chunks import (
            AUTO_CHUNK_SIZE_PAGES,
            AUTO_CHUNK_THRESHOLD_PAGES,
            CHUNK_SIZE_PAGES,
            CHUNK_THRESHOLD_PAGES,
            page_count,
            slice_size_for,
        )

        # 超大文档按页切片：pdf2docx 的版面分析随页数超线性变慢（911 页跑 4 分钟
        # 仍未进入逐页转换），切片后可按块推进、按块超时，耗时可估。
        # 中等篇幅（30 页起）也切片并行：论文类 PDF 常有单页几十秒的慢页，
        # 分块后整份耗时除以并发数（实测 50 页从 12 分钟降到 1 分钟内量级）。
        total_pages = page_count(context.source_path)
        if total_pages > CHUNK_THRESHOLD_PAGES:
            self._convert_pdf2docx_chunked(context, CHUNK_SIZE_PAGES)
            context.progress(99)
            return
        if total_pages >= AUTO_CHUNK_THRESHOLD_PAGES:
            size = slice_size_for(context.source_path, AUTO_CHUNK_SIZE_PAGES)
            logger.info("%d 页文档按 %d 页切片并行转换", total_pages, size)
            self._convert_pdf2docx_chunked(context, size)
            context.progress(99)
            return

        # 双栏文档的无框「表格」解析会把两栏正文误判成大量表格，必须先关掉；
        # 线框表格解析（parse_lattice_table）保持不变。
        multi_column = self._is_multi_column(context.source_path)
        del ir  # 画像已用于引擎选择；pdf2docx 的栏判定沿用既有可靠逻辑
        # 矢量图形组（电子发票的椭圆监制章）先整体栅格化：否则 pdf2docx 的
        # 轮廓检测会把章切成几十块碎片插入 Word（用户看到一堆红色乱码）。
        # 预处理产物放在本次转换的临时目录内，转换结束一并清理，不在系统临时目录残留。
        with tempfile.TemporaryDirectory(prefix="pdf-preprocess-") as preprocess_dir:
            source = self._rasterized_source(context.source_path, Path(preprocess_dir))
            try:
                with _pdf2docx_progress(context):
                    _convert_range(str(source), str(context.target_path), multi_column)
            except Exception:  # 单页坏页不应让整份转换失败
                logger.warning("PDF 存在 pdf2docx 解析失败的页，改为逐页转换修复", exc_info=True)
                with _pdf2docx_progress(context):
                    _convert_page_by_page(source, context.target_path, multi_column)
        context.progress(99)

    def _convert_pdf2docx_chunked(
        self, context: ConversionContext, chunk_size: int | None = None
    ) -> None:
        """超页数文档：切片 → 逐块 pdf2docx（可并行）→ 合并，进度按块上报。"""
        from .docx_chunks import (
            CHUNK_SIZE_PAGES,
            chunk_pages,
            default_chunk_workers,
            merge_docx,
            split_pdf,
        )

        multi_column = self._is_multi_column(context.source_path)
        with tempfile.TemporaryDirectory(prefix="pdf-chunks-") as folder:
            root = Path(folder)
            source = self._rasterized_source(context.source_path, root)
            slices = split_pdf(source, root, chunk_pages(chunk_size or CHUNK_SIZE_PAGES))
            workers = default_chunk_workers()
            total = len(slices)
            docx_parts = [root / f"chunk_{index:03d}.docx" for index in range(1, total + 1)]
            context.abort_if_requested()
            if workers > 1 and total > 1:
                from concurrent.futures import ProcessPoolExecutor, as_completed
                from concurrent.futures.process import BrokenProcessPool

                pool = ProcessPoolExecutor(max_workers=min(workers, total))
                futures: dict = {}
                try:
                    futures = {
                        pool.submit(_convert_slice, str(slice_path), str(part), multi_column): index
                        for index, (slice_path, part) in enumerate(
                            zip(slices, docx_parts, strict=True), start=1
                        )
                    }
                    for done, future in enumerate(as_completed(futures), start=1):
                        future.result()  # 单块失败直接抛出，由上层按转换失败处理
                        logger.info("分块转换 %d/%d 完成", done, total)
                        context.progress(int(done * 95 / total))
                except TaskCancelledError:
                    # 取消时不再等待所有切片跑完：撤销排队任务并终止运行中的子进程。
                    self._cancel_chunk_pool(pool, futures)
                    raise
                except (BrokenProcessPool, MemoryError, OSError) as error:
                    # 内存吃紧时多个 pdf2docx 进程会被系统杀掉（Windows 上表现为
                    # BrokenProcessPool）。并行只是提速手段，不能成为失败原因：
                    # 清掉半成品后按单进程顺序重跑一遍。
                    pool.shutdown(wait=False, cancel_futures=True)
                    logger.warning("分块并行失败（%s），改单进程顺序转换", error)
                    for part in docx_parts:
                        part.unlink(missing_ok=True)
                    context.abort_if_requested()
                    self._convert_slices_serial(slices, docx_parts, multi_column, context)
                else:
                    pool.shutdown(wait=True)
            else:
                self._convert_slices_serial(slices, docx_parts, multi_column, context)
            context.abort_if_requested()
            merge_docx(docx_parts, context.target_path)

    @staticmethod
    def _cancel_chunk_pool(pool, futures: dict) -> None:
        """取消分块转换：撤销排队 future、终止正在跑的子进程并立即返回。"""
        for future in futures:
            future.cancel()
        processes = getattr(pool, "_processes", None) or {}
        for process in list(processes.values()):
            try:
                process.terminate()
            except Exception:  # pragma: no cover - 子进程已退出/平台差异
                logger.debug("终止分块子进程失败", exc_info=True)
        pool.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def _convert_slices_serial(
        slices: list[Path],
        docx_parts: list[Path],
        multi_column: bool,
        context: ConversionContext,
    ) -> None:
        total = len(slices)
        for index, (slice_path, part) in enumerate(zip(slices, docx_parts, strict=True), start=1):
            _convert_slice(str(slice_path), str(part), multi_column)
            logger.info("分块转换 %d/%d 完成（%s）", index, total, slice_path.name)
            context.progress(int(index * 95 / total))

    @staticmethod
    def _rasterized_source(source: Path, output_dir: Path | None = None) -> Path:
        """返回预处理后的 PDF（矢量组 / 海量小图片已栅格化）；无需处理时返回原文件。

        预处理产物写入 ``output_dir``，由调用方的临时目录统一清理。
        """
        from .image_flatten import flatten_images
        from .vector_raster import rasterize_vector_groups

        current = source
        try:
            rasterized = rasterize_vector_groups(current, output_dir=output_dir)
        except Exception:  # 栅格化失败不应阻断转换
            logger.warning("矢量图形组栅格化失败，按原文件转换", exc_info=True)
        else:
            if rasterized is not None:
                current = rasterized
        try:
            flattened = flatten_images(current, output_dir=output_dir)
        except Exception:  # 聚块失败同样不阻断转换
            logger.warning("图片聚块栅格化失败，按当前文件转换", exc_info=True)
        else:
            if flattened is not None:
                logger.info("图片密集页已聚块栅格化：%s", source.name)
                current = flattened
        return current

    @staticmethod
    def _is_dense_single_page(path: Path) -> bool:
        """高密度单页门槛：至少 100 条文本行或 1000 个非空白字符。

        简单单页双栏（每栏几行）仍交给流式处理，只有统计公报/指标解释这类
        整版多栏信息图式文档才回退定位式，避免误伤测试与普通双栏短页。
        """
        cache = active_cache_for(path)
        if cache is not None:
            if cache.page_count != 1:
                return False
            blocks = cache.page_dict(0).get("blocks", [])
            return _dense_single_page_from_blocks(blocks)
        pymupdf = _pymupdf()
        document = pymupdf.open(path)
        try:
            if document.page_count != 1:
                return False
            page = document[0]
            return _dense_single_page_from_blocks(page.get_text("dict").get("blocks", []))
        finally:
            document.close()

    @staticmethod
    def _is_multi_column(path: Path) -> bool:
        """任一页呈明显双栏即视为双栏文档（列表、跨栏元素不影响判定）。"""
        from .reading_order import looks_multi_column

        cache = active_cache_for(path)
        if cache is not None:
            for index in range(cache.page_count):
                page = cache.document[index]
                # 用 line 级左边缘：block 级常被同一行的左右栏合并，丢失双峰。
                lines = [
                    {"bbox": line["bbox"]}
                    for block in cache.page_dict(index)["blocks"]
                    if block.get("type") == 0
                    for line in block.get("lines", [])
                ]
                if looks_multi_column(lines, page.rect.width):
                    return True
            return False
        pymupdf = _pymupdf()
        document = pymupdf.open(path)
        try:
            for page in document:
                # 用 line 级左边缘：block 级常被同一行的左右栏合并，丢失双峰。
                lines = [
                    {"bbox": line["bbox"]}
                    for block in page.get_text("dict")["blocks"]
                    if block.get("type") == 0
                    for line in block.get("lines", [])
                ]
                if looks_multi_column(lines, page.rect.width):
                    return True
        finally:
            document.close()
        return False
