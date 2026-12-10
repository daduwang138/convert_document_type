"""公式评测的语义归一：修假低分，同时防止归一过宽制造假阳性。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _tools():
    from tools import eval_pix2tex

    return eval_pix2tex


@pytest.mark.parametrize(
    ("expected", "got"),
    [
        ("E = mc^2", "E=m C^{2}"),
        ("x_i + y_j = z_{ij}", r"X_{i}\ +y_{j}\equiv z_{i j}"),
        (r"\int_{0}^{1} x^2 dx = \frac{1}{3}", r"\textstyle\int_{0}^{1}x^{2}d x={\frac{1}{3}}"),
        ("a^2 + b^2 = c^2", "a^{2}+b^{2}=c^{2}"),
    ],
)
def test_semantic_equal_fixes_false_low_scores(expected, got):
    assert _tools().semantic_equal(expected, got) is True


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (r"\frac{a}{b}", r"\frac{ab}"),
        ("E = mc^2", "E = mc^3"),
        (r"\alpha", r"\beta"),
        ("x + y = z", "x - y = z"),
    ],
)
def test_semantic_equal_does_not_hide_real_errors(left, right):
    """归一不能把真正不同的式子判成等价（假阳性）。"""
    assert _tools().semantic_equal(left, right) is False


def test_normalise_keeps_tight_grouping_semantics():
    norm = _tools().normalise
    assert norm(r"\frac{a}{b}") != norm(r"\frac{ab}")
    assert norm("a^{2}") == norm("a^2")
