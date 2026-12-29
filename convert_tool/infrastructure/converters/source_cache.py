"""源 PDF 单次打开与按预算缓存的解析结果。

为什么需要：PDF→DOCX 一条链路上，源 PDF 会被反复打开并整份重解析——入口的
文本层判定、版面画像、双栏判定各开一次，保真链里 font / spaces / page_header /
vertical_text / text_rescue / flow_lines / formula_ocr 又各自 ``open`` 一次。
实测（31 页矢量密集 arXiv 样本）单次整份 ``get_text("dict")`` 约 2.5 秒，
而 ``open()`` 本身只要 0.02 秒：真正贵的是文本解析，不是打开文件。

本模块把「打开一次 + 解析结果复用」收敛成一个对象，并给缓存加**字节预算**：
实测整份 ``dict`` 约 0.08–3.2 MB/页（病历 0.075 MB、arXiv 最高 3.2 MB），
911 页无界缓存会到 GB 级，因此超出预算的页面不进缓存、按需现解析——大文档
行为与改造前一致，不会引入内存回归。

只缓存**解析结果**（dict / rawdict / text），不缓存 PyMuPDF ``Page`` 对象：
``Page`` 绑定打开的文档，跨 pass 长期持有会拖住整份文件的资源。
"""

from __future__ import annotations

import contextlib
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from convert_tool.infrastructure.document_ir import CharBox, chars_from_rawdict
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

#: 缓存的解析结果总字节上限。超过后不再缓存新页面（大文档退化为现解析）。
DEFAULT_BUDGET_BYTES = 192 * 1024 * 1024

#: 单页解析结果超过该值就不缓存：说明这一页异常巨大，缓存它得不偿失。
_MAX_SINGLE_PAGE_BYTES = 64 * 1024 * 1024


def estimate_bytes(value: Any) -> int:
    """估算嵌套结构占用的内存字节数（按对象身份去重，共享子对象只算一次）。

    只做一次线性遍历，代价远低于重新解析页面；精度足够用于预算控制。
    """
    seen: set[int] = set()
    total = 0
    stack: list[Any] = [value]
    while stack:
        item = stack.pop()
        marker = id(item)
        if marker in seen:
            continue
        seen.add(marker)
        total += sys.getsizeof(item, 0)
        if isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (list, tuple, set, frozenset)):
            stack.extend(item)
    return total


