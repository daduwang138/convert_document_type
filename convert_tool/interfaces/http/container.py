from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from convert_tool.application.upload import UploadPolicy
from convert_tool.application.use_cases.cancellation import (
    CancellationProbe,
    CancelTaskUseCase,
)
from convert_tool.application.use_cases.conversion import (
    CreateConversionBatchUseCase,
    ExecuteConversionUseCase,
    RunBatchUseCase,
)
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
from convert_tool.application.use_cases.transformation_sources import (
    ConversionTransformationSource,
    OperationTransformationSource,
    StaticTransformationDescriptor,
    StatusBackedTransformationSource,
    UnderstandingTransformationSource,
)
from convert_tool.application.use_cases.transformations import ListTransformationsUseCase
from convert_tool.application.use_cases.understanding import ParseDocumentUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import BlobRef, Document, TaskStatus
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.analysis.recognizers import (
    FormulaRecognitionChain,
    HeuristicFormulaRecognizer,
    HttpFormulaRecognizer,
    InProcessPix2TexRecognizer,
    WindowsOcrFormulaRecognizer,
)
from convert_tool.infrastructure.archiving import ZipArchiveWriter
from convert_tool.infrastructure.concurrency import SemaphoreGate, SingleInstanceGuard
from convert_tool.infrastructure.converters.engine import LocalConversionRunner
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.execution.gated_executor import GatedTaskExecutor
from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
from convert_tool.infrastructure.ocr.windows_engine import WindowsMediaOcrEngine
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
from convert_tool.infrastructure.understanding.heuristic import (
    HeuristicUnderstandingProvider,
)
from convert_tool.infrastructure.understanding.http_provider import (
    HttpUnderstandingProvider,
)
from convert_tool.infrastructure.validation import MagicNumberValidator

from .dependencies import ApiDependencies

logger = logging.getLogger(__name__)

CLEANUP_INTERVAL_SECONDS = 3600.0

OCR_TRANSFORMATION = StaticTransformationDescriptor(
    kind="ocr",
    source="pdf",
    target="pdf/txt",
    identifier="ocr",
    label="扫描件 OCR → 可搜索 PDF / TXT",
    quality="best_effort",
    min_files=1,
    max_files=1,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid4().hex


class Container:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._sqlite_tasks: SqliteTaskRepository | None = None
        self._instance_guard = SingleInstanceGuard(settings.storage_dir / "instance.lock")
        self._instance_guard.acquire()
        storage = LocalFileStorage(settings.storage_dir, validator=MagicNumberValidator())
        self._storage = storage
        tasks: JsonFileTaskRepository | SqliteTaskRepository
        if settings.task_store == "sqlite":
            tasks = SqliteTaskRepository(settings.storage_dir / "tasks.sqlite3")
            self._sqlite_tasks = tasks
            legacy = settings.storage_dir / "tasks.json"
            if legacy.is_file() and not tasks.list_all():
                for item in JsonFileTaskRepository(legacy).list_all():
                    tasks.add(item)
                logger.info("已从 tasks.json 迁移 %d 个任务到 SQLite", len(tasks.list_all()))
        else:
            tasks = JsonFileTaskRepository(settings.storage_dir / "tasks.json")
            self._sqlite_tasks = None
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
        cleanup.purge_stale(ttl_seconds, self._protected_blob_ids())
        RecoverInterruptedTasksUseCase(tasks, _utc_now).execute()
        registry = build_converter_registry(
            settings.libreoffice_path,
            render_zoom=settings.render_zoom,
            max_pdf_pages=settings.max_pdf_pages,
        )
        operations = build_operation_registry(storage)
        ocr_engine = build_runtime_ocr_engine(
            settings.ocr_language_list,
            storage,
            settings.ocr_render_zoom,
            tesseract_path=settings.tesseract_path,
        )
        formula_backends: list = [HeuristicFormulaRecognizer()]
        formula_backends.append(
            WindowsOcrFormulaRecognizer(WindowsMediaOcrEngine(storage, settings.ocr_render_zoom))
        )
        if settings.formula_endpoint:
            formula_backends.append(
                HttpFormulaRecognizer(
                    settings.formula_endpoint,
                    settings.formula_api_key,
                    settings.formula_timeout,
                )
            )
        formula_backends.append(InProcessPix2TexRecognizer())
        analyzer = PyMuPdfDocumentAnalyzer(storage, FormulaRecognitionChain(formula_backends))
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
        gate = SemaphoreGate(settings.max_concurrent_batches)
        archive_writer = ZipArchiveWriter(storage)
        self.executor = GatedTaskExecutor(gate)
        self._janitor = StorageJanitor(
            cleanup, ttl_seconds, CLEANUP_INTERVAL_SECONDS, self._protected_blob_ids
        )
        self._janitor.start()

        self.create_batch = CreateConversionBatchUseCase(
            policy=policy, storage=storage, tasks=tasks, clock=_utc_now, id_generator=_new_id
        )
        single = ExecuteConversionUseCase(tasks=tasks, runner=runner, clock=_utc_now)
        self.run_batch = RunBatchUseCase(single)
        self.list_capabilities = ListCapabilitiesUseCase(registry)
        self.list_operations = ListOperationsUseCase(operations)
        self.ocr_status = ListOcrStatusUseCase(ocr_engine)
        self.analyze_document = AnalyzeDocumentUseCase(storage, analyzer)
        self.run_ocr = RunOcrUseCase(
            storage, ocr_engine, ocr_writer, analyzer, settings.ocr_min_confidence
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
        )
        self.parse_document = ParseDocumentUseCase(storage, understanding_providers)
        self.list_transformations = ListTransformationsUseCase(
            [
                ConversionTransformationSource(self.list_capabilities),
                OperationTransformationSource(self.list_operations),
                StatusBackedTransformationSource(OCR_TRANSFORMATION, self.ocr_status),
                UnderstandingTransformationSource(understanding_providers),
            ]
        )
        self.run_operation = RunDocumentOperationUseCase(operations, operations, storage)
        self.query_tasks = QueryTasksUseCase(tasks, storage)
        self.cancel_task = CancelTaskUseCase(tasks, _utc_now)
        self.resume_task = ResumeTaskUseCase(tasks, storage, _utc_now)
        self.locate_result = LocateResultUseCase(tasks, storage)
        self.build_archive = BuildResultArchiveUseCase(tasks, archive_writer)
        self.upload_policy = UploadPolicy(settings.max_upload_mb, settings.max_batch_mb)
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
            parse_document=self.parse_document,
            locate_result=self.locate_result,
            build_archive=self.build_archive,
            path_for=self.path_for,
            path_for_document=self.path_for_document,
            release_result=self.release_result,
        )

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
            return True
        logger.error(
            "仍有 %d 个后台任务运行中，保留实例锁以避免并发写入",
            self.executor.running,
        )
        return False
