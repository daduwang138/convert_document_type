"""HTTP 边界模型：只保留输入校验与少量路由自算的响应结构。

应用层的 frozen dataclass 读模型直接作为 FastAPI 的 response_model，
不再为每个读模型复制一份等价的 Pydantic 模型。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from convert_tool.application.use_cases.queries import MAX_ARCHIVE_TASKS


class BatchResponse(BaseModel):
    task_ids: list[str]


class DeleteResponse(BaseModel):
    deleted: int


class HealthResponse(BaseModel):
    status: str = "ok"
    tasks: int = 0
    pending: int = 0
    running: int = 0


class ArchiveRequest(BaseModel):
    task_ids: list[str] = Field(min_length=1, max_length=MAX_ARCHIVE_TASKS)


class InsightSchema(BaseModel):
    kind: str
    text: str
    page: int = 0
    key: str | None = None
    value: str | None = None
    note: str = ""


class UnderstandingExportRequestSchema(BaseModel):
    insights: list[InsightSchema] = Field(default_factory=list)
    review_notes: str = ""
    source_name: str = "解析结果"
