"""打包绿色版端到端门禁：启动 exe → 上传转换 → 下载校验。

不依赖第三方 HTTP 客户端，只用标准库 urllib；用于本地与 CI 验证
`dist/文档转换服务/文档转换服务.exe` 真的能完成上传、转换、下载闭环。
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXE = ROOT / "dist" / "文档转换服务" / "文档转换服务.exe"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _multipart(fields: dict[str, str], files: list[tuple[str, str, bytes]]) -> tuple[bytes, str]:
    boundary = f"----convert-e2e-{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            ).encode()
        )
    for field_name, filename, content in files:
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode()
        )
        chunks.append(content)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _wait_health(base: str, timeout: float, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + timeout
    last_error = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"打包 exe 提前退出，exit={process.returncode}")
        try:
            with urllib.request.urlopen(f"{base}/health", timeout=2) as response:
                payload = json.loads(response.read().decode("utf-8"))
                if payload.get("status") == "ok":
                    return
                last_error = str(payload)
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as error:
            last_error = str(error)
        time.sleep(0.5)
    raise RuntimeError(f"等待服务就绪超时（{timeout}s）：{last_error}")


def _convert(base: str, target_format: str, filename: str, content: bytes, timeout: float) -> bytes:
    body, content_type = _multipart(
        {"target_format": target_format},
        [("files", filename, content)],
    )
    request = urllib.request.Request(
        f"{base}/conversions",
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        task_ids = json.loads(response.read().decode("utf-8"))["task_ids"]
    if not task_ids:
        raise RuntimeError("转换接口没有返回 task_id")
    task_id = task_ids[0]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with urllib.request.urlopen(f"{base}/tasks", timeout=10) as response:
            tasks = json.loads(response.read().decode("utf-8"))
        task = next((item for item in tasks if item.get("id") == task_id), None)
        if task is not None:
            status = str(task.get("status", ""))
            if status in {"failed", "cancelled"}:
                raise RuntimeError(f"转换任务失败：{task.get('error') or status}")
            if status in {"completed", "done", "succeeded", "success"}:
                with urllib.request.urlopen(f"{base}/tasks/{task_id}/result", timeout=30) as result:
                    return result.read()
        time.sleep(0.5)
    raise RuntimeError(f"转换任务超时（{timeout}s）：{task_id}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="打包后的 exe 路径")
    parser.add_argument("--port", type=int, default=0, help="服务端口，0 表示自动选空闲端口")
    parser.add_argument("--timeout", type=float, default=90.0, help="启动/任务超时秒数")
    args = parser.parse_args(argv)

    exe = args.exe.resolve()
    if not exe.exists():
        print(f"[E2E] 找不到打包 exe：{exe}", file=sys.stderr)
        return 2
    port = args.port or _free_port()
    base = f"http://127.0.0.1:{port}/api"

    with tempfile.TemporaryDirectory(prefix="convert-e2e-") as temp_dir:
        temp = Path(temp_dir)
        log_path = temp / "server.log"
        env = dict(os.environ)
        env["CONVERT_PORT"] = str(port)
        env["CONVERT_HOST"] = "127.0.0.1"
        env["CONVERT_STORAGE_DIR"] = str(temp / "storage")
        with log_path.open("wb") as log:
            process = subprocess.Popen(
                [str(exe)],
                cwd=str(exe.parent),
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                started = time.perf_counter()
                _wait_health(base, args.timeout, process)
                docx = _convert(
                    base,
                    "docx",
                    "e2e.txt",
                    "打包绿色版端到端门禁 smoke 123\n".encode(),
                    args.timeout,
                )
                with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as handle:
                    handle.write(docx)
                    docx_path = Path(handle.name)
                try:
                    with zipfile.ZipFile(docx_path) as archive:
                        if "word/document.xml" not in archive.namelist():
                            raise RuntimeError("TXT→DOCX 产物缺少 word/document.xml")
                        xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
                        if "smoke 123" not in xml:
                            raise RuntimeError("TXT→DOCX 产物正文未包含输入文本")
                finally:
                    docx_path.unlink(missing_ok=True)
                html = _convert(
                    base,
                    "html",
                    "e2e.md",
                    b"# E2E\n\n- package gate\n",
                    args.timeout,
                )
                if b"E2E" not in html or b"package gate" not in html:
                    raise RuntimeError("MD→HTML 产物缺少预期正文")
                elapsed = time.perf_counter() - started
                print(
                    f"[E2E] OK exe={exe.name} port={port} elapsed={elapsed:.2f}s "
                    f"docx={len(docx)}B html={len(html)}B"
                )
                return 0
            except Exception as error:  # noqa: BLE001 - 门禁脚本需要输出日志定位
                print(f"[E2E] FAILED: {error}", file=sys.stderr)
                try:
                    print(log_path.read_text(encoding="utf-8", errors="replace")[-4000:])
                except OSError:
                    pass
                return 1
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
