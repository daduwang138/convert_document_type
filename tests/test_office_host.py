from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from convert_tool.infrastructure.external import office_host
from convert_tool.infrastructure.external.office_com import OfficeComRunner
from convert_tool.infrastructure.external.office_host import (
    HostPool,
    HostUnavailable,
    decode_page_count_response,
    decode_response,
    encode_request,
    host_limit,
)


class FakeHost:
    """按脚本回话的假宿主进程。"""

    def __init__(self, replies: list[str | None], alive: bool = True) -> None:
        self.replies = list(replies)
        self.alive = alive
        self.killed = False
        self.requests: list[str] = []

    def request(self, payload: str, timeout: float) -> str:
        self.requests.append(payload)
        reply = self.replies.pop(0) if self.replies else None
        if reply is None:
            raise HostUnavailable("宿主输出流已关闭")
        return reply

    def kill(self) -> None:
        self.killed = True
        self.alive = False


def test_request_is_single_line_json():
    payload = encode_request(
        Path(r"D:\文档\a b'c.docx"), Path(r"D:\输出\x.pdf"), "Word.Application", "word"
    )

    assert "\n" not in payload
    data = json.loads(payload)
    assert data["family"] == "word"
    assert data["progid"] == "Word.Application"
    assert data["source"].endswith("a b'c.docx")


def test_decode_response_reads_ok_and_error():
    assert decode_response('{"ok":true,"error":""}') == (True, "")
    assert decode_response('{"ok":false,"error":"文件已加密"}') == (False, "文件已加密")


def test_count_pages_request_and_response():
    payload = encode_request(
        Path(r"D:\文档\a.docx"), Path(r"D:\x.pdf"), "Word.Application", "word", action="count_pages"
    )
    data = json.loads(payload)
    assert data["action"] == "count_pages"
    assert decode_page_count_response('{"ok":true,"error":"","pages":23}') == 23
    assert decode_page_count_response('{"ok":true,"error":""}') is None
    assert decode_page_count_response('{"ok":false,"error":"x"}') is None


@pytest.mark.parametrize("line", ["", "   ", "not-json", '{"error":"缺 ok"}'])
def test_decode_response_rejects_garbage(line):
    with pytest.raises(ValueError):
        decode_response(line)


def test_pool_reuses_the_same_process():
    host = FakeHost(['{"ok":true,"error":""}'] * 3)
    spawn_calls: list[int] = []
    pool = HostPool(limit=2, spawn=lambda: (spawn_calls.append(1), host)[1])

    for _ in range(3):
        pool.execute('{"source":"a"}', timeout=1)

    assert len(spawn_calls) == 1  # 只起了一个进程，其余复用
    assert len(host.requests) == 3
    assert host.killed is False
    pool.close()
    assert host.killed is True


def test_pool_does_not_reuse_a_host_that_failed():
    broken = FakeHost(['{"ok":true,"error":""}', None])
    healthy = FakeHost(['{"ok":true,"error":""}'])
    hosts = [broken, healthy]
    pool = HostPool(limit=2, spawn=lambda: hosts.pop(0))

    assert pool.execute("{}", timeout=1) == '{"ok":true,"error":""}'
    with pytest.raises(HostUnavailable):
        pool.execute("{}", timeout=1)
    assert broken.killed is True
    assert pool.execute("{}", timeout=1) == '{"ok":true,"error":""}'


