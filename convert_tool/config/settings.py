from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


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
            understanding_endpoint=os.getenv("CONVERT_UNDERSTANDING_ENDPOINT") or None,
            understanding_api_key=os.getenv("CONVERT_UNDERSTANDING_API_KEY") or None,
            understanding_timeout=float(
                os.getenv("CONVERT_UNDERSTANDING_TIMEOUT", "30")
            ),
            libreoffice_path=os.getenv("LIBREOFFICE_PATH") or None,
            open_browser=os.getenv("CONVERT_OPEN_BROWSER", "1") != "0",
        )
