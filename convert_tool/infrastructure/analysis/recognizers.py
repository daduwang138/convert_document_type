from __future__ import annotations

import base64
import importlib.util
import io
import json
import logging
import re
import threading
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any

from convert_tool.config.settings import resolves_to_private_address
from convert_tool.domain.ports import FormulaRecognizer, ImageTextOcrEngine
from convert_tool.infrastructure.resilience import CircuitBreaker
from convert_tool.infrastructure.resources import process_resources

from .formula import to_latex

logger = logging.getLogger(__name__)

_PIX2TEX_SLOT = "analysis.pix2tex"
# pix2tex 模型实例推理期共享内部预处理状态，多线程同时调用会互相干扰：推理串行化；
# 与加载槽解耦，避免持锁加载模型。
_PIX2TEX_INFER_LOCK = threading.RLock()


def _load_pix2tex() -> Any:
    from .pix2tex_engine import Pix2TexEngine

    return Pix2TexEngine()


# 相同裁剪图 + 源文本的识别结果跨调用复用；公式行在多份文档/多次转换里重复出现时
# 不必重复前向。容量有界，避免长驻服务内存无上限增长。
_PIX2TEX_RESULT_CACHE: dict[tuple[str, str], str] = {}
_PIX2TEX_RESULT_CACHE_LIMIT = 512


def reset_pix2tex_model() -> None:
    """释放已加载的 pix2tex 模型与结果缓存，下次识别重新加载（测试用）。"""
    process_resources().lazy(_PIX2TEX_SLOT, _load_pix2tex).reset()
    _PIX2TEX_RESULT_CACHE.clear()


