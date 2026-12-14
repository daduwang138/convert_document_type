"""TableFormer 接线的单元测试：不依赖权重（权重 185 MB 默认不入库）。

覆盖三件事：OTSL 序列还原网格（含预处理转置的还原）、跨行跨列跨度、默认关闭时的降级。
"""

from __future__ import annotations

import pytest

from convert_tool.infrastructure.tables import tableformer
from convert_tool.infrastructure.tables.image_table import CellText
from convert_tool.infrastructure.tables.tableformer import (
    _boundaries,
    _build_grid,
    _cluster_1d,
    _index_of,
)

F = 5  # fcel
N = 9  # nl
U = 7  # ucel


def test_build_grid_transposes_back() -> None:
    """2 行 3 列的表在预处理转置后是 3 行 2 列，解码后必须转回来。"""
    sequence = [F, F, N, F, F, N, F, F, N]
    slots, rows, columns = _build_grid(sequence)
    assert (rows, columns) == (2, 3)
    assert {(slot.row, slot.column) for slot in slots} == {
        (0, 0),
        (0, 1),
        (0, 2),
        (1, 0),
        (1, 1),
        (1, 2),
    }


def test_build_grid_tracks_spans() -> None:
    """转置帧里的「向上并」对应真实表里的「向右跨列」。"""
    sequence = [F, F, N, F, U, N]
    slots, rows, columns = _build_grid(sequence)
    assert (rows, columns) == (2, 2)
    spans = {(slot.row, slot.column): (slot.row_span, slot.column_span) for slot in slots}
    assert spans[(1, 0)] == (1, 2)
    assert spans[(0, 0)] == (1, 1)
    assert spans[(0, 1)] == (1, 1)


def test_cluster_1d_separates_three_rows() -> None:
    centers = _cluster_1d([60.0, 62.0, 150.0, 152.0, 240.0, 238.0], 3)
    assert len(centers) == 3
    assert centers[0] < 70 < centers[1] < 200 < centers[2]
    boundaries = _boundaries(centers)
    assert _index_of(61.0, boundaries) == 0
    assert _index_of(151.0, boundaries) == 1
    assert _index_of(241.0, boundaries) == 2


def test_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """没设 CONVERT_TABLEFORMER 时哪怕权重就在本地也不能接管主链路。"""
    monkeypatch.delenv("CONVERT_TABLEFORMER", raising=False)
    monkeypatch.setattr(tableformer, "model_dir", lambda: tableformer.Path("/nonexistent"))
    assert tableformer.is_enabled() is False
    assert tableformer.available() is False


def test_enabled_requires_weights(monkeypatch: pytest.MonkeyPatch) -> None:
    """开了开关但权重目录里没有 encoder.onnx，仍然降级。"""
    monkeypatch.setenv("CONVERT_TABLEFORMER", "1")
    monkeypatch.setattr(tableformer, "model_dir", lambda: None)
    assert tableformer.is_enabled() is True
    assert tableformer.available() is False


def test_structure_returns_none_without_weights() -> None:
    cells = [
        CellText(
            text=f"R{row}C{column}",
            bbox=(column * 120.0, row * 40.0, column * 120.0 + 110.0, row * 40.0 + 30.0),
        )
        for row in range(3)
        for column in range(3)
    ]
    assert tableformer.structure_from_image_bytes(b"\x89PNG", cells) is None
