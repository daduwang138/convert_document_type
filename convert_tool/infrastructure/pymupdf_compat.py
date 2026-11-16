"""PyMuPDF 导入兼容：优先 `pymupdf`，旧包名 `fitz` 作为回退。"""

from __future__ import annotations


def load_pymupdf():
    try:
        import pymupdf

        return pymupdf
    except ImportError:
        import fitz

        return fitz
