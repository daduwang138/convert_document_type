from __future__ import annotations

import hmac
import ipaddress
import logging
from typing import TYPE_CHECKING

from convert_tool.config.settings import Settings

if TYPE_CHECKING:
    from fastapi import Request

logger = logging.getLogger(__name__)

_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
_PUBLIC_PATHS = frozenset({"/api/health", "/api/metrics"})


def _needs_auth(path: str) -> bool:
    """只保护 API：首页与静态资源必须可匿名加载，否则 ?token= 初始化死锁。"""
    return path.startswith("/api/") and path not in _PUBLIC_PATHS


def validate_binding(settings: Settings) -> None:
    """非回环绑定必须设置 token，避免把工具意外暴露到内网。"""
    host = settings.host.strip().strip("[]")
    if host in _LOOPBACK:
        return
    try:
        address = ipaddress.ip_address(host)
        if address.is_loopback:
            return
    except ValueError:
        pass  # 0.0.0.0 / 域名 / 网卡地址等一律要求 token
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
    if not supplied or not hmac.compare_digest(supplied, settings.api_token):
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="unauthorized")
