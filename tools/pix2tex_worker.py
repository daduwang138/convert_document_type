"""在独立 Python 环境（建议 3.11 / 3.12）中运行的 pix2tex 公式识别 worker。

项目本体保持 Python 3.15，不直接安装 pix2tex；由
`SubprocessFormulaRecognizer` 通过子进程调用本脚本，避开 C/Rust 扩展在
3.15 上缺 wheel 的依赖冲突，也不需要监听端口。

独立环境安装：

    py -3.12 -m venv .venv-pix2tex
    .venv-pix2tex\\Scripts\\pip install pix2tex Pillow

调用协议：stdin 为 PNG 字节，stdout 为单行 JSON `{"latex": "..."}`。
首次运行会从 HuggingFace 下载模型权重，之后走本地缓存。
"""

from __future__ import annotations

import contextlib
import io
import json
import sys

MAX_IMAGE_BYTES = 8 * 1024 * 1024


def recognise(image: bytes) -> str:
    from PIL import Image
    from pix2tex.cli import LatexOCR

    # pix2tex 首次下载权重会 print 到 stdout；重定向到 stderr 保证 stdout
    # 只有契约 JSON 一行，避免适配器 json.loads 失败。
    with contextlib.redirect_stdout(sys.stderr):
        model = LatexOCR()
        return str(model(Image.open(io.BytesIO(image))))


def main() -> int:
    image = sys.stdin.buffer.read(MAX_IMAGE_BYTES + 1)
    if len(image) > MAX_IMAGE_BYTES:
        print(json.dumps({"latex": "", "error": "image_too_large"}))
        return 1
    try:
        latex = recognise(image)
    except Exception as error:  # 进度条与堆栈走 stderr，stdout 只输出契约 JSON
        print(
            json.dumps(
                {"latex": "", "error": type(error).__name__},
                ensure_ascii=False,
            )
        )
        return 1
    print(json.dumps({"latex": latex}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
