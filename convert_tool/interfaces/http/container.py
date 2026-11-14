from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from convert_tool.application.use_cases.conversion import (
    CreateConversionBatchUseCase,
    ExecuteConversionUseCase,
    RunBatchUseCase,
)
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
from convert_tool.application.use_cases.transformations import ListTransformationsUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.services import ConversionPolicy
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.archiving import ZipArchiveWriter
from convert_tool.infrastructure.concurrency import SemaphoreGate, SingleInstanceGuard
from convert_tool.infrastructure.converters.engine import LocalConversionRunner
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.ocr.factory import build_ocr_engine
from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.infrastructure.validation import MagicNumberValidator


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return uuid4().hex


class Container:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._instance_guard = SingleInstanceGuard(settings.storage_dir / "instance.lock")
        self._instance_guard.acquire()
        storage = LocalFileStorage(settings.storage_dir, validator=MagicNumberValidator())
        storage.purge_stale(settings.result_ttl_hours * 3600)
        tasks = JsonFileTaskRepository(settings.storage_dir / "tasks.json")
        RecoverInterruptedTasksUseCase(tasks, _utc_now).execute()
        registry = build_converter_registry(
            settings.libreoffice_path,
            render_zoom=settings.render_zoom,
            max_pdf_pages=settings.max_pdf_pages,
        )
        operations = build_operation_registry()
        ocr_engine = build_ocr_engine(settings.ocr_language_list)
        analyzer = PyMuPdfDocumentAnalyzer()
        ocr_writer = PyMuPdfSearchableWriter()
        runner = LocalConversionRunner(storage, registry)
        policy = ConversionPolicy(registry)
        gate = SemaphoreGate(settings.max_concurrent_batches)
        archive_writer = ZipArchiveWriter(storage)

        self.create_batch = CreateConversionBatchUseCase(
            policy=policy, storage=storage, tasks=tasks, clock=_utc_now, id_generator=_new_id
        )
        single = ExecuteConversionUseCase(tasks=tasks, runner=runner, clock=_utc_now)
        self.run_batch = RunBatchUseCase(single, gate)
        self.list_capabilities = ListCapabilitiesUseCase(registry)
        self.list_operations = ListOperationsUseCase(operations)
        self.ocr_status = ListOcrStatusUseCase(ocr_engine)
        self.analyze_document = AnalyzeDocumentUseCase(storage, analyzer)
        self.run_ocr = RunOcrUseCase(storage, ocr_engine, ocr_writer)
        self.ocr_pipeline = OcrPipelineUseCase(
            storage, tasks, analyzer, ocr_engine, ocr_writer, _utc_now, _new_id,
            settings.ocr_min_confidence,
        )
        self.list_transformations = ListTransformationsUseCase(
            self.list_capabilities, self.list_operations, self.ocr_status
        )
        self.run_operation = RunDocumentOperationUseCase(operations, operations, storage)
        self.query_tasks = QueryTasksUseCase(tasks)
        self.locate_result = LocateResultUseCase(tasks, storage)
        self.build_archive = BuildResultArchiveUseCase(tasks, archive_writer)

    def close(self) -> None:
        self._instance_guard.release()
