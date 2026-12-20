from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from convert_tool.config.settings import Settings
from convert_tool.infrastructure.auth import (
    authenticate,
    validate_binding,
    validate_host,
    validate_origin,
)


def _settings(host: str = "127.0.0.1", token: str | None = None) -> Settings:
    return Settings(Path("/tmp/s"), Path("/tmp/w"), host=host, api_token=token)


def _request(
    path: str = "/api/tasks",
    header: str = "",
    method: str = "GET",
    hostname: str = "127.0.0.1",
    origin: str | None = None,
    scheme: str = "http",
    port: int | None = 8000,
) -> SimpleNamespace:
    headers = {"Authorization": header} if header else {}
    if origin is not None:
        headers["origin"] = origin
    return SimpleNamespace(
        url=SimpleNamespace(path=path, hostname=hostname, scheme=scheme, port=port),
        headers=headers,
        method=method,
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


def test_health_is_public_but_metrics_requires_token():
    settings = _settings(token="secret")
    authenticate(_request("/api/health"), settings)
    with pytest.raises(HTTPException):
        authenticate(_request("/api/metrics"), settings)
    authenticate(_request("/api/metrics", header="Bearer secret"), settings)


def test_metrics_stays_open_without_token():
    authenticate(_request("/api/metrics"), _settings())


def test_non_ascii_bearer_token_is_rejected_not_crashing():
    settings = _settings(token="secret")
    with pytest.raises(HTTPException) as raised:
        authenticate(_request(header="Bearer s\u00e9cret"), settings)
    assert raised.value.status_code == 401


@pytest.mark.parametrize("hostname", ["localhost", "127.0.0.1", "::1", "127.0.0.2"])
def test_loopback_host_headers_are_accepted(hostname):
    validate_host(_request(hostname=hostname), _settings())


def test_rebinding_host_header_is_rejected():
    # 攻击者域名解析到 127.0.0.1 时，浏览器会带上该域名的 Host。
    with pytest.raises(HTTPException) as raised:
        validate_host(_request(hostname="evil.example"), _settings())
    assert raised.value.status_code == 400


def test_host_header_is_not_restricted_for_lan_binding():
    validate_host(_request(hostname="192.168.1.5"), _settings(host="0.0.0.0", token="secret"))


@pytest.mark.parametrize(
    ("origin", "hostname"),
    [
        ("http://localhost:8000", "localhost"),
        ("http://127.0.0.1:8000", "127.0.0.1"),
        ("http://[::1]:8000", "::1"),
    ],
)
def test_same_origin_writes_are_accepted(origin, hostname):
    validate_origin(_request(method="POST", origin=origin, hostname=hostname), _settings())


@pytest.mark.parametrize(
    ("origin", "hostname"),
    [
        ("http://localhost:3000", "localhost"),  # 其它本机端口上的页面
        ("http://localhost:8000", "127.0.0.1"),  # 回环但不同主机名
        ("https://localhost:8000", "localhost"),  # 协议不同
    ],
)
def test_other_loopback_origins_are_rejected(origin, hostname):
    with pytest.raises(HTTPException) as raised:
        validate_origin(_request(method="POST", origin=origin, hostname=hostname), _settings())
    assert raised.value.status_code == 403


def test_writes_without_origin_header_are_accepted():
    # curl / 脚本等非浏览器客户端不带 Origin，也不受浏览器同源策略约束。
    validate_origin(_request(method="POST"), _settings())


@pytest.mark.parametrize("origin", ["https://evil.example", "null"])
def test_cross_origin_writes_are_rejected(origin):
    with pytest.raises(HTTPException) as raised:
        validate_origin(
            _request(path="/api/conversions", method="POST", origin=origin), _settings()
        )
    assert raised.value.status_code == 403


def test_cross_origin_reads_are_left_to_browser_policy():
    # 读取由同源策略保护；重绑定读取已由 Host 校验拦截，这里不再重复拒绝。
    validate_origin(_request(method="GET", origin="https://evil.example"), _settings())


def test_origin_check_defers_to_token_or_lan_binding():
    foreign = _request(path="/api/conversions", method="POST", origin="https://evil.example")
    validate_origin(foreign, _settings(token="secret"))
    validate_origin(foreign, _settings(host="0.0.0.0", token="secret"))


def test_index_and_static_resources_are_public_for_token_bootstrap():
    settings = _settings(token="secret")
    authenticate(_request("/"), settings)
    authenticate(_request("/?token=secret"), settings)
    authenticate(_request("/static/app.js"), settings)
    authenticate(_request("/favicon.ico"), settings)
    with pytest.raises(HTTPException):
        authenticate(_request("/api/tasks"), settings)
