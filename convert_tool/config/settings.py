from __future__ import annotations

import ipaddress
import os
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

_PROJECT_ROOT = Path(__file__).resolve().parents[2]

_PRIVATE_HOSTS = frozenset({"localhost", "metadata", "metadata.google.internal", "metadata.goog"})

MAX_CONCURRENT_BATCHES_CAP = 5
TASK_STORES = ("sqlite", "json")
PDF_HTML_MODES = ("semantic", "fixed")
# PDF → Markdown / 语义 HTML 的结构引擎：classic（默认，旧规则）/ model（语义文档模型渲染，可选）
PDF_MARKUP_ENGINES = ("classic", "model")
SPREADSHEET_XML_MODES = ("spreadsheetml", "structure")
OCR_BACKENDS = ("auto", "rapid", "tesseract", "windows")


def _env_int(name: str, default: str) -> int:
    raw = os.getenv(name, default)
    try:
        return int(raw)
    except ValueError as error:
        raise ValueError(f"{name} 必须是整数，收到 {raw!r}") from error


def _env_float(name: str, default: str) -> float:
    raw = os.getenv(name, default)
    try:
        return float(raw)
    except ValueError as error:
        raise ValueError(f"{name} 必须是数字，收到 {raw!r}") from error


def auto_concurrency(cap: int = MAX_CONCURRENT_BATCHES_CAP) -> int:
    """按 CPU 逻辑核数推导并发批次上限，硬上限 5，最低 1。

    公式为 ``min(cap, max(1, cpu_count // 2))``：转换、OCR、公式推理都是
    CPU 密集，留一半核给系统与前端响应。可用环境变量覆盖。
    """
    cpu = os.cpu_count() or 2
    return max(1, min(max(1, cap), cpu // 2))


def _is_private_host(host: str) -> bool:
    normalized = host.strip().strip("[]").lower()
    if normalized in _PRIVATE_HOSTS:
        return True
    try:
        # 去掉 IPv6 作用域后缀（fe80::1%eth0），否则 ip_address 解析失败。
        address = ipaddress.ip_address(normalized.split("%", 1)[0])
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local or address.is_reserved


def resolves_to_private_address(url: str, *, unresolvable_as_private: bool = False) -> bool:
    """域名形式的外部端点在请求前解析复核。

    启动时的 `validate_external_endpoint` 只看字面量；域名可以解析到内网，或在中途
    改变解析结果（DNS 重绑定）。任一解析记录落在私有网段即视为不可用。
    `unresolvable_as_private=True` 时解析失败也按不可用处理（fail-closed）。
    """
    host = urlparse(url).hostname or ""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        # 默认放过：解析失败通常意味着请求本身也会失败，交给调用方的熔断处理。
        return unresolvable_as_private
    return any(_is_private_host(str(info[4][0])) for info in infos)


def validate_external_endpoint(
    value: str | None,
    allow_private: bool = False,
    *,
    name: str = "CONVERT_EXTERNAL_ENDPOINT",
    private_flag: str = "CONVERT_EXTERNAL_ALLOW_PRIVATE",
) -> str | None:
    """外部端点是唯一会把上传文档发往外部的配置，需显式防 SSRF。

    默认拒绝回环 / 内网 / 元数据地址；连接本机服务需显式设置对应的
    ``*_ALLOW_PRIVATE=1``。错误信息按调用方变量名生成，避免误导排障。
    """
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"{name} 必须是带主机名的 http/https URL")
    if not allow_private and _is_private_host(parsed.hostname):
        raise ValueError(f"{name} 指向回环或内网地址；如确需连接本机服务，请设置 {private_flag}=1")
    return value


def _external_endpoint_fields(prefix: str, field: str, default_timeout: str) -> dict[str, Any]:
    """读取一组对称的外部端点配置：``<PREFIX>_ENDPOINT`` / ``_API_KEY`` / ``_TIMEOUT`` / ``_ALLOW_PRIVATE``。

    返回以 ``<field>_`` 开头的 Settings 字段字典；解析与 SSRF 校验只有这一处实现，
    新增同类端点时复用，不再各写一遍。
    """
    allow_private = os.getenv(f"{prefix}_ALLOW_PRIVATE", "0") == "1"
    return {
        f"{field}_endpoint": validate_external_endpoint(
            os.getenv(f"{prefix}_ENDPOINT"),
            allow_private,
            name=f"{prefix}_ENDPOINT",
            private_flag=f"{prefix}_ALLOW_PRIVATE",
        ),
        f"{field}_api_key": os.getenv(f"{prefix}_API_KEY") or None,
        f"{field}_timeout": _env_float(f"{prefix}_TIMEOUT", default_timeout),
        f"{field}_allow_private": allow_private,
    }


@dataclass(frozen=True)
class Settings:
    storage_dir: Path
    web_dir: Path
    host: str = "127.0.0.1"
    port: int = 8000
    max_upload_mb: int = 200
    max_batch_mb: int = 500
    result_ttl_hours: float = 24.0
    task_retention_hours: float = 72.0
    max_pdf_pages: int = 200
    # PDF → PNG/TIFF：逐页渲染直接写进 ZIP/多页 TIFF，内存只占一页，
    # 页数上限可以放宽得多（911 页实测可正常导出）。
    max_image_pages: int = 2000
    # PDF → PPT：每页只是文本框重建，911 页实测 7.7 秒，上限同样放宽。
    max_pptx_pages: int = 2000
    # 转 Word 的页数上限：pdf2docx 逐页还原约 0.9 秒/页，超大文件耗时很长。
    max_docx_pages: int = 1500
    # 扫描件转 Word 需逐页 OCR（约 4.1 秒/页），上限更严。
    max_scanned_docx_pages: int = 500
    render_zoom: float = 1.6
    # PDF → JPEG 编码质量（1–95）；JPEG 2000 默认无损（档案用途），可切有损换体积。
    image_jpeg_quality: int = 90
    image_jp2_lossless: bool = True
    # PDF → HTML 的落版方式：semantic（语义化，可编辑可检索）/ fixed（绝对定位，接近原版式）
    pdf_html_mode: str = "semantic"
    # PDF → Markdown / 语义 HTML 的结构引擎：classic / model（见 P1-08 对比报告）
    pdf_markup_engine: str = "classic"
    # Excel → XML 的形态：spreadsheetml（Excel 2003 XML，双击可开）/ structure（结构化树）
    spreadsheet_xml_mode: str = "spreadsheetml"
    # None 表示未显式指定，由 __post_init__ 按 CPU 核数推导；避免默认值在
    # 模块导入时被固化（直接实例化与 from_env 走同一条解析路径）。
    max_concurrent_batches: int | None = None
    # 单个批次内的任务并行度；None 表示默认 2。闸门按任务计数，批内并发与其它批次
    # 共用 max_concurrent_batches 个槽位，因此实际并行度不会超过闸门上限。
    batch_task_workers: int | None = None
    cleanup_interval_seconds: float = 3600.0
    ocr_min_confidence: float = 0.6
    ocr_render_zoom: float = 2.0
    ocr_languages: str = ""
    # OCR 引擎选择：auto（默认 RapidOCR → Tesseract → Windows）/ rapid / tesseract / windows。
    ocr_backend: str = "auto"
    # OCR 逐页并行度：0 表示未显式指定，由引擎按核数推导（默认 4，上限 8）。
    ocr_workers: int = 0
    tesseract_path: str | None = None
    formula_endpoint: str | None = None
    formula_api_key: str | None = None
    formula_timeout: float = 10.0
    formula_allow_private: bool = False
    libreoffice_path: str | None = None
    # 默认 sqlite；json 已弃用，仅为兼容旧配置保留。
    task_store: str = "sqlite"
    api_token: str | None = None
    open_browser: bool = True

    def __post_init__(self) -> None:
        requested = self.max_concurrent_batches
        resolved = auto_concurrency() if requested is None else requested
        batches = max(1, min(MAX_CONCURRENT_BATCHES_CAP, resolved))
        object.__setattr__(self, "max_concurrent_batches", batches)
        requested_workers = self.batch_task_workers
        object.__setattr__(
            self,
            "batch_task_workers",
            max(1, min(batches, 2 if requested_workers is None else requested_workers)),
        )
        for name in ("render_zoom", "ocr_render_zoom"):
            value = getattr(self, name)
            if value <= 0:
                raise ValueError(f"{name} 必须大于 0，当前为 {value}")
        # 存储后端拼错时不能静默回退：两种后端的写入特性不同，必须显式二选一。
        object.__setattr__(self, "task_store", self.task_store.strip().lower())
        if self.task_store not in TASK_STORES:
            raise ValueError(
                f"CONVERT_TASK_STORE 只能是 {' / '.join(TASK_STORES)}，收到 {self.task_store!r}"
            )
        # 落版模式拼错时不能静默按默认分支执行：用户以为切了模式，实际产物没变。
        for name, allowed in (
            ("pdf_html_mode", PDF_HTML_MODES),
            ("pdf_markup_engine", PDF_MARKUP_ENGINES),
            ("spreadsheet_xml_mode", SPREADSHEET_XML_MODES),
            ("ocr_backend", OCR_BACKENDS),
        ):
            value = getattr(self, name).strip().lower()
            if value not in allowed:
                raise ValueError(f"{name} 只能是 {' / '.join(allowed)}，收到 {value!r}")
            object.__setattr__(self, name, value)
        for name in ("max_upload_mb", "max_batch_mb"):
            # 0 表示拒绝任何上传（极严格但语义明确），负数没有意义。
            if getattr(self, name) < 0:
                raise ValueError(f"{name} 不能为负数，当前为 {getattr(self, name)}")
        for name in ("result_ttl_hours", "task_retention_hours", "cleanup_interval_seconds"):
            value = getattr(self, name)
            # 保留期或清理间隔为 0 / 负数会让清理立刻清空全部数据。
            if value <= 0:
                raise ValueError(f"{name} 必须大于 0，当前为 {value}")

    @property
    def ocr_language_list(self) -> tuple[str, ...]:
        return tuple(item.strip() for item in self.ocr_languages.split(",") if item.strip())

    @classmethod
    def from_env(cls) -> Settings:
        concurrency_raw = os.getenv("CONVERT_MAX_CONCURRENT_BATCHES")
        workers_raw = os.getenv("CONVERT_BATCH_TASK_WORKERS")
        return cls(
            storage_dir=Path(os.getenv("CONVERT_STORAGE_DIR", _PROJECT_ROOT / "storage")).resolve(),
            web_dir=Path(os.getenv("CONVERT_WEB_DIR", _PROJECT_ROOT / "web")).resolve(),
            host=os.getenv("CONVERT_HOST", "127.0.0.1"),
            port=_env_int("CONVERT_PORT", "8000"),
            max_upload_mb=_env_int("CONVERT_MAX_UPLOAD_MB", "200"),
            max_batch_mb=_env_int("CONVERT_MAX_BATCH_MB", "500"),
            result_ttl_hours=_env_float("CONVERT_RESULT_TTL_HOURS", "24"),
            task_retention_hours=_env_float("CONVERT_TASK_RETENTION_HOURS", "72"),
            max_pdf_pages=_env_int("CONVERT_MAX_PDF_PAGES", "200"),
            max_image_pages=_env_int("CONVERT_MAX_IMAGE_PAGES", "2000"),
            max_pptx_pages=_env_int("CONVERT_MAX_PPTX_PAGES", "2000"),
            max_docx_pages=_env_int("CONVERT_MAX_DOCX_PAGES", "1500"),
            max_scanned_docx_pages=_env_int("CONVERT_MAX_SCANNED_DOCX_PAGES", "500"),
            render_zoom=_env_float("CONVERT_RENDER_ZOOM", "1.6"),
            image_jpeg_quality=_env_int("CONVERT_IMAGE_JPEG_QUALITY", "90"),
            image_jp2_lossless=os.getenv("CONVERT_IMAGE_JP2_LOSSLESS", "1").strip().lower()
            not in ("0", "false", "no", "off"),
            pdf_html_mode=os.getenv("CONVERT_PDF_HTML_MODE", "semantic").strip().lower(),
            pdf_markup_engine=os.getenv("CONVERT_PDF_MARKUP_ENGINE", "classic").strip().lower(),
            spreadsheet_xml_mode=os.getenv("CONVERT_SPREADSHEET_XML_MODE", "spreadsheetml")
            .strip()
            .lower(),
            max_concurrent_batches=(
                _env_int("CONVERT_MAX_CONCURRENT_BATCHES", concurrency_raw)
                if concurrency_raw
                else None
            ),
            cleanup_interval_seconds=_env_float("CONVERT_CLEANUP_INTERVAL_SECONDS", "3600"),
            batch_task_workers=(
                _env_int("CONVERT_BATCH_TASK_WORKERS", workers_raw) if workers_raw else None
            ),
            ocr_min_confidence=_env_float("CONVERT_OCR_MIN_CONFIDENCE", "0.6"),
            ocr_render_zoom=_env_float("CONVERT_OCR_RENDER_ZOOM", "2.0"),
            ocr_languages=os.getenv("CONVERT_OCR_LANGUAGES", ""),
            ocr_backend=os.getenv("CONVERT_OCR_BACKEND", "auto").strip().lower(),
            ocr_workers=_env_int("CONVERT_OCR_WORKERS", "0"),
            tesseract_path=os.getenv("CONVERT_TESSERACT_PATH") or None,
            **_external_endpoint_fields("CONVERT_FORMULA", "formula", "10"),
            libreoffice_path=os.getenv("LIBREOFFICE_PATH") or None,
            task_store=os.getenv("CONVERT_TASK_STORE", "sqlite").lower(),
            api_token=os.getenv("CONVERT_API_TOKEN") or None,
            open_browser=os.getenv("CONVERT_OPEN_BROWSER", "1") != "0",
        )
