"""构建桌面版 exe：调用 PyInstaller 并把 web/ 与 storage/ 外置到产物目录。

用法：`py -3.12 build_desktop.py`
产物：`dist/文档格式转换器/`（整个目录分发，双击其中的 exe 即可）
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "文档格式转换器"


def main() -> None:
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "desktop.spec"],
        cwd=ROOT,
        check=True,
    )
    if not DIST.is_dir():
        raise SystemExit(f"打包产物不存在：{DIST}")
    for name in ("web",):
        target = DIST / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(ROOT / name, target)
    (DIST / "storage").mkdir(exist_ok=True)
    print(f"完成：{DIST / '文档格式转换器.exe'}")
    print("分发整个目录；exe 同级 web/ 可单独更新，storage/ 保存任务数据。")


if __name__ == "__main__":
    main()
