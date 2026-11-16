"""在独立 Python 环境（建议 3.11 / 3.12）中运行的 pix2tex 公式识别 worker。

项目本体保持 Python 3.15，不直接安装 pix2tex；由
`SubprocessFormulaRecognizer` 通过子进程调用本脚本，避开 C/Rust 扩展在
3.15 上缺 wheel 的依赖冲突，也不需要监听端口。

独立环境安装：

    py -3.12 -m venv .venv-pix2tex
    .venv-pix2tex\\Scripts\\pip install pix2tex Pillow

调用协议：stdin 为 PNG 字节，stdout 为单行 `PIX2TEX_JSON:{"latex": "..."}`；
其余诊断输出全部走 stderr。首次运行会从 HuggingFace 下载模型权重，之后走本地缓存。
"""

from __future__ import annotations

import contextlib
import io
import json
import sys

MAX_IMAGE_BYTES = 8 * 1024 * 1024
CONTRACT_PREFIX = "PIX2TEX_JSON:"


def _emit(payload: dict) -> None:
    print(CONTRACT_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)


def recognise(image: bytes) -> str:
    from PIL import Image
    from pix2tex.cli import LatexOCR

    model = LatexOCR()
    return str(model(Image.open(io.BytesIO(image))))


def main() -> int:
    image = sys.stdin.buffer.read(MAX_IMAGE_BYTES + 1)
    if len(image) > MAX_IMAGE_BYTES:
        _emit({"latex": "", "error": "image_too_large"})
        return 1
    try:
        # 重定向覆盖第三方 import 与权重下载：pix2tex 会把提示 print 到 stdout，
        # 只在契约行写 stdout，其余诊断全部走 stderr。
        with contextlib.redirect_stdout(sys.stderr):
            latex = recognise(image)
    except Exception as error:
        _emit({"latex": "", "error": type(error).__name__})
        return 1
    _emit({"latex": latex})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
