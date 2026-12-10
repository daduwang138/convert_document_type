"""P4 优化与安全评测：加解密、压缩、去水印、脱敏、扫描增强、PDF/A 依赖边界。

每项按 100% 标准精确校验：加密后无密码不可读、解密往返文本一致、
压缩不增大且不丢文本、去水印只删目标、脱敏只删敏感信息、增强页数一致、
缺 Ghostscript 时 PDF/A 明确报错。

用法：py -3.12 -m tools.eval_p4
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import pymupdf

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.external.ghostscript import GhostscriptRunner
from convert_tool.infrastructure.operations.optimize import (
    compress_pdf,
    enhance_scan,
    optimize_pdf,
    pdf_to_pdfa,
)
from convert_tool.infrastructure.operations.params import (
    CleanupParams,
    OptimizeParams,
    PasswordParams,
)
from convert_tool.infrastructure.operations.security import (
    decrypt_pdf,
    encrypt_pdf,
    remove_watermark,
    smart_redact,
)

BODY = "CONFIDENTIAL BODY TEXT 2026"
WATERMARK = "SAMPLE WATERMARK"
PHONE = "13800138000"
EMAIL = "test.user@example.com"


def make_text_pdf(path: Path, extra: str = "") -> None:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), BODY, fontsize=12)
    if extra:
        page.insert_text((72, 140), extra, fontsize=12)
    document.save(str(path))
    document.close()


def make_watermark_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), BODY, fontsize=12)
    page.insert_text((150, 300), WATERMARK, fontsize=40, color=(0.8, 0.8, 0.8))
    document.save(str(path))
    document.close()


def make_image_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 800, 800))
    pix.set_rect(pix.irect, (120, 180, 220))
    page.insert_image(page.rect, stream=pix.tobytes("png"))
    document.save(str(path))
    document.close()


def text_of(path: Path) -> str:
    document = pymupdf.open(str(path))
    try:
        return "".join(page.get_text("text") for page in document)
    finally:
        document.close()


def check(name: str, passed: bool, **extra) -> dict:
    return {"scenario": name, "status": "ok" if passed else "fail", **extra}


def run(workdir: Path) -> list[dict]:
    results: list[dict] = []
    source = workdir / "source.pdf"
    make_text_pdf(source)
    original = text_of(source)

    # 1/2. 加密：无密码不可读、正确密码可读
    encrypted = workdir / "encrypted.pdf"
    encrypt_pdf([source], encrypted, PasswordParams.from_mapping({"user_pw": "pass123"}))
    document = pymupdf.open(str(encrypted))
    try:
        is_encrypted = bool(document.is_encrypted)
        needs_password = document.needs_pass == 1
        wrong_ok = document.authenticate("wrong")
        wrong_text = document[0].get_text("text") if wrong_ok else ""
    finally:
        document.close()
    document = pymupdf.open(str(encrypted))
    try:
        right_ok = bool(document.authenticate("pass123"))
        right_text = document[0].get_text("text")
    finally:
        document.close()
    results.append(
        check(
            "encrypt_requires_password",
            is_encrypted and needs_password and not wrong_ok and not wrong_text.strip(),
        )
    )
    results.append(check("encrypt_correct_readable", right_ok and BODY in right_text))

    # 3. 解密往返：无密码可读且文本一致
    decrypted = workdir / "decrypted.pdf"
    decrypt_pdf([encrypted], decrypted, PasswordParams.from_mapping({"password": "pass123"}))
    document = pymupdf.open(str(decrypted))
    try:
        no_password = document.needs_pass == 0
    finally:
        document.close()
    results.append(
        check("decrypt_restores", no_password and text_of(decrypted).strip() == original.strip())
    )

    # 4. 基础压缩：体积不增 + 文本不丢
    compressed = workdir / "compressed.pdf"
    compress_pdf([source], compressed)
    results.append(
        check(
            "compress_preserves_text",
            compressed.stat().st_size <= source.stat().st_size and BODY in text_of(compressed),
        )
    )

    # 5. 强力压缩：图片 PDF 体积下降
    image_source = workdir / "image.pdf"
    make_image_pdf(image_source)
    strong = workdir / "strong.pdf"
    optimize_pdf(
        [image_source], strong, OptimizeParams.from_mapping({"mode": "strong", "level": "high"})
    )
    document = pymupdf.open(str(strong))
    try:
        strong_pages = document.page_count
    finally:
        document.close()
    results.append(
        check(
            "strong_reduces_image",
            strong.stat().st_size < image_source.stat().st_size and strong_pages == 1,
        )
    )

    # 6. 去水印：目标消失、正文保留
    watermark_pdf = workdir / "watermark.pdf"
    make_watermark_pdf(watermark_pdf)
    cleaned = workdir / "cleaned.pdf"
    remove_watermark([watermark_pdf], cleaned, CleanupParams(mode="watermark", text=WATERMARK))
    cleaned_text = text_of(cleaned)
    results.append(
        check("remove_watermark", WATERMARK not in cleaned_text and BODY in cleaned_text)
    )

    # 7. 自动脱敏：手机号与邮箱消失、正文保留
    sensitive_pdf = workdir / "sensitive.pdf"
    make_text_pdf(sensitive_pdf, extra=f"电话 {PHONE} 邮箱 {EMAIL}")
    redacted = workdir / "redacted.pdf"
    smart_redact([sensitive_pdf], redacted, CleanupParams(mode="sensitive", text="", types=""))
    redacted_text = text_of(redacted)
    results.append(
        check(
            "smart_redact",
            PHONE not in redacted_text and EMAIL not in redacted_text and BODY in redacted_text,
        )
    )

    # 8. 扫描增强：页数一致
    enhanced = workdir / "enhanced.pdf"
    enhance_scan(
        [image_source],
        enhanced,
        OptimizeParams.from_mapping({"mode": "enhance", "threshold": "180"}),
    )
    document = pymupdf.open(str(enhanced))
    try:
        page_count = document.page_count
    finally:
        document.close()
    results.append(check("enhance_keeps_pages", page_count == 1))

    # 9. PDF/A 缺 Ghostscript 时明确报错（装了则跳过依赖边界断言）
    runner = GhostscriptRunner()
    if runner.available:
        results.append(
            check("pdfa_dependency_boundary", True, note="Ghostscript 已安装，跳过缺依赖断言")
        )
    else:
        try:
            pdf_to_pdfa([source], workdir / "out.pdfa", {}, runner)
            boundary_ok = False
        except InvalidOperationInputError:
            boundary_ok = True
        results.append(check("pdfa_dependency_boundary", boundary_ok))

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.output is not None:
        workdir = Path("eval_p4_out")
        workdir.mkdir(exist_ok=True)
        results = run(workdir)
    else:
        with tempfile.TemporaryDirectory(prefix="eval-p4-") as temp:
            results = run(Path(temp))

    passed = sum(row["status"] == "ok" for row in results)
    payload = {
        "tool": "eval_p4",
        "standard": "100% — 加解密往返/压缩不丢文本/去水印/脱敏/增强页数/依赖边界全部精确匹配",
        "summary": {"total": len(results), "passed": passed},
        "scenarios": results,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
