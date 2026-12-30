from __future__ import annotations

import logging
from dataclasses import dataclass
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
    OperationTaskUseCase,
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
from convert_tool.config.settings import Settings
from convert_tool.domain.ports import OcrEngine
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import BlobRef, Document
from convert_tool.infrastructure.analysis.factory import build_formula_chain
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.archiving import ZipArchiveWriter
from convert_tool.infrastructure.concurrency import SemaphoreGate, SingleInstanceGuard
from convert_tool.infrastructure.converters.engine import LocalConversionRunner
from convert_tool.infrastructure.converters.factory import (
    ConverterOptions,
    build_converter_registry,
)
from convert_tool.infrastructure.converters.registry import ConverterRegistry
from convert_tool.infrastructure.converters.scanned_pdf import (
    OcrEditableDocxFallback,
    OcrEditablePptxFallback,
    OcrHtmlFallback,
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
from convert_tool.infrastructure.operations.params import validate_operation_params
from convert_tool.infrastructure.operations.registry import OperationRegistry
from convert_tool.infrastructure.persistence.janitor import StorageJanitor
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.infrastructure.persistence.sqlite_task_repository import (
    SqliteTaskRepository,
)
from convert_tool.infrastructure.validation import MagicNumberValidator

from .dependencies import ApiDependencies

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid4().hex


@dataclass(frozen=True)
class _EngineGraph:
    """运行期引擎图：转换/操作注册表、OCR、分析器与写出器。"""

    ocr_engine: OcrEngine
    registry: ConverterRegistry
    operations: OperationRegistry
    analyzer: PyMuPdfDocumentAnalyzer
    ocr_writer: PyMuPdfSearchableWriter
    runner: LocalConversionRunner
    policy: ConversionPolicy
    archive_writer: ZipArchiveWriter


class Container:
    _storage: LocalFileStorage
    _tasks: JsonFileTaskRepository | SqliteTaskRepository
    _sqlite_tasks: SqliteTaskRepository | None
    cleanup: PurgeExpiredResultsUseCase
    executor: GatedTaskExecutor
    upload_policy: UploadPolicy

    def __init__(self, settings: Settings) -> None:
        """构建对象图，不做任何改变任务状态的操作。

        实例锁、存量迁移、过期清理、中断恢复、janitor 线程与 Office 预热都在 `start()`，
        测试可构造"空转"容器做窄验证。注意存储与仓储的构造函数本身会建目录、打开
        SQLite 并建表，因此 `__init__` 并非零 IO，只是不触碰任务状态。
        """
        self.settings = settings
        self._started = False
        self._closed = False
        self._instance_guard = SingleInstanceGuard(settings.storage_dir / "instance.lock")
        self._init_persistence(settings)
        engines = self._build_engines(settings)
        self._init_use_cases(settings, engines)

    def _init_persistence(self, settings: Settings) -> None:
        storage = LocalFileStorage(settings.storage_dir, validator=MagicNumberValidator())
        self._storage = storage
        self._sqlite_tasks = None
        if settings.task_store == "sqlite":
            sqlite_tasks = SqliteTaskRepository(settings.storage_dir / "tasks.sqlite3")
            self._sqlite_tasks = sqlite_tasks
            self._tasks = sqlite_tasks
        else:
            logger.warning(
                "任务存储 json 模式已弃用（CONVERT_TASK_STORE=json），仅为兼容旧配置保留，"
                "后续版本将移除；请切回默认 sqlite，启动时会自动迁移 tasks.json 到 SQLite"
            )
            self._tasks = JsonFileTaskRepository(settings.storage_dir / "tasks.json")
        cleanup = PurgeExpiredResultsUseCase(
            storage,
            storage,
            self._tasks,
            _utc_now,
            settings.task_retention_hours * 3600,
        )
        self.cleanup = cleanup
        # __post_init__ 已保证该字段被解析为 int，Optional 仅为表达"未显式指定"。
        self.executor = GatedTaskExecutor(SemaphoreGate(cast(int, settings.max_concurrent_batches)))
        self._janitor = StorageJanitor(
            cleanup,
            settings.result_ttl_hours * 3600,
            settings.cleanup_interval_seconds,
            self._protected_blob_ids,
        )
        # 配置级上传限额：路由层与用例落盘层共用同一个策略，
        # 避免用例里的兜底默认值（200 MB）把调大的配置又压回去。
        self.upload_policy = UploadPolicy(settings.max_upload_mb, settings.max_batch_mb)

    def _build_engines(self, settings: Settings) -> _EngineGraph:
        storage, tasks = self._storage, self._tasks
        ocr_engine = build_runtime_ocr_engine(
            settings.ocr_language_list,
            storage,
            settings.ocr_render_zoom,
            tesseract_path=settings.tesseract_path,
            workers=settings.ocr_workers or None,
            backend=settings.ocr_backend,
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
        scanned_html_fallback = OcrHtmlFallback(ocr_engine, storage)
        registry = build_converter_registry(
            settings.libreoffice_path,
            options=ConverterOptions(
                render_zoom=settings.render_zoom,
                max_image_pages=settings.max_image_pages,
                jpeg_quality=settings.image_jpeg_quality,
                jp2_lossless=settings.image_jp2_lossless,
                pdf_html_mode=settings.pdf_html_mode,
                pdf_markup_engine=settings.pdf_markup_engine,
                spreadsheet_xml_mode=settings.spreadsheet_xml_mode,
                max_pptx_pages=settings.max_pptx_pages,
                max_docx_pages=settings.max_docx_pages,
                max_scanned_docx_pages=settings.max_scanned_docx_pages,
            ),
            scanned_fallback=scanned_fallback,
            scanned_pptx_fallback=scanned_pptx_fallback,
            scanned_text_fallback=scanned_text_fallback,
            scanned_markdown_fallback=scanned_markdown_fallback,
            scanned_html_fallback=scanned_html_fallback,
            ocr_engine=ocr_engine,
        )
        # Office 预热会拉起子进程，属于运行期副作用，统一放在 start()。
        operations = build_operation_registry(storage)
        analyzer = PyMuPdfDocumentAnalyzer(
            storage,
            build_formula_chain(
                storage,
                settings.ocr_render_zoom,
                settings.formula_endpoint,
                settings.formula_api_key,
                settings.formula_timeout,
                settings.formula_allow_private,
            ),
        )
        return _EngineGraph(
            ocr_engine=ocr_engine,
            registry=registry,
            operations=operations,
            analyzer=analyzer,
            ocr_writer=PyMuPdfSearchableWriter(storage),
            runner=LocalConversionRunner(storage, registry, CancellationProbe(tasks)),
            policy=ConversionPolicy(registry),
            archive_writer=ZipArchiveWriter(storage, storage.path_of),
        )

    def _init_use_cases(self, settings: Settings, engines: _EngineGraph) -> None:
        storage, tasks = self._storage, self._tasks
        self.create_batch = CreateConversionBatchUseCase(
            policy=engines.policy,
            storage=storage,
            tasks=tasks,
            clock=_utc_now,
            id_generator=_new_id,
            upload_policy=self.upload_policy,
        )
        self.run_batch = ExecuteConversionUseCase(
            tasks=tasks,
            runner=engines.runner,
            clock=_utc_now,
            run_task=self.executor.run,
            batch_workers=cast(int, settings.batch_task_workers),
        )
        self.list_capabilities = ListCapabilitiesUseCase(engines.registry)
        self.list_operations = ListOperationsUseCase(engines.operations)
        self.ocr_status = ListOcrStatusUseCase(engines.ocr_engine)
        self.analyze_document = AnalyzeDocumentUseCase(
            storage, engines.analyzer, upload_policy=self.upload_policy
        )
        self.run_ocr = RunOcrUseCase(
            storage,
            engines.ocr_engine,
            engines.ocr_writer,
            engines.analyzer,
            settings.ocr_min_confidence,
            upload_policy=self.upload_policy,
        )
        self.ocr_pipeline = OcrPipelineUseCase(
            storage,
            tasks,
            engines.analyzer,
            engines.ocr_engine,
            engines.ocr_writer,
            _utc_now,
            _new_id,
            settings.ocr_min_confidence,
            upload_policy=self.upload_policy,
        )
        self.list_transformations = ListTransformationsUseCase(
            self.list_capabilities,
            self.list_operations,
            self.ocr_status,
        )
        self.run_operation_task = OperationTaskUseCase(
            engines.operations,
            engines.operations,
            storage,
            tasks,
            _utc_now,
            _new_id,
            upload_policy=self.upload_policy,
            param_validator=validate_operation_params,
        )
        self.query_tasks = QueryTasksUseCase(tasks, storage)
        self.cancel_task = CancelTaskUseCase(tasks, _utc_now)
        self.resume_task = ResumeTaskUseCase(tasks, storage, _utc_now)
        self.delete_tasks = DeleteTasksUseCase(tasks, storage)
        self.locate_result = LocateResultUseCase(tasks, storage)
        self.build_archive = BuildResultArchiveUseCase(tasks, engines.archive_writer)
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
            run_operation_task=self.run_operation_task,
            query_tasks=self.query_tasks,
            cancel_task=self.cancel_task,
            resume_task=self.resume_task,
            delete_tasks=self.delete_tasks,
            locate_result=self.locate_result,
            build_archive=self.build_archive,
            path_for=self.path_for,
            path_for_document=self.path_for_document,
            release_result=self.release_result,
        )

    def start(self) -> None:
        """启动运行期副作用：实例锁、存量数据迁移、过期清理、中断恢复与后台清理线程。

        与 `__init__` 的对象装配分离；重复调用安全。启动失败时释放已持有的锁。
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
        # 本机有 WPS / Office 时后台预热一个 PowerShell 宿主，
        # 让第一次 Office→PDF 不必额外等解释器启动。
        if OfficeComRunner().available:
            prewarm_in_background()
        self._started = True

    def _migrate_legacy_tasks(self) -> None:
        if self._sqlite_tasks is None:
            return
        legacy = self.settings.storage_dir / "tasks.json"
        if not legacy.is_file():
            return
        migrated = 0
        for item in JsonFileTaskRepository(legacy).list_all():
            # 逐条判重：迁移中断后重启能续迁剩余任务，已存在的任务不触发重复写入错误。
            if self._sqlite_tasks.get(item.id) is not None:
                continue
            self._sqlite_tasks.add(item)
            migrated += 1
        if migrated:
            logger.info("已从 tasks.json 迁移 %d 个任务到 SQLite", migrated)

    def _protected_blob_ids(self) -> set[str]:
        protected: set[str] = set()
        for task in self._tasks.list_active():
            protected.add(task.source.file_id)
            if task.result is not None:
                protected.add(task.result.file_id)
            for document in task.inputs:
                protected.add(document.file_id)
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
