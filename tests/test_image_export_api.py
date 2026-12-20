"""图片导出/像素格式选项：序列化、HTTP 入口校验与端到端转换。"""

from __future__ import annotations

import io
from datetime import datetime

import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.responses import Response
from PIL import Image

from convert_tool.config.settings import Settings
from convert_tool.domain.value_objects import FileFormat, ImageExportOptions
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import (
    download_result,
    query_tasks,
    schedule_conversions,
)
from tests.test_api import upload


@pytest.fixture
def container(tmp_path):
    return Container(Settings(storage_dir=tmp_path / "storage", web_dir=tmp_path / "web"))


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", (40, 20), (10, 200, 30))
    image.save(buffer, format="PNG", dpi=(96, 96))
    return buffer.getvalue()


def test_image_options_survive_serialization(tmp_path):
    from convert_tool.domain.entities import ConversionTask
    from convert_tool.domain.value_objects import Document
    from convert_tool.infrastructure.persistence.serialization import (
        task_from_dict,
        task_to_dict,
    )

    options = ImageExportOptions(
        preset="web",
        quality=82,
        target_size_kb=200,
        width=1280,
        height=720,
        dpi=144,
        rotate=90,
        flip="horizontal",
        background="#112233",
        color_mode="rgb",
        chroma_subsampling="444",
        metadata="safe",
        bit_depth="16",
        palette_colors=32,
        dither=False,
        tiff_compression="zip",
        frames="first",
        ico_multi_size=True,
        icc="display_p3",
    )
    task = ConversionTask.create(
        task_id="t1",
        source=Document(file_id="f1", name="a.png", format=FileFormat("png"), size=10),
        target_format=FileFormat("jpg"),
        now=datetime(2026, 12, 16, 10, 0, 0),
        image_options=options,
    )

    restored = task_from_dict(task_to_dict(task))

    assert restored.image_options == options


def test_legacy_task_payload_without_image_options_is_compatible():
    from convert_tool.infrastructure.persistence.serialization import task_from_dict

    payload = {
        "id": "t1",
        "source": {"file_id": "f1", "name": "a.png", "format": "png", "size": 10},
        "target_format": "jpg",
        "created_at": "2026-12-16T10:00:00",
        "updated_at": "2026-12-16T10:00:00",
        "status": "pending",
        "progress": 0,
    }
    assert task_from_dict(payload).image_options is None


def test_api_accepts_image_options_persists_and_converts(container):
    background = BackgroundTasks()
    response = schedule_conversions(
        background,
        container,
        [upload("photo.png", _png_bytes())],
        "jpg",
        image_preset="web",
        quality="75",
        width="10",
        rotate="90",
        background="white",
        color_mode="rgb",
        chroma_subsampling="444",
        metadata="strip",
    )

    stored = container._tasks.get(response.task_ids[0])
    assert stored.image_options == ImageExportOptions(
        preset="web",
        quality=75,
        width=10,
        rotate=90,
        background="white",
        color_mode="rgb",
        chroma_subsampling="444",
        metadata="strip",
    )
    for pending in background.tasks:
        pending.func(*pending.args, **pending.kwargs)

    tasks = query_tasks(container, Response(), ids=response.task_ids[0], limit=None)
    assert tasks[0].status == "completed"
    result = download_result(response.task_ids[0], container)
    with Image.open(result.path) as image:
        assert image.format == "JPEG"
        assert image.mode == "RGB"
        # 先顺时针转 90° 得到 20×40，再按最大宽度 10 等比缩放为 10×20。
        assert image.size == (10, 20)
        assert image.getpixel((5, 5)) == pytest.approx((10, 200, 30), abs=25)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("quality", "0"),
        ("quality", "abc"),
        ("rotate", "45"),
        ("background", "purple"),
        ("color_mode", "cmyk"),
        ("chroma_subsampling", "411"),
        ("metadata", "unknown"),
        ("target_size_kb", "0"),
        ("width", "-5"),
        ("bit_depth", "12"),
        ("palette_colors", "1"),
        ("palette_colors", "257"),
        ("dither", "maybe"),
        ("tiff_compression", "brotli"),
        ("frames", "middle"),
        ("ico_multi_size", "maybe"),
        ("icc", "prophoto"),
    ],
)
def test_api_rejects_invalid_image_options(container, field, value):
    with pytest.raises(HTTPException) as error:
        schedule_conversions(
            BackgroundTasks(),
            container,
            [upload("photo.png", _png_bytes())],
            "jpg",
            **{field: value},
        )
    assert error.value.status_code == 400
    assert "图片导出参数" in str(error.value.detail)


def test_api_p1_options_reach_converter_and_persist(container):
    background = BackgroundTasks()
    response = schedule_conversions(
        background,
        container,
        [upload("pixel.png", _png_bytes())],
        "tiff",
        color_mode="indexed",
        palette_colors="8",
        dither="false",
        tiff_compression="zip",
        frames="first",
        icc="strip",
    )
    stored = container._tasks.get(response.task_ids[0])
    assert stored.image_options.palette_colors == 8
    assert stored.image_options.dither is False
    assert stored.image_options.tiff_compression == "zip"
    assert stored.image_options.frames == "first"
    assert stored.image_options.icc == "strip"
    for pending in background.tasks:
        pending.func(*pending.args, **pending.kwargs)
    tasks = query_tasks(container, Response(), ids=response.task_ids[0], limit=None)
    assert tasks[0].status == "completed"
    result = download_result(response.task_ids[0], container)
    with Image.open(result.path) as image:
        assert image.format == "TIFF"
        assert image.mode == "P"
        assert len(image.getcolors() or []) <= 8


@pytest.mark.parametrize(("target", "expected"), [("avif", "AVIF"), ("heic", "HEIF")])
def test_api_p2_avif_and_heic_output(container, target, expected):
    background = BackgroundTasks()
    response = schedule_conversions(
        background,
        container,
        [upload("photo.png", _png_bytes())],
        target,
        quality="70",
        icc="strip",
    )
    for pending in background.tasks:
        pending.func(*pending.args, **pending.kwargs)
    tasks = query_tasks(container, Response(), ids=response.task_ids[0], limit=None)
    assert tasks[0].status == "completed"
    result = download_result(response.task_ids[0], container)
    with Image.open(result.path) as image:
        assert image.format == expected
        assert image.size == (40, 20)
