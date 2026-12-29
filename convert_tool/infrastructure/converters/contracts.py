from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from convert_tool.domain.exceptions import TaskCancelledError
from convert_tool.domain.value_objects import (
    ArtifactInfo,
    ConversionKey,
    ImageExportOptions,
    LayoutMode,
)

# 多帧图片转 PDF 必须全部帧同时驻留内存（PIL save_all 的约束），
# 转换器与文档操作共用同一上限。
MAX_IMAGE_FRAMES = 200


@dataclass(frozen=True)
class ConversionContext:
    key: ConversionKey
    source_path: Path
    target_path: Path
    should_abort: Callable[[], bool] | None = None
    # 落版方式（PDF → Word 有效）：None 表示按引擎默认（环境变量）走
    layout: LayoutMode | None = None
    # 图片导出/像素格式参数（图片 → 图片有效）：None 表示转换器默认
    image_options: ImageExportOptions | None = None
    # 进度上报：转换器在页级循环里调用，参数为 0–100 的完成百分比。
    # 由应用层注入（写库节流在应用层做），转换器只管如实上报。
    report_progress: Callable[[int], None] | None = None
    # 产物形态上报（目前仅 PDF → Word）：转换完成、产物定稿后调用一次。
    report_artifact: Callable[[ArtifactInfo], None] | None = None

    def publish_artifact(self, info: ArtifactInfo) -> None:
        """上报最终产物形态摘要；未接入回调时为空操作，不影响转换结果。"""
        if self.report_artifact is not None:
            self.report_artifact(info)

    def abort_if_requested(self) -> None:
        if self.should_abort is not None and self.should_abort():
            raise TaskCancelledError(f"任务在 {self.key} 转换过程中被取消")

    def progress(self, percent: float) -> None:
        """上报完成百分比；长任务在页级进度点检查取消，尽早中断。

        0–100 映射到任务进度区间由调用方决定。取消检查放在进度回调前后，
        让 OCR/切片等逐页循环在下一次进度点即可抛出 TaskCancelledError。
        """
        self.abort_if_requested()
        if self.report_progress is not None:
            self.report_progress(int(max(0, min(100, percent))))
        self.abort_if_requested()


class Converter(Protocol):
    """执行转换。

    返回实际结果的扩展名（带点，如 ".zip"）；与目标格式一致时返回 None。
    用于输出格式随内容变化的转换（例：PDF 多页转 PNG 时自动打包为 ZIP）。
    """

    def convert(self, context: ConversionContext) -> str | None: ...


class ScannedPdfFallback(Protocol):
    """扫描件 PDF（无文本层）转可编辑 DOCX 的回退处理器。

    由组合根注入，转换器只判断"是否需要回退"，不关心 OCR 如何装配。
    """

    def convert(self, context: ConversionContext) -> None: ...
