from __future__ import annotations

from convert_tool.infrastructure.resilience import CircuitBreaker


def test_closed_by_default():
    assert CircuitBreaker().open is False


def test_opens_after_threshold_and_resets_after_cooldown():
    breaker = CircuitBreaker(threshold=2, cooldown_seconds=0.01)
    breaker.record_failure()
    assert breaker.open is False
    breaker.record_failure()
    assert breaker.open is True

    import time

    time.sleep(0.02)
    assert breaker.open is False


def test_success_resets_failures():
    breaker = CircuitBreaker(threshold=2, cooldown_seconds=30)
    breaker.record_failure()
    breaker.record_success()
    breaker.record_failure()

    assert breaker.open is False
