from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from convert_tool.domain.value_objects import ConversionKey


@dataclass(frozen=True)
class ConversionContext:
    key: ConversionKey
    source_path: Path
    target_path: Path


class Converter(Protocol):
    def convert(self, context: ConversionContext) -> None: ...
