from __future__ import annotations

import hmac
import ipaddress
import logging
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from convert_tool.config.settings import Settings

if TYPE_CHECKING:
    from fastapi import Request

logger = logging.getLogger(__name__)

_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
# 健康检查供启动探测与探针使用，必须匿名可达；其余 /api 在配置了 token 后一律鉴权。
_PUBLIC_PATHS = frozenset({"/api/health"})
# 会改变服务状态的请求方法：这些请求才需要校验来源（GET 由浏览器同源策略保护）。
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_DEFAULT_PORTS = {"http": 80, "https": 443, "ws": 80, "wss": 443}


def _needs_auth(path: str) -> bool:
    """只保护 API：首页与静态资源必须可匿名加载，否则 ?token= 初始化死锁。"""
    return path.startswith("/api/") and path not in _PUBLIC_PATHS


def _normalize(host: str) -> str:
    return host.strip().strip("[]").lower()


def _is_loopback_host(host: str) -> bool:
    normalized = _normalize(host)
    if normalized in _LOOPBACK:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _reject(status_code: int, detail: str):
    from fastapi import HTTPException

    return HTTPException(status_code=status_code, detail=detail)


def validate_binding(settings: Settings) -> None:
    """非回环绑定必须设置 token，避免把工具意外暴露到内网。"""
    if _is_loopback_host(settings.host):
        return
    if not settings.api_token:
        raise ValueError(
            "非回环绑定必须设置 CONVERT_API_TOKEN；如仅限本机使用，请将 CONVERT_HOST 设为 127.0.0.1"
        )


def authenticate(request: Request, settings: Settings) -> None:
    if not settings.api_token:
        return
    if not _needs_auth(request.url.path):
        return
    header = request.headers.get("Authorization", "")
    supplied = header[7:] if header.startswith("Bearer ") else ""
    # 按字节比较：str 形式的 compare_digest 遇到非 ASCII 字符会抛 TypeError（变成 500）。
    presented = supplied.encode("utf-8")
    expected = settings.api_token.encode("utf-8")
    if not supplied or not hmac.compare_digest(presented, expected):
        raise _reject(401, "unauthorized")


def validate_host(request: Request, settings: Settings) -> None:
    """回环绑定时只接受本机 Host 头。

    浏览器会把访问地址原样放进 Host；攻击者用自己的域名解析到 127.0.0.1（DNS 重绑定）
    就能以同源身份读取本机的任务与结果。绑定到网卡地址或 0.0.0.0 时客户端的 Host
    不可枚举，不做限制，由 token 保护。
    """
    if not _is_loopback_host(settings.host):
        return
    hostname = request.url.hostname or ""
    if _is_loopback_host(hostname):
        return
    raise _reject(400, "invalid host header")


def validate_origin(request: Request, settings: Settings) -> None:
    """回环绑定且未配置 token 时，只接受与本服务同源的写请求。

    跨站表单 POST 不需要预检，恶意网页可以直接向本服务提交任务、占用 CPU 与磁盘。
    浏览器对这类请求一定会带 Origin；非浏览器客户端（curl / 脚本）没有 Origin，放行。
    同源按 scheme + host + port 严格比对，其它本机端口上的页面（开发服务器等）不发来源。
    配置了 token 或绑定非回环地址时，跨源请求拿不到 token，交给鉴权处理。
    """
    if settings.api_token or not _is_loopback_host(settings.host):
        return
    if request.method not in _UNSAFE_METHODS or not request.url.path.startswith("/api/"):
        return
    origin = request.headers.get("origin")
    if not origin:
        return
    if _is_same_origin(origin, request.url):
        return
    raise _reject(403, "cross-origin request rejected")


def _is_same_origin(origin: str, request_url: object) -> bool:
    parsed = urlparse(origin)
    scheme = (getattr(request_url, "scheme", "") or "").lower()
    if parsed.scheme.lower() != scheme:
        return False
    if _normalize(parsed.hostname or "") != _normalize(getattr(request_url, "hostname", "") or ""):
        return False
    port = getattr(request_url, "port", None)
    if port is None:
        port = _DEFAULT_PORTS.get(scheme)
    origin_port = parsed.port
    if origin_port is None:
        origin_port = _DEFAULT_PORTS.get(parsed.scheme.lower())
    return origin_port == port
