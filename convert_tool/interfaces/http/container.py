from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from convert_tool.application.use_cases.conversion import (
    CreateConversionBatchUseCase,
    ExecuteConversionUseCase,
    RunBatchUseCase,
)
from convert_tool.application.use_cases.queries import (
    BuildResultArchiveUseCase,
    ListCapabilitiesUseCase,
    LocateResultUseCase,
    QueryTasksUseCase,
)
from convert_tool.config.settings import Settings
from convert_tool.domain.services import ConversionPolicy
from convert_tool.infrastructure.converters.engine import LocalConversionRunner
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.persistence.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return uuid4().hex


class Container:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        storage = LocalFileStorage(settings.storage_dir)
        storage.purge_stale(settings.result_ttl_hours * 3600)
        tasks = InMemoryTaskRepository()
        registry = build_converter_registry(settings.libreoffice_path)
        runner = LocalConversionRunner(storage, registry)
        policy = ConversionPolicy(registry)

        self.create_batch = CreateConversionBatchUseCase(
            policy=policy, storage=storage, tasks=tasks, clock=_utc_now, id_generator=_new_id
        )
        single = ExecuteConversionUseCase(tasks=tasks, runner=runner, clock=_utc_now)
        self.run_batch = RunBatchUseCase(single)
        self.list_capabilities = ListCapabilitiesUseCase(registry)
        self.query_tasks = QueryTasksUseCase(tasks)
        self.locate_result = LocateResultUseCase(tasks, storage)
        self.build_archive = BuildResultArchiveUseCase(tasks, storage)
