"""Windows 防火墙放行：本机服务需要入站放行，否则浏览器连不上。

Windows 防火墙策略是 `BlockInbound,AllowOutbound`：没有被规则放行的 exe，
其本机回环连接的 SYN 会被丢弃——表现为浏览器 `ERR_CONNECTION_TIMED_OUT`
（超时而非拒绝），且 exe 自己的健康检查同样连不上自己。

处理方式：首次运行时用 PowerShell 的 `New-NetFirewallRule` 加一条仅针对本 exe
的入站放行规则。改用 PowerShell 而不是 `netsh`：netsh 按系统 ANSI 代码页解析
命令行，遇到中文路径与中文规则名会直接报「无效的字符」。

加规则需要管理员权限，这里用 ShellExecute 的 runas 触发一次 UAC 提权。
规则已存在则跳过；提权被拒或失败也不影响服务启动，只在日志与控制台提示。
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

RULE_NAME = "Convert Tool Local Loopback"


def _is_windows() -> bool:
    return os.name == "nt"


def _ps_literal(value: object) -> str:
    """PowerShell 单引号字面量：路径里的 `'` 必须写成 `''`，否则脚本在提权进程里直接语法错误。"""
    return "'" + str(value).replace("'", "''") + "'"


def _rule_exists(exe_path: Path) -> bool:
    """同名放行规则是否已存在并启用。

    判定在 PowerShell 内部完成，只回 `yes`/`no`：中文路径经控制台代码页转码后
    在 Python 侧不可靠，旧实现拿回显路径做字符串比对，规则已存在也会判成没有，
    于是每次启动都去弹 UAC。
    """
    script = (
        "Get-NetFirewallRule -ErrorAction SilentlyContinue "
        f"-DisplayName {_ps_literal(RULE_NAME)} | "
        "Where-Object { $_.Enabled -eq 'True' } | "
        "Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue | "
        f"Where-Object {{ $_.Program -eq {_ps_literal(exe_path)} }} | "
        "Select-Object -First 1 | ForEach-Object { 'yes' }"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return "yes" in (result.stdout or "").lower()


def _add_rule(exe_path: Path) -> bool:
    """触发一次 UAC 提权来添加规则；用户拒绝或失败时返回 False。

    提权用 ShellExecuteW 的 runas 动词：`Start-Process -Verb RunAs` 没有
    `-Command` 参数（只有 `-FilePath`/`-ArgumentList`），旧写法每次都抛
    ParameterBindingException，规则从未真正添加，用户只看到「连不上」。
    """
    script = (
        f"New-NetFirewallRule -DisplayName {_ps_literal(RULE_NAME)} -Direction Inbound "
        f"-Action Allow -Program {_ps_literal(exe_path)} -Profile Any | Out-Null"
    )
    arguments = f'-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -Command "{script}"'
    try:
        import ctypes

        # 返回值 > 32 表示启动成功；5 表示用户在 UAC 里点了「否」。
        result = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "powershell.exe", arguments, None, 0
        )
    except (OSError, AttributeError):
        return False
    return int(result) > 32


def ensure_firewall_rule(exe_path: Path | None = None, *, wait_seconds: float = 0.0) -> bool:
    """确保本 exe 被防火墙入站放行。返回是否已具备放行规则。

    `wait_seconds` > 0 时等待规则落地：UAC 提权是异步弹窗，规则生效有延迟，
    不等待会让浏览器抢在规则之前连接，必然失败。
    """
    if not _is_windows():
        return True
    path = Path(exe_path or sys.executable).resolve()
    if not path.is_file():
        return False
    if _rule_exists(path):
        return True
    # ShellExecuteW 会一直挂在 UAC 弹窗上等人点，不能占着启动线程：后台去提权，
    # 主线程在截止时间内轮询规则是否落地。
    threading.Thread(target=_add_rule, args=(path,), daemon=True).start()
    deadline = time.monotonic() + max(wait_seconds, 0.0)
    while True:
        if _rule_exists(path):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(1.0, remaining))


def manual_hint(exe_path: Path) -> str:
    """给用户的手动放行命令（以管理员身份运行 PowerShell）。"""
    return (
        "若浏览器仍无法打开本机页面，请以管理员身份运行 PowerShell 执行："
        f'New-NetFirewallRule -DisplayName "{RULE_NAME}" -Direction Inbound '
        f'-Action Allow -Program "{exe_path}" -Profile Any'
    )


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(sys.executable)
    print("rule_exists_before=", _rule_exists(target))
    print("ensure_result=", ensure_firewall_rule(target))
    print("rule_exists_after=", _rule_exists(target))
