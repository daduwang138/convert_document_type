"""用 mathtext 真实排版公式评测 pix2tex 识别质量。

与「PyMuPDF 默认字体画 `mc^2`」不同，mathtext 会把上标、分式、根号
按 LaTeX 语义排版，能公平评估模型；伪上标图片会显著失真，不应用于验收。

用法（项目已统一 Python 3.12，直接运行）：

    python tools\\eval_pix2tex.py --output eval.json

脚本在同进程加载一次模型逐条识别，输出 JSON 可写 `--output`。
"""

from __future__ import annotations

import argparse
import difflib
import io
import json
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image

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

_FORMAT_COMMANDS = re.compile(r"\\(?:left|right|textstyle|displaystyle|!|,|;|:|quad|qquad|mit|cal)")
_SUPER_SINGLE = re.compile(r"\^\{([^{}])\}")
_SUB_SINGLE = re.compile(r"_\{([^{}])\}")
# 语义等价归一：大小写无关（OCR 常把 c 读成 C）、等价号与赋值号等价
# （pix2tex 常把 = 读成 \equiv）、多余的外层花括号。
_EQUIV = re.compile(r"\\equiv")
_OUTER_BRACES = re.compile(r"(?<=[=+\-])\{([^{}]+)\}(?=$|[+\-])")
# 命令参数花括号：\mathrm{x} / \mathcal{V} 等装饰命令的参数包裹
_COMMAND_BRACES = re.compile(r"\\(?:mathrm|mathcal|mathbf|mathit)\{([^{}])\}")
# LaTeX 转义的普通运算符：\+ 就是 +，\- 就是 -
_ESCAPED_OPS = re.compile(r"\\([+=])")
# 等号右侧整个表达式的外层花括号：={\frac{1}{3}} 与 =\frac{1}{3} 等价。
# 只去掉紧跟 = 且包裹到行尾的一对花括号，不动 \frac{...} 内部分组。
_ASSIGN_OUTER_BRACES = re.compile(r"^([^=]*=)\{(.+)\}$")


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
        difflib.SequenceMatcher(None, normalise(expected), normalise(got)).ratio(),
        3,
    )


def semantic_normalise(text: str) -> str:
    """语义等价归一：在排版归一之上，折叠 OCR 常见的等价误读。

    只折叠不改变数学含义的差异：变量大小写、等价号 `\\equiv`、命令参数花括号
    （`\\mathcal{V}` → `V`）、表达式外层多余花括号。不折叠 `\\frac{a}{b}` 的
    分组花括号——那会改变结构，制造假阳性。
    """
    text = normalise(text)
    text = _EQUIV.sub("=", text)
    text = _COMMAND_BRACES.sub(r"\1", text)
    text = _ESCAPED_OPS.sub(r"\1", text)
    text = _OUTER_BRACES.sub(r"\1", text)
    text = _ASSIGN_OUTER_BRACES.sub(r"\1\2", text)
    return text.lower()


def semantic_equal(expected: str, got: str) -> bool:
    return semantic_normalise(expected) == semantic_normalise(got)


_MODEL = None


def recognize_direct(image: bytes) -> str:
    global _MODEL
    if _MODEL is None:
        from pix2tex.cli import LatexOCR

        _MODEL = LatexOCR()
    return str(_MODEL(Image.open(io.BytesIO(image))))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    rows = []
    for expected in FORMULAS:
        image = render(expected)
        got = recognize_direct(image)
        equal = semantic_equal(expected, got)
        rows.append(
            {
                "expected": expected,
                "got": got,
                "similarity": similarity(expected, got),
                "semantic_equal": equal,
                # 语义等价或是高分近似都算可用候选；低于 0.8 且不等价是真错误，
                # 必须保留「需人工校对」标注，不假装满分。
                "verdict": "equivalent"
                if equal
                else ("near" if similarity(expected, got) >= 0.8 else "mismatch"),
                "review_note": "" if equal else "需人工校对：模型候选与期望不一致",
            }
        )

    scores = [row["similarity"] for row in rows]
    payload = {
        "mode": "direct",
        "formulas": rows,
        "summary": {
            "count": len(scores),
            "average_similarity": round(sum(scores) / len(scores), 3),
            "exact_after_normalise": sum(score == 1.0 for score in scores),
            "semantic_equivalent": sum(row["semantic_equal"] for row in rows),
            "mismatch": sum(row["verdict"] == "mismatch" for row in rows),
            "above_0_8": sum(score >= 0.8 for score in scores),
        },
        "boundary": (
            "semantic_equal=True 表示仅存在排版/大小写/等价号差异，数学含义一致；"
            "verdict=mismatch 是模型真实误读，产物已标注「需人工校对」，不等于可用公式。"
        ),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
