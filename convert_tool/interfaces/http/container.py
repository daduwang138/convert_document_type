from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

from convert_tool.application.upload import UploadPolicy
from convert_tool.application.use_cases.cancellation import (
    CancellationProbe,
    CancelTaskUseCase,
)
from convert_tool.application.use_cases.conversion import (
    CreateConversionBatchUseCase,
    ExecuteConversionUseCase,
)
from convert_tool.application.use_cases.deletion import DeleteTasksUseCase
from convert_tool.application.use_cases.expiration import PurgeExpiredResultsUseCase
from convert_tool.application.use_cases.ocr import (
    AnalyzeDocumentUseCase,
    ListOcrStatusUseCase,
    RunOcrUseCase,
)
from convert_tool.application.use_cases.ocr_pipeline import OcrPipelineUseCase
from convert_tool.application.use_cases.operations import (
    ListOperationsUseCase,
    RunDocumentOperationUseCase,
)
from convert_tool.application.use_cases.queries import (
    BuildResultArchiveUseCase,
    ListCapabilitiesUseCase,
    LocateResultUseCase,
    QueryTasksUseCase,
)
from convert_tool.application.use_cases.recovery import RecoverInterruptedTasksUseCase
from convert_tool.application.use_cases.resume import ResumeTaskUseCase
from convert_tool.application.use_cases.transformations import ListTransformationsUseCase
from convert_tool.application.use_cases.understanding import ParseDocumentUseCase
from convert_tool.application.use_cases.understanding_export import ExportUnderstandingDocxUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import BlobRef, Document, TaskStatus
from convert_tool.infrastructure.analysis.factory import build_formula_chain
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.archiving import ZipArchiveWriter
from convert_tool.infrastructure.concurrency import SemaphoreGate, SingleInstanceGuard
from convert_tool.infrastructure.converters.engine import LocalConversionRunner
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.scanned_pdf import (
    OcrEditableDocxFallback,
    OcrEditablePptxFallback,
    OcrTextFallback,
)
from convert_tool.infrastructure.converters.scanned_table import (
    OcrTableDocxFallback,
    has_box_recognition,
)
from convert_tool.infrastructure.execution.gated_executor import GatedTaskExecutor
from convert_tool.infrastructure.external.office_com import OfficeComRunner
from convert_tool.infrastructure.external.office_host import prewarm_in_background
from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.persistence.janitor import StorageJanitor
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.infrastructure.persistence.sqlite_task_repository import (
    SqliteTaskRepository,
)
from convert_tool.infrastructure.understanding.docx_provider import (
    DocxUnderstandingProvider,
)
from convert_tool.infrastructure.understanding.heuristic import (
    HeuristicUnderstandingProvider,
)
from convert_tool.infrastructure.understanding.http_provider import (
    HttpUnderstandingProvider,
)
from convert_tool.infrastructure.validation import MagicNumberValidator

from .dependencies import ApiDependencies

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid4().hex