class SourceTextCache:
    """一次转换期间共享的源 PDF 解析缓存。

    用法::

        with SourceTextCache(path) as cache:
            cache.page_count
            cache.page_dict(0)

    未缓存的页面照常现解析，因此任何调用方拿到的都是等价结果，只是更快。
    """

    def __init__(self, path: Path, *, budget_bytes: int = DEFAULT_BUDGET_BYTES) -> None:
        self._path = Path(path)
        self._budget = max(0, int(budget_bytes))
        self._document: Any = None
        self._page_count: int | None = None
        self._dicts: dict[int, dict] = {}
        self._rawdicts: dict[int, dict] = {}
        self._texts: dict[int, str] = {}
        self._blocks: dict[int, list] = {}
        self._full_text: str | None = None
        self._used = 0

    # ---- 生命周期 ------------------------------------------------------- #

    def __enter__(self) -> SourceTextCache:
        self.open()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def open(self) -> SourceTextCache:
        if self._document is None:
            self._document = load_pymupdf().open(str(self._path))
        return self

    def page_chars(self, index: int) -> tuple[CharBox, ...]:
        """第 index 页的统一字符单元（文本层精确字符框与基线；仅供 IR 后续步骤使用）。"""
        return chars_from_rawdict(self.page_rawdict(index))

    def close(self) -> None:
        document, self._document = self._document, None
        self._dicts.clear()
        self._rawdicts.clear()
        self._texts.clear()
        self._blocks.clear()
        self._full_text = None
        self._used = 0
        if document is not None:
            document.close()

    @property
    def path(self) -> Path:
        return self._path

    @property
    def document(self) -> Any:
        """已打开的 PyMuPDF 文档；仅供需要页面对象的几何类调用使用。"""
        return self.open()._document

    # ---- 事实 ----------------------------------------------------------- #

    @property
    def page_count(self) -> int:
        if self._page_count is None:
            self._page_count = int(self.document.page_count)
        return self._page_count

    @property
    def needs_pass(self) -> bool:
        return bool(getattr(self.document, "needs_pass", False))

    @property
    def cached_bytes(self) -> int:
        """已用预算，便于诊断与测试断言。"""
        return self._used

    # ---- 解析结果 ------------------------------------------------------- #

    def _admit(self, value: Any) -> bool:
        """预算允许时记账并返回 True；否则不缓存。"""
        size = estimate_bytes(value)
        if size > _MAX_SINGLE_PAGE_BYTES or self._used + size > self._budget:
            return False
        self._used += size
        return True

    def page_dict(self, index: int) -> dict:
        """第 ``index`` 页的 ``get_text("dict")`` 结果。"""
        cached = self._dicts.get(index)
        if cached is not None:
            return cached
        value = self.document[index].get_text("dict")
        if self._admit(value):
            self._dicts[index] = value
        return value

    def page_rawdict(self, index: int) -> dict:
        """第 ``index`` 页的 ``get_text("rawdict")`` 结果（含逐字符信息）。"""
        cached = self._rawdicts.get(index)
        if cached is not None:
            return cached
        value = self.document[index].get_text("rawdict")
        if self._admit(value):
            self._rawdicts[index] = value
        return value

    def page_text(self, index: int) -> str:
        """第 ``index`` 页的 ``get_text("text")`` 结果。"""
        cached = self._texts.get(index)
        if cached is not None:
            return cached
        value = self.document[index].get_text("text")
        if self._admit(value):
            self._texts[index] = value
        return value

    def page_blocks(self, index: int) -> list:
        """第 ``index`` 页的 ``get_text("blocks")`` 结果（带 bbox 的文本块）。"""
        cached = self._blocks.get(index)
        if cached is not None:
            return cached
        value = self.document[index].get_text("blocks")
        if self._admit(value):
            self._blocks[index] = value
        return value

    def full_text(self) -> str:
        """整份文档的纯文本（按页拼接）。"""
        if self._full_text is None:
            self._full_text = "".join(self.page_text(index) for index in range(self.page_count))
        return self._full_text

    def iter_dicts(self, limit: int | None = None):
        """按页产出 ``dict``；``limit`` 限制最多取前多少页。"""
        total = self.page_count if limit is None else min(self.page_count, limit)
        for index in range(total):
            yield self.page_dict(index)


#: 当前线程正在使用的源 PDF 缓存。
#:
#: 转换器实例在进程内共享、会被多个并发任务同时调用，缓存不能挂在实例上；
#: 而各 pass 的公开签名（``f(docx, source_pdf)``）已被测试与门面大量引用，
#: 逐个加参数会破坏契约。用线程局部变量让「本次转换的缓存」对当前线程可见，
#: 调用方无需改签名：拿不到缓存时退回自己打开文档，行为与改造前一致。
_ACTIVE = threading.local()


@contextlib.contextmanager
def activate(cache: SourceTextCache) -> Iterator[SourceTextCache]:
    """在当前线程内启用 ``cache``；退出时恢复原先的缓存（支持嵌套）。"""
    previous = getattr(_ACTIVE, "cache", None)
    _ACTIVE.cache = cache
    try:
        yield cache
    finally:
        _ACTIVE.cache = previous


def active_cache() -> SourceTextCache | None:
    """当前线程启用的源 PDF 缓存；没有时返回 None。"""
    return getattr(_ACTIVE, "cache", None)


def active_cache_for(path: Path) -> SourceTextCache | None:
    """当前线程里针对 ``path`` 的缓存；路径不一致时返回 None（不误用）。"""
    cache = active_cache()
    if cache is None:
        return None
    try:
        same = Path(path).resolve() == cache.path.resolve()
    except OSError:  # pragma: no cover - 路径解析失败时按不匹配处理
        return None
    return cache if same else None
