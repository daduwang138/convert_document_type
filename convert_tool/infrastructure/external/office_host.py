"""常驻 PowerShell 宿主：省掉每个文件 0.8 秒的 powershell.exe 启动开销。

设计取向：**只复用解释器，不复用 Office 应用**。每个请求仍在宿主内新建 COM 对象、
用完即 Quit，所以稳定性与「一文件一进程」完全一致（实测本机 WPS 的 COM 走在同一个
实例里第二个文件必崩，0x800706BE），只是把进程启动成本摊掉。

失败即降级：宿主起不来、超时、进程已退出，调用方会退回原来的一次性 `powershell.exe
-File script.ps1` 路径，行为与之前一致。
"""

from __future__ import annotations

import atexit
import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

from convert_tool.config.settings import auto_concurrency

DEFAULT_IDLE_HOSTS = 2
MAX_HOSTS = 8
IDLE_SECONDS = 90.0

# 宿主脚本：从 stdin 读一行 JSON，导出 PDF，把结果按一行 JSON 写回 stdout。
# 用 -EncodedCommand 传入，绕开中文路径与引号转义问题。
BOOTSTRAP = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding $false
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false

function Count-Pages($req) {
    $app = New-Object -ComObject $req.progid
    try {
        $app.Visible = $false
        $app.DisplayAlerts = 0
        $doc = $app.Documents.Open($req.source, $false, $true)
        try {
            try { $doc.Repaginate() } catch {}
            return [int]$doc.ComputeStatistics(2)
        } finally { try { $doc.Close($false) } catch {} }
    } finally { try { $app.Quit() } catch {} }
}