def test_pool_limits_active_hosts_and_reuses_released_host():
    entered = threading.Event()
    release = threading.Event()

    class BlockingHost(FakeHost):
        def request(self, payload: str, timeout: float) -> str:
            self.requests.append(payload)
            entered.set()
            assert release.wait(timeout=2)
            return '{"ok":true,"error":""}'

    host = BlockingHost(['{"ok":true,"error":""}'] * 2)
    spawn_calls: list[int] = []

    def spawn() -> FakeHost:
        spawn_calls.append(1)
        return host

    pool = HostPool(limit=1, spawn=spawn)
    first = threading.Thread(target=pool.execute, args=("{}", 1))
    first.start()
    assert entered.wait(timeout=2)

    second_done = threading.Event()

    def run_second() -> None:
        pool.execute("{}", 1)
        second_done.set()

    second = threading.Thread(target=run_second)
    second.start()
    time.sleep(0.05)
    # 达到上限：不额外拉起宿主，第二个请求在等待归还
    assert len(spawn_calls) == 1
    assert not second_done.is_set()

    release.set()
    first.join(timeout=2)
    second.join(timeout=2)
    assert second_done.is_set()
    assert len(spawn_calls) == 1  # 复用归还的宿主
    assert len(host.requests) == 2
    pool.close()


def test_pool_close_wakes_waiting_requests():
    entered = threading.Event()
    release = threading.Event()

    class BlockingHost(FakeHost):
        def request(self, payload: str, timeout: float) -> str:
            entered.set()
            assert release.wait(timeout=2)
            return '{"ok":true,"error":""}'

    pool = HostPool(limit=1, spawn=lambda: BlockingHost(['{"ok":true,"error":""}']))
    first = threading.Thread(target=pool.execute, args=("{}", 1))
    first.start()
    assert entered.wait(timeout=2)
    failures: list[BaseException] = []

    def run_second() -> None:
        try:
            pool.execute("{}", 1)
        except HostUnavailable as error:
            failures.append(error)

    second = threading.Thread(target=run_second)
    second.start()
    time.sleep(0.05)
    pool.close()
    second.join(timeout=2)
    assert len(failures) == 1
    release.set()
    first.join(timeout=2)


def test_pool_allows_batch_parallelism_and_caps_idle_cache():
    entered = [threading.Event(), threading.Event()]
    releases = [threading.Event(), threading.Event()]
    hosts: list[FakeHost] = []

    class BlockingHost(FakeHost):
        def __init__(self, index: int) -> None:
            super().__init__(['{"ok":true,"error":""}'] * 2)
            self.index = index

        def request(self, payload: str, timeout: float) -> str:
            self.requests.append(payload)
            entered[self.index].set()
            assert releases[self.index].wait(timeout=2)
            return '{"ok":true,"error":""}'

    def spawn() -> FakeHost:
        host = BlockingHost(len(hosts))
        hosts.append(host)
        return host

    pool = HostPool(limit=2, idle_limit=1, spawn=spawn)
    threads = [threading.Thread(target=pool.execute, args=("{}", 1)) for _ in range(2)]
    for thread in threads:
        thread.start()
    assert entered[0].wait(timeout=2)
    assert entered[1].wait(timeout=2)
    assert len(hosts) == 2  # 活跃并发可达 limit，不被空闲缓存上限卡住
    for release in releases:
        release.set()
    for thread in threads:
        thread.join(timeout=2)
    assert sum(1 for host in hosts if host.killed) == 1  # 空闲缓存只留 idle_limit 个
    assert sum(1 for host in hosts if host.alive) == 1
    pool.close()


def test_host_limit_reads_env(monkeypatch):
    from convert_tool.config.settings import auto_concurrency

    monkeypatch.delenv("CONVERT_OFFICE_HOSTS", raising=False)
    monkeypatch.delenv("CONVERT_MAX_CONCURRENT_BATCHES", raising=False)
    assert host_limit() == max(1, min(8, auto_concurrency()))
    monkeypatch.setenv("CONVERT_MAX_CONCURRENT_BATCHES", "3")
    assert host_limit() == 3
    monkeypatch.setenv("CONVERT_MAX_CONCURRENT_BATCHES", "99")
    assert host_limit() == 8
    monkeypatch.setenv("CONVERT_OFFICE_HOSTS", "4")
    assert host_limit() == 4
    monkeypatch.setenv("CONVERT_OFFICE_HOSTS", "99")
    assert host_limit() == 8
    monkeypatch.setenv("CONVERT_MAX_CONCURRENT_BATCHES", "3")
    monkeypatch.setenv("CONVERT_OFFICE_HOSTS", "abc")
    assert host_limit() == 3


