from __future__ import annotations

from dataclasses import dataclass

from convert_tool.domain.exceptions import UnsupportedConversionError
from convert_tool.domain.value_objects import Capability, ConversionKey, Quality

from .contracts import Converter


@dataclass(frozen=True)
class ConversionRegistration:
    key: ConversionKey
    converter: Converter
    quality: Quality
    label: str
    available: bool = True
    reason: str = ""


class ConverterRegistry:
    def __init__(self, registrations: list[ConversionRegistration]) -> None:
        self._items = {item.key: item for item in registrations}

    def _to_capability(self, registration: ConversionRegistration) -> Capability:
        return Capability(
            key=registration.key,
            quality=registration.quality,
            label=registration.label,
            available=registration.available,
            reason=registration.reason,
        )

    def find(self, key: ConversionKey) -> Capability | None:
        registration = self._items.get(key)
        return self._to_capability(registration) if registration else None

    def resolve(self, key: ConversionKey) -> Converter:
        registration = self._items.get(key)
        if registration is None:
            raise UnsupportedConversionError(f"暂不支持该转换: {key}")
        if not registration.available:
            raise UnsupportedConversionError(
                registration.reason or f"该转换当前不可用: {key}"
            )
        return registration.converter

    def capabilities(self) -> tuple[Capability, ...]:
        return tuple(self._to_capability(item) for item in self._items.values())
