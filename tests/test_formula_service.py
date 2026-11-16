from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from convert_tool.config.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / "tests" / "fixtures" / "formula_service_child.py"
LOCAL_PYTHON312 = Path(r"C:\Program Files\Python312\python.exe")


def _formula_png() -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=460, height=110)
    page.insert_text((18, 72), "E = mc^2", fontsize=30)
    payload = page.get_pixmap(
        matrix=pymupdf.Matrix(2.5, 2.5), alpha=False
    ).tobytes("png")
    document.close()
    return payload


@pytest.fixture(scope="module")
def service() -> dict:
    python = Settings.from_env().formula_python
    if not python and LOCAL_PYTHON312.is_file():
        # setx 写入的用户变量对已启动会话不可见，回退到本机实际路径。
        python = str(LOCAL_PYTHON312)
    if not python or not Path(python).is_file():
        pytest.skip("未找到装了 pix2tex 的 Python 3.12，常驻服务验证跳过")

    completed = subprocess.run(
        [python, str(CHILD)],
        cwd=ROOT,
        input=_formula_png(),
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr.decode(
        "utf-8", "replace"
    )[-3000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_formula_service_reuses_one_model(service: dict) -> None:
    assert len(service.get("measurements", [])) == 2


def test_formula_service_returns_latex(service: dict) -> None:
    for measurement in service["measurements"]:
        assert measurement["latex"]
        assert "E" in measurement["latex"]
