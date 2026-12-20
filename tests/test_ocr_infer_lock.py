"""RapidOCR shared singleton: inference must be serialized across threads."""

from __future__ import annotations

import threading

from convert_tool.infrastructure.ocr import engines


def test_rapidocr_inference_is_serialized_across_threads():
    barrier = threading.Barrier(2)
    active = 0
    max_active = 0
    state_lock = threading.Lock()

    class MutatingEngine:
        """Simulates RapidOCR mutating per-call state such as preprocess_op."""

        def __call__(self, array):
            nonlocal active, max_active
            with state_lock:
                active += 1
                max_active = max(max_active, active)
            threading.Event().wait(0.1)
            with state_lock:
                active -= 1
            return [], None

    engine = MutatingEngine()

    def run() -> None:
        barrier.wait(timeout=2)
        engines._rapidocr_lines(engine, b"x")

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert max_active == 1
