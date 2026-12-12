"""构建「浏览器模式」本地服务包：exe 内置 Python/依赖，web/ 与 storage/ 外置。

用法：`py -3.12 build_server.py`
产物：`dist/文档转换服务/`，双击其中的 exe 即启动本地服务并打开浏览器。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "文档转换服务"
EXE_NAME = "文档转换服务.exe" if os.name == "nt" else "文档转换服务"

# cmd.exe 按系统 ANSI 代码页读取 .bat，写中文 exe 名会乱码；改成自动查找当前目录 exe。
START_BAT = """@echo off
cd /d "%~dp0"
set "EXE="
for %%F in ("*.exe") do if not defined EXE set "EXE=%%~fF"
if not defined EXE (
  echo exe not found
  exit /b 1
)
"%EXE%"
"""

STOP_BAT = """@echo off
cd /d "%~dp0"
if not exist storage\\server.pid (
  echo Service is not running.
  exit /b 1
)
set /p PID=<storage\\server.pid
taskkill /PID %PID% /F
if exist storage\\server.pid del storage\\server.pid
"""

START_SH = """#!/bin/sh
cd "$(dirname "$0")"
exec ./文档转换服务 "$@"
"""

STOP_SH = """#!/bin/sh
cd "$(dirname "$0")"
if [ ! -f storage/server.pid ]; then echo "service is not running"; exit 1; fi
kill "$(cat storage/server.pid)" && rm -f storage/server.pid
"""


def _write(path: Path, content: str, *, crlf: bool = False) -> None:
    path.write_text(
        content.replace("\n", "\r\n") if crlf else content,
        encoding="utf-8",
    )
    if path.suffix == ".sh" and os.name != "nt":
        path.chmod(0o755)


def main() -> None:
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "server.spec"],
        cwd=ROOT,
        check=True,
    )
    if not (DIST / EXE_NAME).is_file():
        raise SystemExit(f"打包产物缺少可执行文件：{DIST / EXE_NAME}")
    target_web = DIST / "web"
    if target_web.exists():
        shutil.rmtree(target_web)
    shutil.copytree(ROOT / "web", target_web)
    (DIST / "storage").mkdir(exist_ok=True)

    if os.name == "nt":
        _write(DIST / "start.bat", START_BAT, crlf=True)
        _write(DIST / "stop.bat", STOP_BAT, crlf=True)
    else:
        _write(DIST / "start.sh", START_SH)
        _write(DIST / "stop.sh", STOP_SH)

    print(f"完成：{DIST / EXE_NAME}")
    print("分发整个目录；双击 exe（或 start 脚本）启动服务并自动打开浏览器。")
    print("web/ 可单独更新，storage/ 保存任务数据，stop 脚本可停止服务。")


if __name__ == "__main__":
    main()
