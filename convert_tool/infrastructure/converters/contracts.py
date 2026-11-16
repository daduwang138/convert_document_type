from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from convert_tool.domain.exceptions import TaskCancelledError
from convert_tool.domain.value_objects import ConversionKey


@dataclass(frozen=True)
class ConversionContext:
    key: ConversionKey
    source_path: Path
    target_path: Path
    should_abort: Callable[[], bool] | None = None

    def abort_if_requested(self) -> None:
        if self.should_abort is not None and self.should_abort():
            raise TaskCancelledError(f"任务在 {self.key} 转换过程中被取消")


class Converter(Protocol):
    def convert(self, context: ConversionContext) -> None: ...
