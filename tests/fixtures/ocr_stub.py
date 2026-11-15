from __future__ import annotations

from types import SimpleNamespace


class DisabledWindowsOcr:
    """测试替身：让工厂认为 Windows 内置 OCR 不可用。"""

    def __init__(self, storage=None, render_zoom: float = 2.0) -> None:
        self.status = SimpleNamespace(
            available=False, reason="测试禁用 Windows OCR", engine="none"
        )

    def recognize(self, document):
        raise AssertionError("禁用状态下不应执行识别")


def disable_windows_ocr(monkeypatch, module) -> None:
    monkeypatch.setattr(module, "WindowsMediaOcrEngine", DisabledWindowsOcr)
