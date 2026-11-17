from __future__ import annotations

from convert_tool.application.dto import CapabilitySnapshot
from convert_tool.application.use_cases.ocr import OcrStatusSnapshot
from convert_tool.application.use_cases.transformations import (
    ListTransformationsUseCase,
)


class CountingCapabilities:
    def __init__(self) -> None:
        self.calls = 0

    def execute(self):
        self.calls += 1
        return (
            CapabilitySnapshot(
                source="a",
                target="b",
                label="A to B",
                quality="high",
                available=True,
                reason="",
            ),
        )


class EmptyOperations:
    def execute(self):
        return ()


class OnlineOcr:
    def execute(self):
        return OcrStatusSnapshot("stub", True, "")


def build_use_case(capabilities) -> ListTransformationsUseCase:
    return ListTransformationsUseCase(capabilities, EmptyOperations(), OnlineOcr(), ())


def test_cache_avoids_repeated_capability_calls():
    capabilities = CountingCapabilities()
    use_case = build_use_case(capabilities)

    first = use_case.execute()
    second = use_case.execute()

    assert first == second
    assert len(first) == 3  # conversion + ocr + understanding
    assert capabilities.calls == 1


def test_refresh_forces_recompute():
    capabilities = CountingCapabilities()
    use_case = build_use_case(capabilities)

    use_case.execute()
    use_case.refresh()

    assert capabilities.calls == 2
