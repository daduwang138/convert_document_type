from __future__ import annotations

import base64
import json
import logging
import re
import subprocess
import urllib.request
from pathlib import Path
from typing import Sequence

from convert_tool.domain.ports import FormulaRecognizer

from .formula import to_latex

logger = logging.getLogger(__name__)

MAX_FORMULA_IMAGE_BYTES = 8 * 1024 * 1024
MAX_FORMULA_RESPONSE_BYTES = 256 * 1024
MAX_FORMULA_LATEX_CHARS = 4000
WORKER_CONTRACT_PREFIX = "PIX2TEX_JSON:"


def _parse_worker_output(stdout: bytes) -> tuple[str, bool]:
    """正向解析契约行；返回 (LaTeX, 是否拿到合法 JSON)。

    只接受带固定前缀的行；为兼容旧 worker，退而取第一条纯 JSON 行。
    绝不反向盲取——契约行之后的日志/伪造字段不能覆盖真实结果。
    """
    lines = [
        line.strip()
        for line in stdout.decode("utf-8", errors="replace").splitlines()
        if line.strip()
    ]
    candidates = [
        line[len(WORKER_CONTRACT_PREFIX) :]
        for line in lines
        if line.startswith(WORKER_CONTRACT_PREFIX)
    ] or lines
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and "latex" in payload:
            latex = payload["latex"]
            return (
                (latex[:MAX_FORMULA_LATEX_CHARS], True)
                if isinstance(latex, str)
                else ("", True)
            )
    return "", False

_OCR_CARET = re.compile(r"(?<=[A-Za-z])A(?=\d)")
_MATH_OPERATORS = frozenset("=+-*/·×÷")
_FORMULA_STRUCTURE = frozenset("^_/√∑∫∂∞")


def _looks_like_image_formula(text: str) -> bool:
    """OCR 文本专用判定：数学符号常被识别错，改用结构特征而非符号表。

    括号不算运算符——「Model A1 = v2 (x2)」这类图片标题只有单个等号，
    不能判为公式；需要显式上下标 / 分式，或至少两个数学运算符。
    """
    compact = "".join(text.split())
    if not compact or len(compact) > 120:
        return False
    if any("\u4e00" <= char <= "\u9fff" for char in compact) or "=" not in compact:
        return False
    letters = sum(1 for char in compact if char.isalpha())
    digits = sum(1 for char in compact if char.isdigit())
    if letters < 2 or digits < 1:
        return False
    operators = sum(1 for char in compact if char in _MATH_OPERATORS)
    return any(char in compact for char in _FORMULA_STRUCTURE) or operators >= 2


def _normalise_ocr_formula(text: str) -> str:
    """OCR 常把 `^` 读成 `A`（mc^2 → mcA2），但完整英文单词（BetaA1）不改。"""
    pieces: list[str] = []
    last = 0
    for match in _OCR_CARET.finditer(text):
        start = match.start()
        index = start - 1
        while index >= 0 and text[index].isalpha():
            index -= 1
        if len(text[index + 1 : start]) >= 3:
            continue
        pieces.append(text[last:start])
        pieces.append("^")
        last = match.end()
    pieces.append(text[last:])
    return "".join(pieces)


class HeuristicFormulaRecognizer:
    """文本层公式 → LaTeX 候选，零依赖、始终可用。"""

    name = "heuristic"
    priority = 10

    @property
    def available(self) -> bool:
        return True

    def recognize(self, text: str = "", image: bytes | None = None) -> str:
        return to_latex(text) if text and text.strip() else ""


class WindowsOcrFormulaRecognizer:
    """图片公式 → Windows 内置 OCR → 公式判定 → LaTeX 候选。

    填补「公式只存在于图片、PDF 无文本层」的空白，不声称是公式识别模型。
    """

    name = "windows-ocr"
    priority = 20

    def __init__(self, engine) -> None:
        self._engine = engine

    @property
    def available(self) -> bool:
        return bool(self._engine.status.available)

    def recognize(self, text: str = "", image: bytes | None = None) -> str:
        if image is None or len(image) > MAX_FORMULA_IMAGE_BYTES:
            return ""
        try:
            lines = self._engine.recognize_image(image)
        except Exception as error:
            logger.info(
                "公式 OCR 失败", extra={"error_type": type(error).__name__}
            )
            return ""
        combined = " ".join(lines).strip()
        if not _looks_like_image_formula(combined):
            return ""
        return to_latex(_normalise_ocr_formula(combined))


