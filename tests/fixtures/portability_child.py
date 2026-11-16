"""在不同模拟环境下验证配置，由测试进程 spawn。

通过修改 os.cpu_count 与环境变量模拟不同电脑，而不是依赖当前机器的实际配置。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from convert_tool.config.settings import (  # noqa: E402
    Settings,
    auto_concurrency,
)


def main() -> None:
    cpu = int(sys.argv[1])
    storage = sys.argv[2]
    host = sys.argv[3] if len(sys.argv) > 3 else "127.0.0.1"

    os.cpu_count = lambda: cpu
    os.environ["CONVERT_STORAGE_DIR"] = storage
    os.environ["CONVERT_HOST"] = host

    settings = Settings.from_env()
    print(
        json.dumps(
            {
                "cpu": cpu,
                "auto": auto_concurrency(),
                "effective": settings.max_concurrent_batches,
                "storage": str(settings.storage_dir),
                "host": settings.host,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
