from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

_PROJECT_ROOT = Path(__file__).resolve().parents[2]

_PRIVATE_HOSTS = frozenset(
    {"localhost", "metadata", "metadata.google.internal", "metadata.goog"}
)


def _is_private_host(host: str) -> bool:
    normalized = host.strip().strip("[]").lower()
    if normalized in _PRIVATE_HOSTS:
        return True
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
    )


def validate_understanding_endpoint(
    value: str | None, allow_private: bool = False
) -> str | None:
    """外部解析端点是唯一会把上传文档发往外部的配置，需显式防 SSRF。

    默认拒绝回环 / 内网 / 元数据地址；连接本机 AI 服务需显式设置
    ``CONVERT_UNDERSTANDING_ALLOW_PRIVATE=1``。
    """
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError(
            "CONVERT_UNDERSTANDING_ENDPOINT 必须是带主机名的 http/https URL"
        )
    if not allow_private and _is_private_host(parsed.hostname):
        raise ValueError(
            "CONVERT_UNDERSTANDING_ENDPOINT 指向回环或内网地址；"
            "如确需连接本机 AI 服务，请设置 CONVERT_UNDERSTANDING_ALLOW_PRIVATE=1"
        )
    return value


# 外部端点统一校验：AI 解析与公式模型共用同一套 SSRF 规则。
validate_external_endpoint = validate_understanding_endpoint


@dataclass(frozen=True)
class Settings:
    storage_dir: Path
    web_dir: Path
    host: str = "127.0.0.1"
    port: int = 8000
    max_upload_mb: int = 100
    max_batch_mb: int = 500
    result_ttl_hours: float = 24.0
    task_retention_hours: float = 72.0
    max_pdf_pages: int = 200
    render_zoom: float = 1.6
    max_concurrent_batches: int = 2
    ocr_min_confidence: float = 0.6
    ocr_render_zoom: float = 2.0
    ocr_languages: str = ""
    tesseract_path: str | None = None
    understanding_endpoint: str | None = None
    understanding_api_key: str | None = None
    understanding_timeout: float = 30.0
    understanding_allow_private: bool = False
    formula_endpoint: str | None = None
    formula_api_key: str | None = None
    formula_timeout: float = 10.0
    formula_python: str | None = None
    formula_worker: Path = _PROJECT_ROOT / "tools" / "pix2tex_worker.py"
    formula_worker_timeout: float = 120.0
    libreoffice_path: str | None = None
    open_browser: bool = True

    @property
    def ocr_language_list(self) -> tuple[str, ...]:
        return tuple(
            item.strip() for item in self.ocr_languages.split(",") if item.strip()
        )

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            storage_dir=Path(os.getenv("CONVERT_STORAGE_DIR", _PROJECT_ROOT / "storage")).resolve(),
            web_dir=Path(os.getenv("CONVERT_WEB_DIR", _PROJECT_ROOT / "web")).resolve(),
            host=os.getenv("CONVERT_HOST", "127.0.0.1"),
            port=int(os.getenv("CONVERT_PORT", "8000")),
            max_upload_mb=int(os.getenv("CONVERT_MAX_UPLOAD_MB", "100")),
            max_batch_mb=int(os.getenv("CONVERT_MAX_BATCH_MB", "500")),
            result_ttl_hours=float(os.getenv("CONVERT_RESULT_TTL_HOURS", "24")),
            task_retention_hours=float(
                os.getenv("CONVERT_TASK_RETENTION_HOURS", "72")
            ),
            max_pdf_pages=int(os.getenv("CONVERT_MAX_PDF_PAGES", "200")),
            render_zoom=float(os.getenv("CONVERT_RENDER_ZOOM", "1.6")),
            max_concurrent_batches=int(os.getenv("CONVERT_MAX_CONCURRENT_BATCHES", "2")),
            ocr_min_confidence=float(os.getenv("CONVERT_OCR_MIN_CONFIDENCE", "0.6")),
            ocr_render_zoom=float(os.getenv("CONVERT_OCR_RENDER_ZOOM", "2.0")),
            ocr_languages=os.getenv("CONVERT_OCR_LANGUAGES", ""),
            tesseract_path=os.getenv("CONVERT_TESSERACT_PATH") or None,
            understanding_endpoint=validate_understanding_endpoint(
                os.getenv("CONVERT_UNDERSTANDING_ENDPOINT"),
                os.getenv("CONVERT_UNDERSTANDING_ALLOW_PRIVATE", "0") == "1",
            ),
            understanding_api_key=os.getenv("CONVERT_UNDERSTANDING_API_KEY") or None,
            understanding_timeout=float(
                os.getenv("CONVERT_UNDERSTANDING_TIMEOUT", "30")
            ),
            understanding_allow_private=(
                os.getenv("CONVERT_UNDERSTANDING_ALLOW_PRIVATE", "0") == "1"
            ),
            formula_endpoint=validate_external_endpoint(
                os.getenv("CONVERT_FORMULA_ENDPOINT"),
                os.getenv("CONVERT_FORMULA_ALLOW_PRIVATE", "0") == "1",
            ),
            formula_api_key=os.getenv("CONVERT_FORMULA_API_KEY") or None,
            formula_timeout=float(os.getenv("CONVERT_FORMULA_TIMEOUT", "10")),
            formula_python=os.getenv("CONVERT_FORMULA_PYTHON") or None,
            formula_worker=Path(
                os.getenv(
                    "CONVERT_FORMULA_WORKER",
                    str(_PROJECT_ROOT / "tools" / "pix2tex_worker.py"),
                )
            ),
            formula_worker_timeout=float(
                os.getenv("CONVERT_FORMULA_WORKER_TIMEOUT", "120")
            ),
            libreoffice_path=os.getenv("LIBREOFFICE_PATH") or None,
            open_browser=os.getenv("CONVERT_OPEN_BROWSER", "1") != "0",
        )
