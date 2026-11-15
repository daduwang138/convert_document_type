from __future__ import annotations

from dataclasses import dataclass, replace

from convert_tool.domain.exceptions import UnsupportedConversionError
from convert_tool.domain.value_objects import Capability, ConversionKey, Quality

from .contracts import Converter
from ..probers import Prober


@dataclass(frozen=True)
class ConversionRegistration:
    key: ConversionKey
    converter: Converter
    quality: Quality
    label: str
    available: bool = True
    reason: str = ""


class ConverterRegistry:
    def __init__(
        self,
        registrations: list[ConversionRegistration],
        probers: dict[ConversionKey, Prober] | None = None,
    ) -> None:
        self._items = {item.key: item for item in registrations}
        self._probers = dict(probers or {})

    def _effective(self, registration: ConversionRegistration) -> ConversionRegistration:
        prober = self._probers.get(registration.key)
        if prober is None:
            return registration
        available, reason = prober()
        return replace(registration, available=available, reason=reason)

    @staticmethod
    def _to_capability(registration: ConversionRegistration) -> Capability:
        return Capability(
            key=registration.key,
            quality=registration.quality,
            label=registration.label,
            available=registration.available,
            reason=registration.reason,
        )

    def find(self, key: ConversionKey) -> Capability | None:
        registration = self._items.get(key)
        return self._to_capability(self._effective(registration)) if registration else None

    def resolve(self, key: ConversionKey) -> Converter:
        registration = self._items.get(key)
        if registration is None:
            raise UnsupportedConversionError(f"暂不支持该转换: {key}")
        effective = self._effective(registration)
        if not effective.available:
            raise UnsupportedConversionError(
                effective.reason or f"该转换当前不可用: {key}"
            )
        return effective.converter

    def capabilities(self) -> tuple[Capability, ...]:
        return tuple(
            self._to_capability(self._effective(item))
            for item in self._items.values()
        )

    def refresh(self) -> None:
        for prober in set(self._probers.values()):
            refresher = getattr(prober, "refresh", None)
            if refresher is not None:
                refresher()
