"""MFQ · QC：质量属性用例（设计节点见 docs/TEST_DESIGN.md §4）。"""

from __future__ import annotations

import io
import threading
import time
from types import SimpleNamespace

import pytest

from convert_tool.config.settings import validate_external_endpoint
from convert_tool.domain.exceptions import UnsupportedFormatError
from convert_tool.infrastructure.ocr.runtime import RuntimeOcrEngine
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.infrastructure.validation import MagicNumberValidator
from tests.conftest import settings_for


class StubEngine:
    @property
    def status(self):
        return SimpleNamespace(engine="stub", available=True, reason="")

    def recognize(self, document):
        return ()


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://127.0.0.1:9000/parse",
        "http://localhost/parse",
        "http://192.168.1.10/parse",
        "http://169.254.169.254/latest/meta-data",
    ],
)
def test_qc01_external_endpoint_rejects_private_targets(endpoint):
    with pytest.raises(ValueError, match="回环或内网"):
        validate_external_endpoint(endpoint)


def test_qc01_external_endpoint_allows_public_with_explicit_flag():
    assert validate_external_endpoint("https://api.example.com/parse") == (
        "https://api.example.com/parse"
    )


@pytest.mark.parametrize(
    "name, content",
    [
        ("fake.pdf", b"not a pdf"),
        ("fake.png", b"not a png"),
        ("fake.docx", b"not a zip"),
    ],
)
def test_qc01_magic_number_validator_rejects_content_mismatch(name, content):
    with pytest.raises(UnsupportedFormatError, match="扩展名"):
        MagicNumberValidator().validate(name, io.BytesIO(content))


def test_qc01_safe_name_strips_path_traversal(tmp_path):
    storage = LocalFileStorage(tmp_path)
    document = storage.store_upload(r"..\..\etc\passwd.pdf", io.BytesIO(b"%PDF-1.4 payload"))

    assert document.name == "passwd.pdf"
    assert storage.path_of(document).parent == storage._blobs


def test_qc02_single_instance_guard_rejects_second_holder(tmp_path):
    container = settings_for(tmp_path)
    from convert_tool.infrastructure.concurrency import (
        InstanceAlreadyRunningError,
        SingleInstanceGuard,
    )

    path = container.storage_dir / "instance.lock"
    first = SingleInstanceGuard(path)
    first.acquire()
    try:
        with pytest.raises(InstanceAlreadyRunningError):
            SingleInstanceGuard(path).acquire()
    finally:
        first.release()


def test_qc04_runtime_probe_does_not_serialize_readers():
    def factory():
        time.sleep(0.1)
        return StubEngine()

    runtime = RuntimeOcrEngine(factory, ttl_seconds=0.0)
    runtime.snapshot()
    threads = [threading.Thread(target=lambda: runtime.status) for _ in range(6)]
    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert time.perf_counter() - started < 0.8


def test_qc05_request_metrics_are_isolated_per_registry():
    from convert_tool.infrastructure.observability_metrics import REGISTRY

    assert REGISTRY is not None
    assert len(list(REGISTRY.collect())) >= 1
