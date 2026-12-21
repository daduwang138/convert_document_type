"""表单参数 schema：路由不再逐个声明参数，参数名集中在这里。

为什么：过去 `/operations` 路由签名里有 50 个 `Form(None)` 参数、`/conversions` 有
19 个，新增一个操作参数要改接口层签名，OpenAPI 上是所有操作的参数大杂烩。现在把
参数名收敛成两个表单模型，由路由整体绑定：

* 未在模型里的字段一律忽略（与既有「未声明字段被丢弃」的契约一致）；
* 取值与类型校验仍在 `infrastructure/operations/params.py`，接口层只做编解码；
* 前端字段定义与本 schema 的一致性由 `tests/test_operation_fields_shared.py` 锁住。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class OperationForm(BaseModel):
    """`POST /api/operations` 的可选参数（operation / files 之外的字段）。"""

    model_config = ConfigDict(extra="ignore")

    position: str | None = None
    start: str | None = None
    angle: str | None = None
    left: str | None = None
    right: str | None = None
    top: str | None = None
    bottom: str | None = None
    text: str | None = None
    opacity: str | None = None
    user_pw: str | None = None
    owner_pw: str | None = None
    password: str | None = None
    fields: str | None = None
    level: str | None = None
    context_lines: str | None = None
    threshold: str | None = None
    action: str | None = None
    mode: str | None = None
    pages: str | None = None
    count: str | None = None
    per_sheet: str | None = None
    rows: str | None = None
    cols: str | None = None
    overlap_mm: str | None = None
    toc: str | None = None
    types: str | None = None
    dpi: str | None = None
    template: str | None = None
    min_fields: str | None = None
    replacements: str | None = None
    bookmark: str | None = None
    direction: str | None = None
    columns: str | None = None
    gap: str | None = None
    background: str | None = None
    max_width: str | None = None
    format: str | None = None
    quality: str | None = None
    fit: str | None = None
    page: str | None = None
    rect: str | None = None
    x: str | None = None
    y: str | None = None
    width: str | None = None
    anchor: str | None = None
    style: str | None = None
    content: str | None = None
    field_name: str | None = None
    field_value: str | None = None
    field_type: str | None = None


class ImageOptionsForm(BaseModel):
    """`POST /api/conversions` 的图片导出选项（target_format / password / layout 之外）。"""

    model_config = ConfigDict(extra="ignore")

    image_preset: str | None = None
    quality: str | None = None
    target_size_kb: str | None = None
    width: str | None = None
    height: str | None = None
    dpi: str | None = None
    rotate: str | None = None
    flip: str | None = None
    background: str | None = None
    color_mode: str | None = None
    chroma_subsampling: str | None = None
    metadata: str | None = None
    bit_depth: str | None = None
    palette_colors: str | None = None
    dither: str | None = None
    tiff_compression: str | None = None
    frames: str | None = None
    ico_multi_size: str | None = None
    icc: str | None = None


# 参数名白名单：直接取自模型字段，避免再维护一份平行清单。
OPERATION_PARAMS: tuple[str, ...] = tuple(OperationForm.model_fields)
IMAGE_OPTION_PARAMS: tuple[str, ...] = tuple(ImageOptionsForm.model_fields)


def provided(form: BaseModel) -> dict[str, Any]:
    """只保留实际传入的字段；未传字段不进入参数袋（与既有 `is not None` 过滤一致）。"""
    return {name: value for name, value in form.model_dump().items() if value is not None}
