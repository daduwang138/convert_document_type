from __future__ import annotations

from .exceptions import UnsupportedConversionError
from .ports import CapabilityCatalog
from .value_objects import Capability, ConversionKey


class ConversionPolicy:
    def __init__(self, catalog: CapabilityCatalog) -> None:
        self._catalog = catalog

    def require(self, key: ConversionKey) -> Capability:
        capability = self._catalog.find(key)
        if capability is None:
            raise UnsupportedConversionError(f"暂不支持该转换: {key}")
        if not capability.available:
            raise UnsupportedConversionError(capability.reason or f"该转换当前不可用: {key}")
        return capability