class HttpFormulaRecognizer:
    """外部公式识别模型后端（pix2tex / TrOCR / 自部署服务等）。

    契约：`POST {"text", "image_base64"}`，响应 `{"latex": str}`。
    端点须经 `validate_external_endpoint` 校验，直连不走系统代理。
    """

    name = "http-model"
    # 显式配置的常驻服务优先于每次加载模型的子进程 worker。
    priority = 3

    def __init__(
        self,
        endpoint: str,
        api_key: str | None = None,
        timeout: float = 10.0,
    ) -> None:
        self._endpoint = endpoint
        self._api_key = api_key
        self._timeout = timeout

    @property
    def available(self) -> bool:
        return bool(self._endpoint)

    def recognize(self, text: str = "", image: bytes | None = None) -> str:
        if not (text or image):
            return ""
        payload: dict = {"text": text or ""}
        if image is not None:
            if len(image) > MAX_FORMULA_IMAGE_BYTES:
                return ""
            payload["image_base64"] = base64.b64encode(image).decode("ascii")
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        request = urllib.request.Request(
            self._endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=self._timeout) as response:
                raw = response.read(MAX_FORMULA_RESPONSE_BYTES + 1)
        except (OSError, TimeoutError):
            return ""
        if len(raw) > MAX_FORMULA_RESPONSE_BYTES:
            return ""
        try:
            body = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return ""
        if not isinstance(body, dict):
            return ""
        latex = body.get("latex")
        return latex[:MAX_FORMULA_LATEX_CHARS] if isinstance(latex, str) else ""


class SubprocessFormulaRecognizer:
    """在独立 Python 环境中调用 pix2tex worker，避开 3.15 的依赖冲突与端口限制。

    只处理图片：stdin 传 PNG 字节，worker 以单行 JSON 返回 LaTeX。
    """

    name = "pix2tex-worker"
    priority = 4

    def __init__(
        self,
        python_executable: str,
        worker_path: str | Path,
        timeout: float = 120.0,
        max_failures: int = 3,
    ) -> None:
        self._python = str(python_executable)
        self._worker = Path(worker_path)
        self._timeout = timeout
        self._max_failures = max_failures
        self._failures = 0

    @property
    def available(self) -> bool:
        if self._failures >= self._max_failures:
            return False
        return Path(self._python).is_file() and self._worker.is_file()

    def recognize(self, text: str = "", image: bytes | None = None) -> str:
        if (
            image is None
            or not self.available
            or len(image) > MAX_FORMULA_IMAGE_BYTES
        ):
            return ""
        try:
            completed = subprocess.run(
                [self._python, str(self._worker)],
                input=image,
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired, ValueError):
            self._failures += 1
            return ""
        if completed.returncode != 0:
            self._failures += 1
            return ""
        latex, parsed = _parse_worker_output(completed.stdout)
        if not parsed:
            self._failures += 1
            return ""
        self._failures = 0
        return latex


class FormulaRecognitionChain:
    """按 priority 依次尝试可用后端；单个后端失败不影响版面分析主链路。"""

    def __init__(
        self, recognizers: Sequence[FormulaRecognizer] | None = None
    ) -> None:
        self._all = tuple(recognizers or (HeuristicFormulaRecognizer(),))

    @property
    def backend_names(self) -> tuple[str, ...]:
        return tuple(
            item.name
            for item in sorted(
                (candidate for candidate in self._all if candidate.available),
                key=lambda candidate: candidate.priority,
            )
        )

    def recognize(
        self, text: str = "", image: bytes | None = None
    ) -> tuple[str, str]:
        for item in sorted(
            (candidate for candidate in self._all if candidate.available),
            key=lambda candidate: candidate.priority,
        ):
            try:
                latex = item.recognize(text=text, image=image)
            except Exception as error:
                logger.info(
                    "公式识别后端 %s 失败", item.name,
                    extra={"error_type": type(error).__name__},
                )
                continue
            if latex and latex.strip():
                return latex.strip(), item.name
        return (to_latex(text) if text and text.strip() else ""), "heuristic"
