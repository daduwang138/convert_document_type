"""常驻公式识别服务的孙进程验证器（由 Python 3.12 解释）。

本机工具环境按解释器限制回环 TCP：3.15 孙进程可连，3.12 孙进程（服务
必须运行的解释器）连自己的端口也超时。因此这里直接验证服务与 Handler
共用的 `parse_image()` 推理路径——模型只加载一次、连续识别两次；socket
与 HTTP 层由标准库承担，项目服务端另有 ASGI / 真实 TCP 端到端测试覆盖。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import formula_service  # noqa: E402


def main() -> None:
    image = sys.stdin.buffer.read()
    if not image:
        print(json.dumps({"error": "no_image"}), flush=True)
        return

    from pix2tex.cli import LatexOCR

    model = LatexOCR()
    measurements = []
    for _ in range(2):
        started = time.perf_counter()
        latex = formula_service.parse_image(model, image)
        measurements.append(
            {
                "latex": latex,
                "seconds": round(time.perf_counter() - started, 3),
            }
        )
    print(
        json.dumps({"measurements": measurements}, ensure_ascii=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
