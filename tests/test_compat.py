"""可选调用参数的兼容探测：进度回调不得成为硬性要求。"""

from __future__ import annotations

from convert_tool.domain.compat import accepts_keyword


def test_detects_explicit_keyword():
    def target(a, on_page=None):
        return a

    assert accepts_keyword(target, "on_page")
    assert not accepts_keyword(target, "on_progress")


def test_detects_var_keyword():
    def target(a, **kwargs):
        return a

    assert accepts_keyword(target, "anything")


def test_reports_missing_for_legacy_signature():
    def target(a):
        return a

    assert not accepts_keyword(target, "on_page")


def test_builtin_without_keyword_is_reported_missing():
    # print 的签名可探测但没有该关键字 → 正确地判定为不支持
    assert not accepts_keyword(print, "on_page")


def test_undetectable_signature_is_treated_as_supported(monkeypatch):
    """签名探测失败时按支持处理，避免误判而丢掉功能。"""
    import inspect

    def boom(*args, **kwargs):
        raise ValueError("no signature")

    monkeypatch.setattr(inspect, "signature", boom)
    assert accepts_keyword(lambda a: a, "on_page")
