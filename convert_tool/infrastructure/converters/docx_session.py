"""保真链共用的一次性 DOCX 会话。

背景：保真链上 11 个 pass 各自 `Document(path)` → 改 → `save(path)`。同一份 DOCX
被反复解包 / 重打包，25 MB 的 100 页产物要 7.3 秒，180 MB 的 911 页产物要 40 秒以上，
全都花在 zip 读写而不是修复本身。

这里提供两个小函数，让每个 pass 既能**按路径独立调用**（单元测试、脚本），也能接收
**已打开的 Document**（`FidelityChain` 统一加载、统一落盘）：

    document, owned = load_docx(target)
    ... 改动 ...
    commit_docx(document, target, owned=owned)

`owned=True` 表示这份 Document 由本函数打开，需要自己负责保存；共享会话下为 False，
由调用方在全部 pass 结束后保存一次。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject

#: 保真链各 pass 的入参类型：路径（独立调用）或已打开的 Document（共享会话）
type DocxTarget = Path | DocumentObject


def load_docx(target: Path | DocumentObject) -> tuple[DocumentObject, bool]:
    """打开或直传 DOCX。返回 (document, 是否由本函数打开)。"""
    from docx import Document as open_document
    from docx.document import Document as DocumentObject

    if isinstance(target, DocumentObject):
        return target, False
    return open_document(str(target)), True


def commit_docx(document: DocumentObject, target: Path | DocumentObject, *, owned: bool) -> None:
    """只有自己打开的 Document 才落盘；共享会话交给 FidelityChain 统一保存。"""
    if owned:
        document.save(str(target))


def docx_target_type() -> type:
    """给 `isinstance` 用的 Document 类（避免在模块顶层导入 python-docx）。"""
    from docx.document import Document as DocumentObject

    return DocumentObject


def is_open_document(target: object) -> bool:
    from docx.document import Document as DocumentObject

    return isinstance(target, DocumentObject)


def target_path(target: Path | DocumentObject) -> Path | None:
    """目标若是路径则返回它，若是已打开的 Document 则返回 None。"""
    return None if is_open_document(target) else Path(target)  # type: ignore[arg-type]
