from __future__ import annotations

from convert_tool.application.use_cases.transformation_sources import (
    TransformationSnapshot,
)
from convert_tool.application.use_cases.transformations import (
    ListTransformationsUseCase,
)


class CountingSource:
    def __init__(self) -> None:
        self.calls = 0

    def transformations(self):
        self.calls += 1
        return [
            TransformationSnapshot(
                kind="conversion",
                source="a",
                target="b",
                identifier="a->b",
                label="A to B",
                quality="high",
                available=True,
                reason="",
                min_files=1,
                max_files=1,
            )
        ]


def test_cache_avoids_repeated_source_calls():
    source = CountingSource()
    use_case = ListTransformationsUseCase([source])

    assert len(use_case.execute()) == 1
    assert len(use_case.execute()) == 1
    assert source.calls == 1


def test_refresh_forces_recompute():
    source = CountingSource()
    use_case = ListTransformationsUseCase([source])

    use_case.execute()
    use_case.refresh()

    assert source.calls == 2
