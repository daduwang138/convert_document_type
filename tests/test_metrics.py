from __future__ import annotations

from convert_tool.infrastructure.observability_metrics import (
    REGISTRY,
    REQUESTS,
    observe_request,
)
from convert_tool.interfaces.http.routers import metrics


def test_metrics_endpoint_exposes_request_counters():
    observe_request("GET", "/api/health", 200, 0.01)

    response = metrics()

    assert response.status_code == 200
    body = response.body.decode("utf-8")
    assert "convert_requests_total" in body
    assert "convert_request_duration_seconds" in body
    assert "convert_active_tasks" in body
    assert "convert_task_transitions_total" in body


def test_metrics_use_isolated_registry():
    assert REGISTRY is not None
    assert REQUESTS._name == "convert_requests"
