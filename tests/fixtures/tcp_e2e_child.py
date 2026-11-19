"""真实 TCP HTTP 端到端测试的孙进程执行器。

由测试进程启动：孙进程内用 uvicorn 起真实 ASGI server 并监听回环端口，
再用 httpx 走真实 TCP socket 发请求。工具直接启动的进程无法建立回环
TCP 连接，孙进程可以，因此事件循环与 socket 都留在本脚本内。
"""

from __future__ import annotations

import json
import tempfile
import threading
import time
from pathlib import Path


def _sample_pdf() -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=300, height=200)
    page.insert_text((30, 60), "Hello TCP E2E", fontsize=14)
    page.insert_text((30, 90), "E = mc^2", fontsize=12)
    payload = document.tobytes()
    document.close()
    return payload


def main() -> None:
    import httpx
    import uvicorn

    from convert_tool.config.settings import Settings
    from convert_tool.interfaces.http.app import create_app

    root = Path(tempfile.mkdtemp())
    app = create_app(Settings(root / "s", root / "w", open_browser=False))
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=0,
        log_level="error",
        lifespan="on",
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    if not server.started:
        print(json.dumps({"fatal": "server_not_started"}), flush=True)
        return

    port = server.servers[0].sockets[0].getsockname()[1]
    pdf = _sample_pdf()
    results: dict = {"port": port}

    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}",
            trust_env=False,
            timeout=30,
        ) as client:
            response = client.get("/api/health")
            results["health"] = {
                "status": response.status_code,
                "status_ok": response.json().get("status") == "ok",
            }

            response = client.get("/api/transformations")
            results["transformations"] = {
                "status": response.status_code,
                "count": len(response.json()),
            }

            response = client.post(
                "/api/ocr/analyze",
                files={"files": ("sample.pdf", pdf, "application/pdf")},
            )
            results["analyze"] = {
                "status": response.status_code,
                "page_count": response.json().get("page_count"),
            }

            response = client.post(
                "/api/conversions",
                files={"files": ("sample.pdf", pdf, "application/pdf")},
                data={"target_format": "txt"},
            )
            task_ids = response.json().get("task_ids", [])
            results["conversions"] = {
                "status": response.status_code,
                "task_ids": task_ids,
            }

            # 后台任务异步执行，轮询等待终态后再取结果，避免测试竞态。
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                response = client.get("/api/tasks")
                tasks = response.json() if response.status_code == 200 else []
                if tasks and all(
                    item.get("status") in ("completed", "failed", "expired") for item in tasks
                ):
                    break
                time.sleep(0.05)
            results["tasks"] = {
                "status": response.status_code,
                "statuses": [item.get("status") for item in tasks],
            }

            if task_ids:
                response = client.get(f"/api/tasks/{task_ids[0]}/result")
                results["result"] = {
                    "status": response.status_code,
                    "has_content": bool(response.content),
                    "content_type": response.headers.get("content-type", ""),
                }

                response = client.post("/api/tasks/archive", json={"task_ids": task_ids})
                results["archive"] = {
                    "status": response.status_code,
                    "is_zip": response.content[:2] == b"PK",
                }

            response = client.get("/api/tasks/does-not-exist/result")
            results["missing_result"] = {
                "status": response.status_code,
                "has_error_envelope": "error" in response.json(),
            }
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    print(json.dumps(results, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
