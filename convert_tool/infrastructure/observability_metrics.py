from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

REGISTRY = CollectorRegistry(auto_describe=True)

REQUESTS = Counter(
    "convert_requests_total",
    "HTTP 请求总数",
    ["method", "path", "status"],
    registry=REGISTRY,
)
REQUEST_DURATION = Histogram(
    "convert_request_duration_seconds",
    "HTTP 请求耗时",
    ["method", "path"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, float("inf")),
    registry=REGISTRY,
)
ACTIVE_TASKS = Gauge(
    "convert_active_tasks",
    "当前进行中的任务数",
    registry=REGISTRY,
)
TASK_TRANSITIONS = Counter(
    "convert_task_transitions_total",
    "任务状态迁移次数",
    ["status"],
    registry=REGISTRY,
)


def observe_request(method: str, path: str, status: int, seconds: float) -> None:
    REQUESTS.labels(method, path, str(status)).inc()
    REQUEST_DURATION.labels(method, path).observe(seconds)


def set_active_tasks(count: int) -> None:
    ACTIVE_TASKS.set(count)


def record_transition(status: str) -> None:
    TASK_TRANSITIONS.labels(status).inc()
