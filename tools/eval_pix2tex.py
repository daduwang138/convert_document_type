"""用 mathtext 真实排版公式评测 pix2tex 识别质量。

与「PyMuPDF 默认字体画 `mc^2`」不同，mathtext 会把上标、分式、根号
按 LaTeX 语义排版，能公平评估模型；伪上标图片会显著失真，不应用于验收。

用法（在装了 pix2tex 的 Python 3.12 上运行）：

    .\\.venv-pix2tex\\Scripts\\python.exe tools\\eval_pix2tex.py
    "C:\\Program Files\\Python312\\python.exe" tools\\eval_pix2tex.py --worker

`--worker` 走完整的 `SubprocessFormulaRecognizer` 契约（stdin PNG → stdout JSON），
默认模式在同进程加载一次模型逐条识别，速度快。输出 JSON 可写 `--output`。
"""

from __future__ import annotations

import argparse
import difflib
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WORKER = ROOT / "tools" / "pix2tex_worker.py"

FORMULAS = (
    r"E = mc^2",
    r"E = mc^2 \pm 2",
    r"\frac{a}{b} + \sqrt{c} = d",
    r"x_i + y_j = z_{ij}",
    r"\alpha + \beta = \gamma",
    r"\sum_{i=1}^{n} i = \frac{n(n+1)}{2}",
    r"\int_{0}^{1} x^2 dx = \frac{1}{3}",
    r"a^2 + b^2 = c^2",
)

_FORMAT_COMMANDS = re.compile(
    r"\\(?:left|right|textstyle|displaystyle|!|,|;|:|quad|qquad)"
)
_SUPER_SINGLE = re.compile(r"\^\{([^{}])\}")
_SUB_SINGLE = re.compile(r"_\{([^{}])\}")
CONTRACT_PREFIX = "PIX2TEX_JSON:"


def render(latex: str) -> bytes:
    figure = plt.figure(figsize=(10, 1.8), dpi=160)
    figure.text(0.02, 0.5, f"${latex}$", fontsize=28, va="center")
    buffer = io.BytesIO()
    figure.savefig(
        buffer,
        format="png",
        bbox_inches="tight",
        pad_inches=0.08,
        facecolor="white",
    )
    plt.close(figure)
    return buffer.getvalue()


def normalise(text: str) -> str:
    r"""只归一排版差异；保留花括号分组与 `\equiv` 等语义命令。

    否则 `\frac{a}{b}` 与 `\frac{ab}` 会归一成同一个式子，基线出现假阳性。
    """
    text = _FORMAT_COMMANDS.sub("", text)
    text = _SUPER_SINGLE.sub(r"^\1", text)
    text = _SUB_SINGLE.sub(r"_\1", text)
    return text.replace(" ", "")


def similarity(expected: str, got: str) -> float:
    return round(
        difflib.SequenceMatcher(
            None, normalise(expected), normalise(got)
        ).ratio(),
        3,
    )


_MODEL = None


def recognize_direct(image: bytes) -> str:
    global _MODEL
    if _MODEL is None:
        from pix2tex.cli import LatexOCR

        _MODEL = LatexOCR()
    return str(_MODEL(Image.open(io.BytesIO(image))))


def recognize_worker(image: bytes, python: str, worker: Path) -> str:
    completed = subprocess.run(
        [python, str(worker)],
        input=image,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=300,
        check=False,
    )
    if completed.returncode != 0:
        return ""
    lines = [
        line.strip()
        for line in completed.stdout.decode(
            "utf-8", errors="replace"
        ).splitlines()
        if line.strip()
    ]
    candidates = [
        line[len(CONTRACT_PREFIX) :]
        for line in lines
        if line.startswith(CONTRACT_PREFIX)
    ] or lines
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        latex = payload.get("latex") if isinstance(payload, dict) else None
        if isinstance(latex, str):
            return latex
    return ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--worker-path", type=Path, default=DEFAULT_WORKER)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    rows = []
    for expected in FORMULAS:
        image = render(expected)
        got = (
            recognize_worker(image, args.python, args.worker_path)
            if args.worker
            else recognize_direct(image)
        )
        rows.append(
            {
                "expected": expected,
                "got": got,
                "similarity": similarity(expected, got),
            }
        )

    scores = [row["similarity"] for row in rows]
    payload = {
        "mode": "worker" if args.worker else "direct",
        "formulas": rows,
        "summary": {
            "count": len(scores),
            "average_similarity": round(sum(scores) / len(scores), 3),
            "exact_after_normalise": sum(score == 1.0 for score in scores),
            "above_0_8": sum(score >= 0.8 for score in scores),
        },
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
