from __future__ import annotations

import base64
import json
import urllib.request
from typing import Any

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.ports import UploadStore
from convert_tool.domain.value_objects import (
    Document,
    DocumentInsight,
    DocumentUnderstanding,
    InsightKind,
)

_KINDS = {item.value: item for item in InsightKind}


def _integer(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class HttpUnderstandingProvider:
    """可插拔的外部 AI 解析后端，与本地启发式实现同一 `DocumentUnderstandingProvider` 端口。

    请求：`POST {"filename": str, "content_base64": str}`（可选 `Authorization: Bearer`）。
    响应：`{"page_count", "provider", "summary", "insights": [...], "warnings": [...]}`。
    """

    name = "http-ai"

    def __init__(
        self,
        endpoint: str,
        storage: UploadStore,
        api_key: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._endpoint = endpoint
        self._storage = storage
        self._api_key = api_key
        self._timeout = timeout

    @property
    def available(self) -> bool:
        return bool(self._endpoint)

    @staticmethod
    def _to_result(payload: Any) -> DocumentUnderstanding:
        if not isinstance(payload, dict):
            raise ConversionError("AI 解析服务响应必须是 JSON 对象")
        insights: list[DocumentInsight] = []
        for item in payload.get("insights", []):
            if not isinstance(item, dict):
                continue
            kind = _KINDS.get(str(item.get("kind", "")), InsightKind.PARAGRAPH)
            bbox = item.get("bbox")
            if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                try:
                    bbox = tuple(float(value) for value in bbox)
                except (TypeError, ValueError):
                    bbox = None
            else:
                bbox = None
            insights.append(
                DocumentInsight(
                    kind=kind,
                    text=str(item.get("text", "")),
                    page=_integer(item.get("page")),
                    bbox=bbox,
                    key=item.get("key"),
                    value=item.get("value"),
                    note=str(item.get("note", "")),
                )
            )
        return DocumentUnderstanding(
            page_count=_integer(payload.get("page_count")),
            provider=str(payload.get("provider") or "http-ai"),
            summary=str(payload.get("summary", "")),
            insights=tuple(insights),
            warnings=tuple(str(item) for item in payload.get("warnings", [])),
        )

    def parse(self, document: Document) -> DocumentUnderstanding:
        path = self._storage.path_of(document)
        try:
            content = path.read_bytes()
        except OSError as error:
            raise ConversionError(f"读取待解析文档失败: {error}") from error

        body = json.dumps(
            {
                "filename": document.name,
                "content_base64": base64.b64encode(content).decode("ascii"),
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        request = urllib.request.Request(
            self._endpoint, data=body, headers=headers, method="POST"
        )
        # 解析端点通常是本机或内网服务，直连避免系统代理拦截回环地址。
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=self._timeout) as response:
                raw = response.read().decode("utf-8")
        except (OSError, TimeoutError) as error:
            raise ConversionError(f"AI 解析服务不可用: {error}") from error
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ConversionError(f"AI 解析服务返回非法 JSON: {error}") from error
        return self._to_result(payload)