def test_host_can_be_disabled_by_env(monkeypatch):
    monkeypatch.delenv("CONVERT_OFFICE_HOST", raising=False)
    assert office_host.host_enabled() is True
    for value in ("0", "false", "no", "off", "FALSE"):
        monkeypatch.setenv("CONVERT_OFFICE_HOST", value)
        assert office_host.host_enabled() is False


class _FakeRunner(OfficeComRunner):
    def __init__(self) -> None:  # 跳过 refresh 的真实注册表探测
        self.timeout = 30
        self._progids = {"word": "Word.Application"}
        self.host_result: object = HostUnavailable("起不来")
        self.process_calls = 0

    def _convert_via_process(self, source, target_path, progid, family, target) -> None:
        self.process_calls += 1
        target_path.write_bytes(b"%PDF-1.4 fake")


def test_runner_falls_back_to_one_shot_when_host_unavailable(tmp_path, monkeypatch):
    monkeypatch.delenv("CONVERT_OFFICE_HOST", raising=False)
    host = FakeHost([])  # 任何请求都抛 HostUnavailable
    office_host.reset_pool(HostPool(limit=1, spawn=lambda: host))
    monkeypatch.setattr(office_host, "_POOL", office_host._POOL)

    runner = _FakeRunner()
    source = tmp_path / "a.docx"
    source.write_bytes(b"docx")
    out = tmp_path / "a.pdf"

    runner.convert_to(source, out, _pdf())

    assert runner.process_calls == 1
    assert out.read_bytes().startswith(b"%PDF")
    office_host.reset_pool(None)


def test_runner_uses_host_when_it_succeeds(tmp_path, monkeypatch):
    monkeypatch.delenv("CONVERT_OFFICE_HOST", raising=False)
    host = FakeHost(['{"ok":true,"error":""}'])
    office_host.reset_pool(HostPool(limit=1, spawn=lambda: host))

    runner = _FakeRunner()
    source = tmp_path / "b.docx"
    source.write_bytes(b"docx")
    out = tmp_path / "b.pdf"
    # 宿主成功时产物由宿主写盘，这里模拟写盘后再校验
    original = host.request

    def request_and_write(payload: str, timeout: float) -> str:
        data = json.loads(payload)
        Path(data["target"]).write_bytes(b"%PDF-1.4 host")
        return original(payload, timeout)

    host.request = request_and_write

    runner.convert_to(source, out, _pdf())

    assert runner.process_calls == 0
    assert out.read_bytes() == b"%PDF-1.4 host"
    office_host.reset_pool(None)


def test_runner_retries_with_new_process_when_host_reports_failure(tmp_path, monkeypatch):
    monkeypatch.delenv("CONVERT_OFFICE_HOST", raising=False)
    host = FakeHost(['{"ok":false,"error":"RPC 失败"}'])
    office_host.reset_pool(HostPool(limit=1, spawn=lambda: host))

    runner = _FakeRunner()
    source = tmp_path / "c.docx"
    source.write_bytes(b"docx")
    out = tmp_path / "c.pdf"

    runner.convert_to(source, out, _pdf())

    assert runner.process_calls == 1
    office_host.reset_pool(None)


def test_runner_skips_host_when_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("CONVERT_OFFICE_HOST", "0")
    host = FakeHost(['{"ok":true,"error":""}'])
    office_host.reset_pool(HostPool(limit=1, spawn=lambda: host))

    runner = _FakeRunner()
    source = tmp_path / "d.docx"
    source.write_bytes(b"docx")
    out = tmp_path / "d.pdf"

    runner.convert_to(source, out, _pdf())

    assert host.requests == []
    assert runner.process_calls == 1
    office_host.reset_pool(None)


def _pdf():
    from convert_tool.domain.value_objects import FileFormat

    return FileFormat("pdf")
