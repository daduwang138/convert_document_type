"""按需拉取 TableFormer（Docling）离线权重。

权重共约 185 MB（encoder 103 MB + decoder 74 MB + decoder 数据分片），CDLA-Permissive-2.0 /
Apache-2.0，不进 Git。放进 ``convert_tool/infrastructure/tables/models/tableformer/`` 后，
用 ``CONVERT_TABLEFORMER=1`` 启用——默认走 SLANet+，原因见 ``tables/tableformer.py``。

用法::

    py -3.12 -m tools.fetch_table_models            # 下载缺失文件并校验 sha256
    py -3.12 -m tools.fetch_table_models --check    # 只校验
"""

from __future__ import annotations

import argparse
import hashlib
import urllib.request
from pathlib import Path

RELEASE = "https://github.com/docling-project/docling.rs/releases/download/models-v1-4bf6ab59c6bf"
TARGET = (
    Path(__file__).resolve().parents[1]
    / "convert_tool"
    / "infrastructure"
    / "tables"
    / "models"
    / "tableformer"
)

# 文件名 → (sha256, 字节数)，取自 models.json / export_record.json
ASSETS: dict[str, tuple[str, int]] = {
    "encoder.onnx": ("6042884931d4a5b0c651676e53d7b40d6658fbc3d0c197ed5bf37386ff8aa96b", 107827334),
    "decoder.onnx": ("6d375047368e0374dff7cb60bfda4df2cc459f05ec091b6223ec082b8155fd53", 427022),
    "decoder.onnx.data": (
        "e72d3dff7a2cf4b6f490facb8518dc134ab715e483e8cdbd7e914fd5f19c20bd",
        77832192,
    ),
}


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            sha.update(chunk)
    return sha.hexdigest()


def verify(path: Path, expected: str) -> bool:
    return (
        path.is_file() and path.stat().st_size == ASSETS[path.name][1] and digest(path) == expected
    )


def download(name: str) -> Path:
    target = TARGET / name
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    urllib.request.urlretrieve(f"{RELEASE}/{name}", temporary)
    temporary.replace(target)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只校验，不下载")
    args = parser.parse_args()

    missing = 0
    for name, (sha, _size) in ASSETS.items():
        target = TARGET / name
        if verify(target, sha):
            print(f"ok      {name}")
            continue
        if args.check:
            print(f"missing {name}")
            missing += 1
            continue
        print(f"fetch   {name} ...")
        download(name)
        if verify(target, sha):
            print(f"ok      {name}")
        else:
            print(f"BAD     {name}（sha256 不符）")
            missing += 1
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
