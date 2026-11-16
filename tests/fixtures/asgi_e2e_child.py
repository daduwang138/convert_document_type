"""ASGI 端到端测试的孙进程执行器。

当前工具环境里，由工具直接启动的进程无法运行 asyncio 事件循环（连最小的
`asyncio.run(asyncio.sleep(0))` 都会挂起），但 spawn 出的孙进程完全正常。
因此测试进程只负责启动本脚本并解析 JSON，不直接接触事件循环。
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path


def _sample_pdf() -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=300, height=200)
    page.insert_text((30, 60), "Hello ASGI E2E", fontsize=14)
    page.insert_text((30, 90), "E = mc^2", fontsize=12)
    payload = document.tobytes()
    document.close()
    return payload


def main() -> None:
    from fastapi.testclient import TestClient

    from convert_tool.config.settings import Settings
    from convert_tool.interfaces.http.app import create_app

    root = Path(tempfile.mkdtemp())
    settings = Settings(root / "s", root / "w", open_browser=False)
    app = create_app(settings)
    pdf = _sample_pdf()
    results: dict = {}

    with TestClient(app) as client:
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

        response = client.get("/api/capabilities")
        results["capabilities"] = {
            "status": response.status_code,
            "count": len(response.json()),
        }

        response = client.post(
            "/api/ocr/analyze",
            files=[("files", ("sample.pdf", pdf, "application/pdf"))],
        )
        analysis = response.json() if response.status_code == 200 else {}
        results["analyze"] = {
            "status": response.status_code,
            "page_count": analysis.get("page_count"),
            "region_count": sum(analysis.get("region_counts", {}).values()),
            "region_counts": analysis.get("region_counts", {}),
        }

        response = client.post(
            "/api/understand",
            files=[("files", ("sample.pdf", pdf, "application/pdf"))],
        )
        understanding = response.json() if response.status_code == 200 else {}
        results["understand"] = {
            "status": response.status_code,
            "provider": understanding.get("provider"),
            "insight_count": len(understanding.get("insights", [])),
        }

        response = client.post(
            "/api/conversions",
            files=[("files", ("sample.pdf", pdf, "application/pdf"))],
            data={"target_format": "txt"},
        )
        batch = response.json() if response.status_code == 200 else {}
        task_ids = batch.get("task_ids", [])
        results["conversions"] = {
            "status": response.status_code,
            "task_ids": task_ids,
        }

        response = client.get("/api/tasks")
        tasks = response.json() if response.status_code == 200 else []
        by_id = {item["id"]: item for item in tasks}
        results["tasks"] = {
            "status": response.status_code,
            "count": len(tasks),
            "statuses": [by_id.get(item, {}).get("status") for item in task_ids],
        }

        if task_ids:
            response = client.get(f"/api/tasks/{task_ids[0]}/result")
            results["result"] = {
                "status": response.status_code,
                "has_content": bool(response.content),
                "content_type": response.headers.get("content-type", ""),
            }

            response = client.post(
                "/api/tasks/archive", json={"task_ids": task_ids}
            )
            results["archive"] = {
                "status": response.status_code,
                "is_zip": response.content[:2] == b"PK",
            }

        response = client.get("/api/tasks/does-not-exist/result")
        results["missing_result"] = {
            "status": response.status_code,
            "has_error_envelope": "error" in response.json(),
        }

    print(json.dumps(results, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