MAX_FORMULA_IMAGE_BYTES = 8 * 1024 * 1024
MAX_FORMULA_RESPONSE_BYTES = 256 * 1024
MAX_FORMULA_LATEX_CHARS = 4000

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

    def __init__(self, engine: ImageTextOcrEngine) -> None:
        self._engine = engine

    @property
    def available(self) -> bool:
        return bool(self._engine.status.available)

    def recognize(self, text: str = "", image: bytes | None = None) -> str:
        if image is None or len(image) > MAX_FORMULA_IMAGE_BYTES:
            return ""
        try:
            lines = self._engine.recognize_image_text(image)
        except Exception as error:
            logger.info("公式 OCR 失败", extra={"error_type": type(error).__name__})
            return ""
        combined = " ".join(lines).strip()
        if not _looks_like_image_formula(combined):
            return ""
        return to_latex(_normalise_ocr_formula(combined))


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """外部端点已通过 SSRF 校验；跟随重定向会把请求（连同 Authorization）带到未校验的地址。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, f"unexpected redirect to {newurl}", headers, fp
        )


class HttpFormulaRecognizer:
    """外部公式识别模型后端（pix2tex / TrOCR / 自部署服务等）。

    契约：`POST {"text", "image_base64"}`，响应 `{"latex": str}`。
    端点须经 `validate_external_endpoint` 校验，直连不走系统代理，也不跟随重定向；
    除非显式允许私有地址，每次请求前都会重新解析域名复核（不缓存结果，解析失败
    按不可用处理）。校验与真正连接之间仍有极短的 DNS 重绑定窗口：urllib 连接时
    会再次解析，本类不固定已校验 IP。
    """

    name = "http-model"
    # 显式配置的常驻服务优先于每次加载模型的子进程 worker。
    priority = 3

    def __init__(
        self,
        endpoint: str,
        api_key: str | None = None,
        timeout: float = 10.0,
        allow_private: bool = False,
    ) -> None:
        self._endpoint = endpoint
        self._api_key = api_key
        self._timeout = timeout
        self._allow_private = allow_private
        self._breaker = CircuitBreaker()

    @property
    def available(self) -> bool:
        return bool(self._endpoint) and not self._breaker.open

    def _target_is_private(self) -> bool:
        # 不缓存解析结果：每次请求前复核，避免重绑定后在缓存窗口内绕过。
        return resolves_to_private_address(self._endpoint, unresolvable_as_private=True)

    def recognize(self, text: str = "", image: bytes | None = None) -> str:
        if not (text or image):
            return ""
        if not self._allow_private and self._target_is_private():
            logger.warning("formula_endpoint_rejected reason=resolves_to_private_address")
            self._breaker.record_failure()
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
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
        try:
            with opener.open(request, timeout=self._timeout) as response:
                raw = response.read(MAX_FORMULA_RESPONSE_BYTES + 1)
        except (OSError, TimeoutError):
            # 含被拒绝的重定向：HTTPError 是 OSError 的子类，按上游故障计入熔断。
            self._breaker.record_failure()
            return ""
        if len(raw) > MAX_FORMULA_RESPONSE_BYTES:
            self._breaker.record_failure()
            return ""
        try:
            body = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            self._breaker.record_failure()
            return ""
        if not isinstance(body, dict):
            self._breaker.record_failure()
            return ""
        latex = body.get("latex")
        self._breaker.record_success()
        return latex[:MAX_FORMULA_LATEX_CHARS] if isinstance(latex, str) else ""


class InProcessPix2TexRecognizer:
    """进程内 pix2tex 后端：项目统一 Python 3.12 后可直接 import。

    模型实例延迟加载并在进程内复用（共享槽归 `infrastructure.resources` 管理），避免每次
    识别都启动子进程并重新加载权重；`pix2tex` 未安装时 `available=False`，由识别链
    回退到其他后端。
    """

    name = "pix2tex"
    priority = 4

    @property
    def available(self) -> bool:
        try:
            return importlib.util.find_spec("pix2tex") is not None
        except (ImportError, ValueError):
            return False

    def _model_instance(self) -> Any:
        return process_resources().required(_PIX2TEX_SLOT, _load_pix2tex)

    def recognize(self, text: str = "", image: bytes | None = None) -> str:
        if image is None or not self.available:
            return ""
        if len(image) > MAX_FORMULA_IMAGE_BYTES:
            return ""
        import hashlib

        cache_key = (hashlib.sha1(image).hexdigest(), text)
        try:
            from PIL import Image

            with _PIX2TEX_INFER_LOCK:
                cached = _PIX2TEX_RESULT_CACHE.get(cache_key)
                if cached is not None:
                    return cached
                bitmap = Image.open(io.BytesIO(image))
                model = self._model_instance()
                recognize = getattr(model, "recognize", None)
                if callable(recognize):
                    latex = str(recognize(bitmap, source_text=text))
                else:
                    latex = str(model(bitmap))
                latex = latex[:MAX_FORMULA_LATEX_CHARS]
                if len(_PIX2TEX_RESULT_CACHE) >= _PIX2TEX_RESULT_CACHE_LIMIT:
                    _PIX2TEX_RESULT_CACHE.pop(next(iter(_PIX2TEX_RESULT_CACHE)))
                _PIX2TEX_RESULT_CACHE[cache_key] = latex
        except Exception as error:
            logger.warning(
                "pix2tex 公式识别失败",
                extra={
                    "code": "pix2tex_inference_failed",
                    "error_type": type(error).__name__,
                },
            )
            return ""
        return latex


class FormulaRecognitionChain:
    """按 priority 依次尝试可用后端；单个后端失败不影响版面分析主链路。"""

    def __init__(self, recognizers: Sequence[FormulaRecognizer] | None = None) -> None:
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

    def recognize(self, text: str = "", image: bytes | None = None) -> tuple[str, str]:
        for item in sorted(
            (candidate for candidate in self._all if candidate.available),
            key=lambda candidate: candidate.priority,
        ):
            try:
                latex = item.recognize(text=text, image=image)
            except Exception as error:
                logger.info(
                    "公式识别后端 %s 失败",
                    item.name,
                    extra={"error_type": type(error).__name__},
                )
                continue
            if latex and latex.strip():
                return latex.strip(), item.name
        return (to_latex(text) if text and text.strip() else ""), "heuristic"