function Export-Pdf($req) {
    $app = New-Object -ComObject $req.progid
    try {
        switch ($req.family) {
            'word' {
                $app.Visible = $false
                $app.DisplayAlerts = 0
                $doc = $app.Documents.Open($req.source, $false, $true)
                try { $doc.ExportAsFixedFormat($req.target, 17) } finally { try { $doc.Close($false) } catch {} }
            }
            'excel' {
                $app.Visible = $false
                $app.DisplayAlerts = $false
                $book = $app.Workbooks.Open($req.source, 0, $true)
                try { $book.ExportAsFixedFormat(0, $req.target) } finally { try { $book.Close($false) } catch {} }
            }
            'ppt' {
                $pres = $app.Presentations.Open($req.source, $true, $false, $false)
                try { $pres.SaveAs($req.target, 32) } finally { try { $pres.Close() } catch {} }
            }
            default { throw "未知的 Office 家族: $($req.family)" }
        }
    } finally {
        try { $app.Quit() } catch {}
    }
    if (-not (Test-Path -LiteralPath $req.target)) { throw 'Office 未生成 PDF 文件' }
}

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if ($line.Trim().Length -eq 0) { continue }
    try {
        $req = $line | ConvertFrom-Json
        $action = 'convert'
        if ($req.PSObject.Properties.Name -contains 'action') { $action = [string]$req.action }
        if ($action -eq 'count_pages') {
            $pages = Count-Pages $req
            $resp = @{ ok = $true; error = ''; pages = $pages }
        } else {
            Export-Pdf $req
            $resp = @{ ok = $true; error = '' }
        }
    } catch {
        $message = ($_.Exception.Message -split "`r?`n")[0]
        $resp = @{ ok = $false; error = $message }
    }
    [Console]::Out.WriteLine(($resp | ConvertTo-Json -Compress))
    [Console]::Out.Flush()
}
"""


def host_enabled() -> bool:
    """`CONVERT_OFFICE_HOST=0` 可关闭宿主，退回一文件一进程。"""
    return os.getenv("CONVERT_OFFICE_HOST", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def host_limit() -> int:
    """活跃宿主并发上限：`CONVERT_OFFICE_HOSTS` 优先，否则跟随转换批次并发。"""
    raw = os.getenv("CONVERT_OFFICE_HOSTS", "").strip()
    if raw:
        try:
            return max(1, min(MAX_HOSTS, int(raw)))
        except ValueError:
            pass
    concurrency = os.getenv("CONVERT_MAX_CONCURRENT_BATCHES", "").strip()
    if concurrency:
        try:
            return max(1, min(MAX_HOSTS, int(concurrency)))
        except ValueError:
            pass
    return max(1, min(MAX_HOSTS, auto_concurrency()))


def encode_request(
    source: Path,
    target: Path,
    progid: str,
    family: str,
    action: str = "convert",
) -> str:
    """一行 JSON；单引号无关，路径里的反斜杠由 json 统一转义。"""
    payload = {
        "source": str(source),
        "target": str(target),
        "progid": progid,
        "family": family,
    }
    if action != "convert":
        payload["action"] = action
    return json.dumps(payload, ensure_ascii=False)


def decode_page_count_response(line: str) -> int | None:
    """解析宿主页数统计响应；失败或无 pages 字段返回 None。"""
    ok, _detail = decode_response(line)
    if not ok:
        return None
    payload = json.loads(line)
    pages = payload.get("pages")
    if isinstance(pages, bool) or not isinstance(pages, int) or pages <= 0:
        return None
    return pages


def decode_response(line: str) -> tuple[bool, str]:
    text = line.strip()
    if not text:
        raise ValueError("宿主未返回内容")
    payload = json.loads(text)
    if not isinstance(payload, dict) or "ok" not in payload:
        raise ValueError(f"宿主返回格式异常: {text[:120]}")
    return bool(payload["ok"]), str(payload.get("error") or "")


def encoded_bootstrap() -> str:
    """PowerShell 的 -EncodedCommand 要求 UTF-16LE + base64。"""
    import base64

    return base64.b64encode(BOOTSTRAP.encode("utf-16-le")).decode("ascii")


class HostUnavailable(RuntimeError):
    """宿主不可用（起不来、已退出、读超时）；调用方应退回一次性路径。"""


class _HostProcess:
    def __init__(self, process: subprocess.Popen) -> None:
        self._process = process
        self._lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self._process.stdout is not None
        for raw in self._process.stdout:
            self._lines.put(raw.rstrip("\r\n"))
        self._lines.put(None)

    @property
    def alive(self) -> bool:
        return self._process.poll() is None

    def request(self, payload: str, timeout: float) -> str:
        if not self.alive or self._process.stdin is None:
            raise HostUnavailable("宿主进程已退出")
        try:
            self._process.stdin.write(payload + "\n")
            self._process.stdin.flush()
        except (BrokenPipeError, OSError) as error:
            raise HostUnavailable(f"写入宿主失败: {error}") from error
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty as error:
            self.kill()
            raise HostUnavailable(f"宿主 {timeout:.0f} 秒内无响应") from error
        if line is None:
            raise HostUnavailable("宿主输出流已关闭")
        return line

    def kill(self) -> None:
        try:
            if self._process.poll() is None:
                self._process.kill()
        except OSError:
            pass
        for stream in (self._process.stdin, self._process.stdout):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass


def _spawn() -> _HostProcess:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            encoded_bootstrap(),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=creationflags,
    )
    return _HostProcess(process)


class HostPool:
    """按需拉起、并发受控、空闲回收的宿主池。

    ``limit`` 限制同时活跃（含正在拉起）的宿主数，达到上限后新请求等待其它请求
    归还宿主，避免批次并发时无限制拉起进程；``idle_limit`` 单独限制空闲缓存数量，
    超出的归还宿主直接回收，空闲时不会长期常驻过多进程。
    """

    def __init__(
        self,
        limit: int | None = None,
        spawn=None,
        idle_seconds: float = IDLE_SECONDS,
        idle_limit: int | None = None,
    ):
        self._limit = max(1, limit if limit is not None else host_limit())
        self._idle_limit = max(0, idle_limit if idle_limit is not None else DEFAULT_IDLE_HOSTS)
        self._spawn = spawn or _spawn
        self._idle_seconds = idle_seconds
        self._idle: list[tuple[_HostProcess, float]] = []
        self._active = 0
        self._condition = threading.Condition()
        self._closed = False

    def _reap_idle_locked(self) -> None:
        now = time.monotonic()
        kept: list[tuple[_HostProcess, float]] = []
        for host, since in self._idle:
            if now - since > self._idle_seconds or not host.alive:
                host.kill()
            else:
                kept.append((host, since))
        self._idle = kept

    def _trim_idle_locked(self) -> None:
        while len(self._idle) > self._idle_limit:
            host, _ = self._idle.pop(0)
            host.kill()

    def _acquire(self) -> _HostProcess:
        with self._condition:
            while True:
                if self._closed:
                    raise HostUnavailable("宿主池已关闭")
                self._reap_idle_locked()
                if self._idle:
                    self._active += 1
                    return self._idle.pop()[0]
                if self._active < self._limit:
                    self._active += 1  # 预留槽位，锁外拉起进程
                    break
                self._condition.wait()
        try:
            return self._spawn()
        except BaseException:
            with self._condition:
                self._active -= 1
                self._condition.notify()
            raise

    def _release(self, host: _HostProcess) -> None:
        with self._condition:
            self._active -= 1
            if self._closed or not host.alive:
                host.kill()
            else:
                self._idle.append((host, time.monotonic()))
                self._trim_idle_locked()
            self._condition.notify()

    def execute(self, payload: str, timeout: float) -> str:
        host = self._acquire()
        try:
            line = host.request(payload, timeout)
        except BaseException:
            # 含 HostUnavailable：出问题的宿主不再回池，并归还并发槽位。
            try:
                host.kill()
            finally:
                self._release(host)
            raise
        self._release(host)
        return line

    def prewarm(self) -> bool:
        """提前拉起一个宿主进程，让第一次 Office 转换不必等解释器启动。"""
        try:
            host = self._acquire()
        except Exception:  # pragma: no cover - 起不来就等首次请求再试
            return False
        self._release(host)
        return True

    def close(self) -> None:
        with self._condition:
            self._closed = True
            hosts, self._idle = self._idle, []
            self._condition.notify_all()
        for host, _ in hosts:
            host.kill()


_POOL_LOCK = threading.Lock()
_POOL: HostPool | None = None


def shared_pool() -> HostPool:
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = HostPool()
            atexit.register(_POOL.close)
        return _POOL


def reset_pool(pool: HostPool | None = None) -> None:
    """测试或切换配置时替换/清空共享池。"""
    global _POOL
    with _POOL_LOCK:
        if _POOL is not None:
            _POOL.close()
        _POOL = pool


def prewarm_in_background() -> None:
    """启动时后台预热一个宿主；失败无声，首请求会再拉起。"""
    if not host_enabled():
        return
    threading.Thread(target=shared_pool().prewarm, daemon=True).start()
