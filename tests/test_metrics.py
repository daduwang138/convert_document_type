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


def test_metric_path_uses_route_template():
    from types import SimpleNamespace

    from convert_tool.interfaces.http.app import _metric_path

    request = SimpleNamespace(
        scope={"route": SimpleNamespace(path="/api/tasks/{task_id}/result")},
        url=SimpleNamespace(path="/api/tasks/abc-123/result"),
    )
    assert _metric_path(request) == "/api/tasks/{task_id}/result"

    assert _metric_path(SimpleNamespace(scope={})) == "unmatched"
