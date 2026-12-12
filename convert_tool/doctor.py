from __future__ import annotations

import shutil
import sys
from pathlib import Path


def smoke_test() -> int:
    """引擎可用时用合成 PDF 跑一次真实识别，验证端到端链路。"""
    import tempfile

    from convert_tool.config.settings import Settings
    from convert_tool.infrastructure.ocr.factory import build_ocr_engine

    settings = Settings.from_env()
    engine = build_ocr_engine(
        settings.ocr_language_list,
        render_zoom=settings.ocr_render_zoom,
        tesseract_path=settings.tesseract_path,
    )
    if not engine.status.available:
        print("跳过烟雾测试：OCR 引擎当前不可用")
        return 1

    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf  # type: ignore[no-redef]

    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "smoke.pdf"
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((72, 100), "OCR SMOKE 123")
        document.save(source)
        document.close()

        pages = engine.recognize(source)  # type: ignore[arg-type]
        text = " ".join(line for item in pages for line in item.lines)
    print(f"识别页数: {len(pages)}")
    print(f"识别文本: {text[:200]!r}")
    if "OCR" in text or "123" in text:
        print("烟雾测试通过：识别链路可用")
        return 0
    print("烟雾测试未通过：未识别出预期文本")
    return 2


def main() -> int:
    if "--smoke" in sys.argv[1:]:
        return smoke_test()

    from convert_tool.config.settings import Settings
    from convert_tool.infrastructure.ocr.factory import (
        build_ocr_engine,
        pypi_tesseract_installed,
        tesseract_languages,
    )

    settings = Settings.from_env()
    on_path = shutil.which("tesseract")
    configured = settings.tesseract_path

    print("== convert_tool 环境诊断 ==")
    print(f"Python: {sys.version.split()[0]}")
    print(f"tesseract.exe (PATH): {on_path or '未找到'}")
    print(f"CONVERT_TESSERACT_PATH: {configured or '未配置'}")
    if configured:
        print(f"  配置路径存在: {Path(configured).is_file()}")
    print(
        "PyPI 'tesseract' 包: "
        + ("已安装（天文物理工具，非 OCR 引擎）" if pypi_tesseract_installed() else "未安装")
    )

    engine = build_ocr_engine(
        settings.ocr_language_list,
        render_zoom=settings.ocr_render_zoom,
        tesseract_path=configured,
    )
    status = engine.status
    print(f"OCR 引擎: {status.engine} / available={status.available}")
    if status.available and status.engine == "tesseract":
        executable = configured or on_path or ""
        languages = tesseract_languages(executable) if executable else ()
        print(f"可用语言: {', '.join(languages) or '未检测到 chi_sim / eng'}")
        if "chi_sim" not in languages:
            print("  提示: 缺 chi_sim.traineddata，中文识别不可用")
    elif status.available:
        print(f"  引擎说明: {status.reason}")
    else:
        print(f"  原因: {status.reason}")
        print("")
        print("安装系统级 Tesseract（任选其一，按你的系统选择）:")
        print("  Windows: winget install -e --id UB-Mannheim.TesseractOCR")
        print("  macOS:   brew install tesseract tesseract-lang")
        print("  Linux:   sudo apt install tesseract-ocr tesseract-ocr-chi-sim")
        print("  安装时确保 chi_sim 语言包存在；随后二选一：")
        print("    · 把 tesseract 可执行文件所在目录加入 PATH")
        print("    · 或设置 CONVERT_TESSERACT_PATH 为 tesseract 可执行文件的完整路径")
        print("  验证: python -m convert_tool.doctor")
        print("  能力为运行时探测，装好后无需重启服务。")

    print(f"LibreOffice: {settings.libreoffice_path or shutil.which('soffice') or '未找到'}")

    from convert_tool.infrastructure.external.libreoffice import LibreOfficeRunner
    from convert_tool.infrastructure.external.office_engine import OfficeEngine

    engine_status = OfficeEngine(LibreOfficeRunner(settings.libreoffice_path))
    print(f"Office → PDF 引擎: {engine_status.describe()}")
    if not engine_status.available:
        print("  提示: 装 WPS / Microsoft Office / LibreOffice 任一，Office → PDF 才可用")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
