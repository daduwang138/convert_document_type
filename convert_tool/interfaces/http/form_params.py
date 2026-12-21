"""表单参数 schema：路由不再逐个声明参数，参数名集中在这里。

为什么：过去 `/operations` 路由签名里有 50 个 `Form(None)` 参数、`/conversions` 有
19 个，新增一个操作参数要改接口层签名，OpenAPI 上是所有操作的参数大杂烩。现在把
参数名收敛成两个表单模型，由路由整体绑定：

* 未在模型里的字段一律忽略（与既有「未声明字段被丢弃」的契约一致）；
* 取值与类型校验仍在 `infrastructure/operations/params.py`，接口层只做编解码；
* 前端字段定义与本 schema 的一致性由 `tests/test_operation_fields_shared.py` 锁住。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from convert_tool.domain.value_objects import ImageExportOptions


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


def _image_form_text(value: str | None) -> str | None:
    """空串与未传（None）统一视为未设置。"""
    text = value.strip() if value else ""
    return text or None


def _image_form_int(name: str, value: str | None, default: int | None = None) -> int | None:
    text = _image_form_text(value)
    if text is None:
        return default
    try:
        return int(text)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"图片导出参数 {name} 必须是整数") from None


def _image_form_int_or_default(name: str, value: str | None, default: int) -> int:
    resolved = _image_form_int(name, value, default)
    return default if resolved is None else resolved


def _image_form_float(name: str, value: str | None) -> float | None:
    text = _image_form_text(value)
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"图片导出参数 {name} 必须是数字") from None


def _image_form_bool(name: str, value: str | None, default: bool) -> bool:
    text = _image_form_text(value)
    if text is None:
        return default
    lowered = text.lower()
    if lowered in ("true", "1", "yes", "on"):
        return True
    if lowered in ("false", "0", "no", "off"):
        return False
    raise HTTPException(status_code=400, detail=f"图片导出参数 {name} 必须是布尔值")


def parse_image_options(fields: Mapping[str, str | None]) -> ImageExportOptions | None:
    """`fields` 的键与 `create_conversions` 路由的同名表单参数一一对应。"""
    if all(_image_form_text(value) is None for value in fields.values()):
        return None
    text = _image_form_text
    try:
        return ImageExportOptions(
            preset=text(fields.get("image_preset")) or "custom",
            quality=_image_form_int_or_default("quality", fields.get("quality"), 90),
            target_size_kb=_image_form_int("target_size_kb", fields.get("target_size_kb")),
            width=_image_form_int("width", fields.get("width")),
            height=_image_form_int("height", fields.get("height")),
            dpi=_image_form_float("dpi", fields.get("dpi")),
            rotate=_image_form_int_or_default("rotate", fields.get("rotate"), 0),
            flip=text(fields.get("flip")) or "none",
            background=text(fields.get("background")) or "keep",
            color_mode=text(fields.get("color_mode")) or "auto",
            chroma_subsampling=text(fields.get("chroma_subsampling")) or "auto",
            metadata=text(fields.get("metadata")) or "strip",
            bit_depth=text(fields.get("bit_depth")) or "auto",
            palette_colors=_image_form_int_or_default(
                "palette_colors", fields.get("palette_colors"), 256
            ),
            dither=_image_form_bool("dither", fields.get("dither"), True),
            tiff_compression=text(fields.get("tiff_compression")) or "lzw",
            frames=text(fields.get("frames")) or "all",
            ico_multi_size=_image_form_bool("ico_multi_size", fields.get("ico_multi_size"), False),
            icc=text(fields.get("icc")) or "keep",
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=f"图片导出参数错误：{error}") from None
