"""常驻 pix2tex 公式识别服务，供多进程/多机共享模型时通过 CONVERT_FORMULA_ENDPOINT 调用。

项目已统一 Python 3.12，`InProcessPix2TexRecognizer` 在单进程内已复用模型实例；
本服务用于让多个进程或机器共享同一份权重，启动时加载一次模型，后续请求常驻
推理。标准库实现，无需额外 Web 依赖。

在项目环境（已装 pix2tex）运行，用你的 Python 3.12 解释器：

    python tools\\formula_service.py --port 8766
    # 或：py -3.12 tools\\formula_service.py --port 8766

项目侧配置（回环端点需显式放行，且客户端不走系统代理）：

    setx CONVERT_FORMULA_ENDPOINT http://127.0.0.1:8766/parse
    setx CONVERT_FORMULA_ALLOW_PRIVATE 1
    setx CONVERT_FORMULA_API_KEY "可选密钥"

契约：`POST /parse`，请求 `{"text": str, "image_base64": str}`，可选
`Authorization: Bearer <key>`，响应 `{"latex": str}`；`GET /health` 返回
`{"status":"ok","model":"pix2tex"}`。
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hmac
import io
import json
import logging
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# 与客户端 `MAX_FORMULA_IMAGE_BYTES` 对齐；base64 编码会让图片膨胀约 4/3，
# 请求体上限需为图片上限留出编码余量与 JSON 开销。
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_BODY_BYTES = 12 * 1024 * 1024

logger = logging.getLogger("formula_service")

_model = None
_api_key: str | None = None
_inference_lock = threading.Lock()


def parse_image(model: Any, image: bytes) -> str:
    """PNG 字节 → LaTeX；供 Handler 与离线验证共用同一条推理路径。"""
    from PIL import Image

    with _inference_lock:
        return str(model(Image.open(io.BytesIO(image))))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorised(self) -> bool:
        if not _api_key:
            return True
        supplied = self.headers.get("Authorization") or ""
        return hmac.compare_digest(supplied, f"Bearer {_api_key}")

    def do_GET(self) -> None:
        if self.path != "/health":
            self._send(404, {"error": "not_found"})
            return
        self._send(
            200,
            {
                "status": "ok",
                "model": "pix2tex",
                "loaded": _model is not None,
            },
        )

    def do_POST(self) -> None:
        if self.path != "/parse":
            self._send(404, {"error": "not_found"})
            return
        if not self._authorised():
            self._send(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            # 长度未知，无法安全定位请求体边界，必须关闭连接。
            self.close_connection = True
            self._send(400, {"error": "invalid_length"})
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            # 请求体未消费，keep-alive 下残余字节会被当成下一个请求解析。
            self.close_connection = True
            self._send(413, {"error": "body_too_large"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send(400, {"error": "invalid_json"})
            return
        if not isinstance(payload, dict):
            self._send(400, {"error": "invalid_json"})
            return
        encoded = payload.get("image_base64", "")
        if not isinstance(encoded, str) or not encoded:
            self._send(400, {"error": "missing_image"})
            return
        try:
            image = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            self._send(400, {"error": "invalid_base64"})
            return
        if not image or len(image) > MAX_IMAGE_BYTES:
            self._send(413, {"error": "image_too_large"})
            return

        try:
            latex = parse_image(_model, image)
        except Exception as error:
            logger.warning(
                "公式识别失败",
                extra={"code": "formula_inference_failed", "error_type": type(error).__name__},
            )
            self._send(500, {"error": "inference_failed"})
            return
        self._send(200, {"latex": latex})

    def log_message(self, format: str, *args: Any) -> None:
        logger.info("%s - %s", self.address_string(), format % args)


def main() -> int:
    global _api_key, _model
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--api-key", default=None)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    _api_key = args.api_key or None

    from pix2tex.cli import LatexOCR

    _model = LatexOCR()
    logger.info("模型已加载，监听 %s:%s", args.host, args.port)

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
