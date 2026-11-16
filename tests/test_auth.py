from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from convert_tool.config.settings import Settings
from convert_tool.infrastructure.auth import authenticate, validate_binding


def _settings(host: str = "127.0.0.1", token: str | None = None) -> Settings:
    return Settings(Path("/tmp/s"), Path("/tmp/w"), host=host, api_token=token)


def _request(path: str = "/api/tasks", header: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        url=SimpleNamespace(path=path),
        headers={"Authorization": header} if header else {},
    )


def test_loopback_without_token_is_allowed():
    validate_binding(_settings())


def test_non_loopback_without_token_fails_fast():
    with pytest.raises(ValueError, match="CONVERT_API_TOKEN"):
        validate_binding(_settings(host="0.0.0.0"))


def test_non_loopback_with_token_is_allowed():
    validate_binding(_settings(host="0.0.0.0", token="secret"))


def test_no_token_configuration_allows_all():
    settings = _settings()
    authenticate(_request(), settings)


def test_bearer_token_is_required():
    settings = _settings(token="secret")
    authenticate(_request(header="Bearer secret"), settings)
    with pytest.raises(HTTPException) as raised:
        authenticate(_request(), settings)
    assert raised.value.status_code == 401
    with pytest.raises(HTTPException):
        authenticate(_request(header="Bearer wrong"), settings)


def test_health_and_metrics_are_public():
    settings = _settings(token="secret")
    authenticate(_request("/api/health"), settings)
    authenticate(_request("/api/metrics"), settings)


def test_index_and_static_resources_are_public_for_token_bootstrap():
    settings = _settings(token="secret")
    authenticate(_request("/"), settings)
    authenticate(_request("/?token=secret"), settings)
    authenticate(_request("/static/app.js"), settings)
    authenticate(_request("/favicon.ico"), settings)
    with pytest.raises(HTTPException):
        authenticate(_request("/api/tasks"), settings)