class Container:
    def __init__(self, settings: Settings) -> None:
        """纯装配：只构建对象图。锁、迁移、清理与后台线程等运行期副作用
        集中在 `start()`，测试可构造"空转"容器做窄验证。"""
        self.settings = settings
        self._started = False
        self._closed = False
        self._sqlite_tasks: SqliteTaskRepository | None = None
        self._instance_guard = SingleInstanceGuard(settings.storage_dir / "instance.lock")
        storage = LocalFileStorage(settings.storage_dir, validator=MagicNumberValidator())
        self._storage = storage
        tasks: JsonFileTaskRepository | SqliteTaskRepository
        if settings.task_store == "sqlite":
            tasks = SqliteTaskRepository(settings.storage_dir / "tasks.sqlite3")
            self._sqlite_tasks = tasks
        else:
            tasks = JsonFileTaskRepository(settings.storage_dir / "tasks.json")
        self._tasks = tasks
        ttl_seconds = settings.result_ttl_hours * 3600
        cleanup = PurgeExpiredResultsUseCase(
            storage,
            storage,
            tasks,
            _utc_now,
            settings.task_retention_hours * 3600,
        )
        self.cleanup = cleanup
        ocr_engine = build_runtime_ocr_engine(
            settings.ocr_language_list,
            storage,
            settings.ocr_render_zoom,
            tesseract_path=settings.tesseract_path,
            workers=settings.ocr_workers or None,
        )
        scanned_fallback = (
            # 不传 settings.ocr_render_zoom：表格页按 200 dpi 渲染，细线与 8 pt 小字才稳。
            OcrTableDocxFallback(ocr_engine)
            if has_box_recognition(ocr_engine)
            else OcrEditableDocxFallback(ocr_engine, storage)
        )
        scanned_pptx_fallback = OcrEditablePptxFallback(ocr_engine, storage)
        scanned_text_fallback = OcrTextFallback(ocr_engine, storage)
        scanned_markdown_fallback = OcrTextFallback(ocr_engine, storage, markdown=True)
        registry = build_converter_registry(
            settings.libreoffice_path,
            render_zoom=settings.render_zoom,
            max_pdf_pages=settings.max_pdf_pages,
            max_image_pages=settings.max_image_pages,
            jpeg_quality=settings.image_jpeg_quality,
            jp2_lossless=settings.image_jp2_lossless,
            pdf_html_mode=settings.pdf_html_mode,
            spreadsheet_xml_mode=settings.spreadsheet_xml_mode,
            max_pptx_pages=settings.max_pptx_pages,
            max_docx_pages=settings.max_docx_pages,
            max_scanned_docx_pages=settings.max_scanned_docx_pages,
            scanned_fallback=scanned_fallback,
            scanned_pptx_fallback=scanned_pptx_fallback,
            scanned_text_fallback=scanned_text_fallback,
            scanned_markdown_fallback=scanned_markdown_fallback,
            ocr_engine=ocr_engine,
        )
        # 本机有 WPS / Office 时后台预热一个 PowerShell 宿主，
        # 让第一次 Office→PDF 不必额外等解释器启动。
        if OfficeComRunner().available:
            prewarm_in_background()
        operations = build_operation_registry(storage)
        analyzer = PyMuPdfDocumentAnalyzer(
            storage,
            build_formula_chain(
                storage,
                settings.ocr_render_zoom,
                settings.formula_endpoint,
                settings.formula_api_key,
                settings.formula_timeout,
            ),
        )
        understanding_providers: list = [HeuristicUnderstandingProvider(analyzer)]
        if settings.understanding_endpoint:
            understanding_providers.insert(
                0,
                HttpUnderstandingProvider(
                    settings.understanding_endpoint,
                    storage,
                    settings.understanding_api_key,
                    settings.understanding_timeout,
                ),
            )
        ocr_writer = PyMuPdfSearchableWriter(storage)
        runner = LocalConversionRunner(storage, registry, CancellationProbe(tasks))
        policy = ConversionPolicy(registry)
        # __post_init__ 已保证该字段被解析为 int，Optional 仅为表达"未显式指定"。
        gate = SemaphoreGate(cast(int, settings.max_concurrent_batches))
        archive_writer = ZipArchiveWriter(storage, storage.path_of)
        self.executor = GatedTaskExecutor(gate)
        self._janitor = StorageJanitor(
            cleanup, ttl_seconds, settings.cleanup_interval_seconds, self._protected_blob_ids
        )

        # 配置级上传限额：路由层与用例落盘层共用同一个策略，
        # 避免用例里的兜底默认值（100 MB）把调大的配置又压回去。
        self.upload_policy = UploadPolicy(settings.max_upload_mb, settings.max_batch_mb)
        self.create_batch = CreateConversionBatchUseCase(
            policy=policy,
            storage=storage,
            tasks=tasks,
            clock=_utc_now,
            id_generator=_new_id,
            upload_policy=self.upload_policy,
        )
        single = ExecuteConversionUseCase(tasks=tasks, runner=runner, clock=_utc_now)
        self.run_batch = single
        self.list_capabilities = ListCapabilitiesUseCase(registry)
        self.list_operations = ListOperationsUseCase(operations)
        self.ocr_status = ListOcrStatusUseCase(ocr_engine)
        self.analyze_document = AnalyzeDocumentUseCase(
            storage, analyzer, upload_policy=self.upload_policy
        )
        self.run_ocr = RunOcrUseCase(
            storage,
            ocr_engine,
            ocr_writer,
            analyzer,
            settings.ocr_min_confidence,
            upload_policy=self.upload_policy,
        )
        self.ocr_pipeline = OcrPipelineUseCase(
            storage,
            tasks,
            analyzer,
            ocr_engine,
            ocr_writer,
            _utc_now,
            _new_id,
            settings.ocr_min_confidence,
            upload_policy=self.upload_policy,
        )
        self.parse_document = ParseDocumentUseCase(
            storage,
            [*understanding_providers, DocxUnderstandingProvider(storage)],
            upload_policy=self.upload_policy,
        )
        self.export_understanding = ExportUnderstandingDocxUseCase()
        self.list_transformations = ListTransformationsUseCase(
            self.list_capabilities,
            self.list_operations,
            self.ocr_status,
            understanding_providers,
        )
        self.run_operation = RunDocumentOperationUseCase(
            operations, operations, storage, upload_policy=self.upload_policy
        )
        self.query_tasks = QueryTasksUseCase(tasks, storage)
        self.cancel_task = CancelTaskUseCase(tasks, _utc_now)
        self.resume_task = ResumeTaskUseCase(tasks, storage, _utc_now)
        self.delete_tasks = DeleteTasksUseCase(tasks, storage)
        self.locate_result = LocateResultUseCase(tasks, storage)
        self.build_archive = BuildResultArchiveUseCase(tasks, archive_writer)
        self.api = ApiDependencies(
            upload_policy=self.upload_policy,
            executor=self.executor,
            create_batch=self.create_batch,
            run_batch=self.run_batch,
            list_capabilities=self.list_capabilities,
            list_operations=self.list_operations,
            list_transformations=self.list_transformations,
            ocr_status=self.ocr_status,
            analyze_document=self.analyze_document,
            run_ocr=self.run_ocr,
            ocr_pipeline=self.ocr_pipeline,
            run_operation=self.run_operation,
            query_tasks=self.query_tasks,
            cancel_task=self.cancel_task,
            resume_task=self.resume_task,
            delete_tasks=self.delete_tasks,
            parse_document=self.parse_document,
            export_understanding=self.export_understanding,
            locate_result=self.locate_result,
            build_archive=self.build_archive,
            path_for=self.path_for,
            path_for_document=self.path_for_document,
            release_result=self.release_result,
        )

    def start(self) -> None:
        """启动运行期副作用：实例锁、存量数据迁移、过期清理、中断恢复与后台清理线程。

        与 `__init__` 的纯装配分离；重复调用安全。启动失败时释放已持有的锁。
        """
        if self._started:
            return
        self._instance_guard.acquire()
        try:
            self._migrate_legacy_tasks()
            ttl_seconds = self.settings.result_ttl_hours * 3600
            self.cleanup.purge_stale(ttl_seconds, self._protected_blob_ids())
            RecoverInterruptedTasksUseCase(self._tasks, _utc_now).execute()
        except Exception:
            self._instance_guard.release()
            raise
        self._janitor.start()
        self._started = True

    def _migrate_legacy_tasks(self) -> None:
        if self._sqlite_tasks is None:
            return
        legacy = self.settings.storage_dir / "tasks.json"
        if legacy.is_file() and not self._sqlite_tasks.list_all():
            items = JsonFileTaskRepository(legacy).list_all()
            for item in items:
                self._sqlite_tasks.add(item)
            logger.info("已从 tasks.json 迁移 %d 个任务到 SQLite", len(items))

    def _protected_blob_ids(self) -> set[str]:
        protected: set[str] = set()
        for task in self._tasks.list_all():
            if task.status in TaskStatus.terminal():
                continue
            protected.add(task.source.file_id)
            if task.result is not None:
                protected.add(task.result.file_id)
            for artifact in task.artifacts:
                protected.add(artifact.file_id)
        return protected

    def path_for(self, ref: BlobRef) -> Path:
        return self._storage.path_of_ref(ref)

    def path_for_document(self, document: Document) -> Path:
        return self._storage.path_of(document)

    def release_result(self, ref: BlobRef) -> None:
        self._storage.release_result(ref)

    def close(self, timeout: float = 5.0) -> bool:
        if self._closed:
            return True
        self._janitor.stop()
        drained = self.executor.drain(timeout=timeout)
        if not drained and self.executor.running == 0:
            abandoned = self.executor.abandon_pending()
            logger.warning("关闭时丢弃 %d 个未启动的后台任务", abandoned)
            drained = self.executor.drain(timeout=0)
        if drained:
            if self._sqlite_tasks is not None:
                self._sqlite_tasks.close()
            self._instance_guard.release()
            self._closed = True
            return True
        logger.error(
            "仍有 %d 个后台任务运行中，保留实例锁以避免并发写入",
            self.executor.running,
        )
        return False
