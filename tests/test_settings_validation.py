"""配置边界：拼错或无意义的取值必须在启动时失败，而不是静默改变行为。"""

from __future__ import annotations

from pathlib import Path

import pytest

from convert_tool import __version__
from convert_tool.config.settings import Settings
from convert_tool.interfaces.http.app import create_app
from tests.conftest import ROOT, settings_for


def test_task_store_must_be_one_of_the_supported_backends():
    # 拼错时若静默回退到另一种后端，用户会以为任务丢了。
    with pytest.raises(ValueError, match="CONVERT_TASK_STORE"):
        Settings(Path("s"), Path("w"), task_store="sqllite")


def test_task_store_is_normalised_before_validation():
    assert Settings(Path("s"), Path("w"), task_store=" JSON ").task_store == "json"


@pytest.mark.parametrize(
    ("field", "valid"),
    [
        ("pdf_html_mode", "fixed"),
        ("pdf_markup_engine", "model"),
        ("spreadsheet_xml_mode", "structure"),
    ],
)
def test_layout_mode_typo_is_rejected_instead_of_silently_defaulting(field, valid):
    # 拼错若静默按默认分支执行，用户会以为切了模式而产物没变。
    assert getattr(Settings(Path("s"), Path("w"), **{field: f" {valid.upper()} "}), field) == valid
    with pytest.raises(ValueError, match=field):
        Settings(Path("s"), Path("w"), **{field: "semantik"})


@pytest.mark.parametrize(
    "field",
    ["result_ttl_hours", "task_retention_hours", "cleanup_interval_seconds"],
)
def test_zero_or_negative_retention_is_rejected(field):
    with pytest.raises(ValueError, match=field):
        Settings(Path("s"), Path("w"), **{field: 0})
    with pytest.raises(ValueError, match=field):
        Settings(Path("s"), Path("w"), **{field: -1})


def test_zero_upload_limit_is_allowed_but_negative_is_not():
    # 0 表示拒绝任何上传：极严格但语义明确，测试也用它来强制触发限额。
    assert Settings(Path("s"), Path("w"), max_upload_mb=0).max_upload_mb == 0
    with pytest.raises(ValueError, match="max_batch_mb"):
        Settings(Path("s"), Path("w"), max_batch_mb=-5)


def test_api_version_comes_from_package_metadata(tmp_path):
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = { attr = "convert_tool.__version__" }' in pyproject

    app = create_app(settings_for(tmp_path))
    try:
        assert app.version == __version__
    finally:
        app.state.container.close()
