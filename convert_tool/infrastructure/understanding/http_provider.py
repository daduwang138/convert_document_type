from __future__ import annotations

import base64
import json
import urllib.request
from typing import Any

from convert_tool.domain.exceptions import ConversionError, StorageError
from convert_tool.domain.ports import UploadStore
from convert_tool.domain.value_objects import (
    Document,
    DocumentInsight,
    DocumentUnderstanding,
    InsightKind,
)
from convert_tool.infrastructure.resilience import CircuitBreaker

_KINDS = {item.value: item for item in InsightKind}

MAX_REQUEST_BYTES = 20 * 1024 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_INSIGHTS = 2000
MAX_TEXT_CHARS = 4000


def _text(value: Any) -> str:
    return str(value)[:MAX_TEXT_CHARS] if value is not None else ""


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
        self._breaker = CircuitBreaker()

    @property
    def available(self) -> bool:
        return bool(self._endpoint) and not self._breaker.open

    @property
    def formats(self) -> tuple[str, ...]:
        return ("pdf",)

    @staticmethod
    def _to_result(payload: Any) -> DocumentUnderstanding:
        if not isinstance(payload, dict):
            raise ConversionError("AI 解析服务响应必须是 JSON 对象")
        raw_insights = payload.get("insights", [])
        raw_warnings = payload.get("warnings", [])
        if not isinstance(raw_insights, list):
            raise ConversionError("AI 解析服务响应的 insights 必须是数组")
        if not isinstance(raw_warnings, list):
            raise ConversionError("AI 解析服务响应的 warnings 必须是数组")
        if len(raw_insights) > MAX_INSIGHTS:
            raise ConversionError("AI 解析服务返回的条目过多")
        insights: list[DocumentInsight] = []
        for item in raw_insights:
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
                    text=_text(item.get("text")),
                    page=_integer(item.get("page")),
                    bbox=bbox,
                    key=_text(item.get("key")) or None,
                    value=_text(item.get("value")) or None,
                    note=_text(item.get("note")),
                )
            )
        return DocumentUnderstanding(
            page_count=_integer(payload.get("page_count")),
            provider=_text(payload.get("provider")) or "http-ai",
            summary=_text(payload.get("summary")),
            insights=tuple(insights),
            warnings=tuple(_text(item) for item in raw_warnings),
        )

    def parse(self, document: Document) -> DocumentUnderstanding:
        # 先用 Document.size 预判，避免把超大文件整份读进内存再拒绝。
        if document.size > MAX_REQUEST_BYTES:
            raise ConversionError("待解析文档过大，无法发送给 AI 解析服务")
        try:
            content = self._storage.read_bytes(document)
        except (OSError, StorageError) as error:
            raise ConversionError("无法读取待解析文档，请重新上传") from error
        if len(content) > MAX_REQUEST_BYTES:
            raise ConversionError("待解析文档过大，无法发送给 AI 解析服务")

        body = json.dumps(
            {
                "filename": document.name,
                "content_base64": base64.b64encode(content).decode("ascii"),
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        request = urllib.request.Request(self._endpoint, data=body, headers=headers, method="POST")
        # 解析端点通常是本机或内网服务，直连避免系统代理拦截回环地址。
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=self._timeout) as response:
                raw_bytes = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw_bytes) > MAX_RESPONSE_BYTES:
                    raise ConversionError("AI 解析服务响应过大")
                raw = raw_bytes.decode("utf-8", errors="replace")
        except (OSError, TimeoutError) as error:
            self._breaker.record_failure()
            raise ConversionError("AI 解析服务不可用，请检查配置或稍后重试") from error
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as error:
            self._breaker.record_failure()
            raise ConversionError("AI 解析服务返回非法 JSON") from error
        result = self._to_result(payload)
        self._breaker.record_success()
        return result
