"""矢量图栅格化的防护：图形组过多时必须跳过，不能把转换拖死。

背景：`rasterize_vector_groups` 会用 redaction 移除原矢量再贴回位图。逐组
`apply_redactions` 在图形密集页上是平方级开销——实测一份 34 页 arXiv 论文卡了
17 分钟（该步不设上限）。现在加了「每页/整份上限 + 全局时间预算 + 按页批量
redact」，这份测试锁住「超上限直接跳过」这条底线。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_skips_when_too_many_groups(monkeypatch):
    import convert_tool.infrastructure.converters.vector_raster as module

    class _Rect:
        width = height = 20.0

        def __mul__(self, other):  # 面积计算用 width * height
            return 400.0

    # 每页 5 个图形组，超过单页上限（2）
    monkeypatch.setattr(module, "_group_rects", lambda page: [_Rect() for _ in range(5)])
    monkeypatch.setattr(module, "load_pymupdf", lambda: _FakePymupdf())

    assert module.rasterize_vector_groups(Path("dummy.pdf")) is None


def test_skips_when_no_groups(monkeypatch):
    import convert_tool.infrastructure.converters.vector_raster as module

    monkeypatch.setattr(module, "_group_rects", lambda page: [])
    monkeypatch.setattr(module, "load_pymupdf", lambda: _FakePymupdf())

    assert module.rasterize_vector_groups(Path("dummy.pdf")) is None


class _FakePage:
    rect = type("R", (), {"width": 600.0, "height": 800.0})()


class _FakeDocument:
    page_count = 3

    def __getitem__(self, index):
        return _FakePage()

    def close(self):
        return None


class _FakePymupdf:
    def open(self, path):
        return _FakeDocument()
