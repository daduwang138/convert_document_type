"""pix2tex 公式模型的轻量进程内封装。

不经过 ``pix2tex.cli``：后者导入 pandas / transformers / albumentations 等与本模型
无关的重型模块，冷启动明显更慢；这里直接加载 ``pix2tex.models.get_model`` 的权重、
tokenizer 与宽度回归器，并复现官方 ``LatexOCR`` 的预处理、自适应宽度与后处理。

解码步数默认沿用模型的 512；调用方给出源公式文本时，按源文本签名长度给出上界，
防止畸变公式行陷入重复输出（实测单行可占 16 秒）。上界与公式 OCR 校验侧允许的
最大 LaTeX 长度一致：``max(8*signature, signature + 48)``，不会截断本可通过校验
的结果。
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Any

_SIGNATURE_CHAR = re.compile(r"[0-9A-Za-z]")
_TEXT_COMMAND = re.compile(r"(\\(?:operatorname|mathrm|text|mathbf)\s?\*? \{.*?\})")


def decode_cap(source_text: str, max_seq_len: int = 512) -> int:
    """按源公式文本的 ASCII 字母数字长度给出最大解码步数。"""
    signature_length = sum(1 for char in source_text if _SIGNATURE_CHAR.fullmatch(char))
    if signature_length <= 0:
        return max_seq_len
    return min(max_seq_len, max(signature_length * 8, signature_length + 48))


def _post_process(s: str) -> str:
    """与 pix2tex.utils.post_process 相同：去掉 LaTeX 中多余空白。"""
    names = [match.replace(" ", "") for match in _TEXT_COMMAND.findall(s)]
    s = _TEXT_COMMAND.sub(lambda match: str(names.pop(0)), s)
    news = s
    noletter = r"[\W_^\d]"
    while True:
        s = news
        news = re.sub(rf"(?!\\ )({noletter})\s+?({noletter})", r"\1\2", s)
        news = re.sub(rf"(?!\\ )({noletter})\s+?([a-zA-Z])", r"\1\2", news)
        news = re.sub(rf"([a-zA-Z])\s+?({noletter})", r"\1\2", news)
        if news == s:
            break
    return s


def _model_directory() -> Path:
    spec = importlib.util.find_spec("pix2tex")
    if spec is None or not spec.submodule_search_locations:
        raise ImportError("pix2tex 未安装")
    return Path(list(spec.submodule_search_locations)[0]) / "model"


class Pix2TexEngine:
    """与 ``pix2tex.cli.LatexOCR`` 行为一致的最小推理封装。"""

    def __init__(self) -> None:
        import numpy as np
        import torch
        import yaml
        from munch import Munch
        from tokenizers import Tokenizer

        root = _model_directory()
        weights = root / "checkpoints" / "weights.pth"
        resizer_weights = root / "checkpoints" / "image_resizer.pth"
        if not weights.is_file():
            raise FileNotFoundError(f"pix2tex 权重不存在：{weights}")
        from pix2tex.models import get_model

        self._np = np
        self._torch = torch
        with open(root / "settings" / "config.yaml", encoding="utf-8") as handle:
            settings = yaml.load(handle, Loader=yaml.FullLoader)
        args = Munch({"epoch": 0}, **settings)
        args.update(Munch(no_cuda=True, debug=False))
        args.wandb = False
        args.device = "cpu"
        args.encoder_structure = args.get("encoder_structure", "hybrid")
        args.max_dimensions = [args.max_width, args.max_height]
        args.min_dimensions = [args.get("min_width", 32), args.get("min_height", 32)]
        args.decoder_args = args.get("decoder_args") or {}
        self.args = args
        self.model = get_model(args)
        self.model.load_state_dict(torch.load(str(weights), map_location="cpu"))
        self.model.eval()
        self.image_resizer: Any = None
        if resizer_weights.is_file():
            from timm.models.layers import StdConv2dSame
            from timm.models.resnetv2 import ResNetV2

            self.image_resizer = ResNetV2(
                layers=[2, 3, 3],
                num_classes=max(args.max_dimensions) // 32,
                global_pool="avg",
                in_chans=1,
                drop_rate=0.05,
                preact=True,
                stem_type="same",
                conv_layer=StdConv2dSame,
            ).to(args.device)
            self.image_resizer.load_state_dict(torch.load(str(resizer_weights), map_location="cpu"))
            self.image_resizer.eval()
        self._tokenizer = Tokenizer.from_file(str(root / "dataset" / "tokenizer.json"))

    def _pad(self, img: Any, divable: int = 32) -> Any:
        np = self._np
        from PIL import Image

        data = np.array(img.convert("LA"))
        if data[..., -1].var() == 0:
            data = (data[..., 0]).astype(np.uint8)
        else:
            data = (255 - data[..., -1]).astype(np.uint8)
        span = data.max() - data.min()
        data = (data - data.min()) / (span if span else 1) * 255
        if data.mean() > 128:
            gray = 255 * (data < 128).astype(np.uint8)
        else:
            gray = 255 * (data > 128).astype(np.uint8)
            data = 255 - data
        ys, xs = np.nonzero(gray)
        if len(xs) == 0:
            return Image.new("L", (divable, divable), 255)
        left, top = int(xs.min()), int(ys.min())
        width, height = int(xs.max()) - left + 1, int(ys.max()) - top + 1
        crop = data[top : top + height, left : left + width]
        image = Image.fromarray(crop).convert("L")
        dimensions = []
        for size in (width, height):
            quotient, remainder = divmod(size, divable)
            dimensions.append(divable * (quotient + (1 if remainder > 0 else 0)))
        padded = Image.new("L", (dimensions[0], dimensions[1]), 255)
        padded.paste(image, (0, 0, image.size[0], image.size[1]))
        return padded

    def _minmax_size(self, img: Any) -> Any:
        np = self._np
        from PIL import Image

        max_dimensions = self.args.max_dimensions
        ratios = [a / b for a, b in zip(img.size, max_dimensions, strict=False)]
        if any(ratio > 1 for ratio in ratios):
            size = np.array(img.size) // max(ratios)
            img = img.resize(tuple(size.astype(int)), Image.Resampling.BILINEAR)
        min_dimensions = self.args.min_dimensions
        padded_size = [
            max(img_dim, min_dim)
            for img_dim, min_dim in zip(img.size, min_dimensions, strict=False)
        ]
        if padded_size != list(img.size):
            padded = Image.new("L", padded_size, 255)
            bbox = img.getbbox()
            if bbox is not None:
                padded.paste(img, bbox)
            img = padded
        return img

    def _tensor(self, img: Any) -> Any:
        np, torch = self._np, self._torch
        array = np.array(img.convert("RGB"), dtype=np.float32)
        gray = array[..., 0] * 0.299 + array[..., 1] * 0.587 + array[..., 2] * 0.114
        gray = (gray - 0.7931 * 255.0) / (0.1738 * 255.0)
        return torch.from_numpy(gray.astype(np.float32))[None, :, :]

    def _prepare(self, img: Any) -> Any:
        torch = self._torch
        from PIL import Image

        img = self._minmax_size(self._pad(img))
        if self.image_resizer is not None:
            with torch.no_grad():
                input_image = img.convert("RGB").copy()
                ratio, width, height = 1, input_image.size[0], input_image.size[1]
                for _ in range(10):
                    height = int(height * ratio)
                    img = self._pad(
                        self._minmax_size(
                            input_image.resize(
                                (width, height),
                                Image.Resampling.BILINEAR
                                if ratio > 1
                                else Image.Resampling.LANCZOS,
                            )
                        )
                    )
                    tensor = self._tensor(img)[:1].unsqueeze(0).to(self.args.device)
                    width = int(self.image_resizer(tensor).argmax(-1).item() + 1) * 32
                    if width == img.size[0]:
                        break
                    ratio = width / img.size[0]
        else:
            img = self._pad(img.convert("RGB"))
        return self._tensor(img)

    def recognize(self, image: Any, source_text: str = "") -> str:
        torch = self._torch
        tensor = self._prepare(image).unsqueeze(0).to(self.args.device)
        seq_len = decode_cap(source_text, int(self.args.max_seq_len))
        with torch.no_grad():
            encoded = self.model.encoder(tensor)
            start = torch.full(
                (1, 1), self.model.args.bos_token, dtype=torch.long, device=tensor.device
            )
            decoded = self.model.decoder.generate(
                start,
                seq_len,
                eos_token=self.model.args.eos_token,
                context=encoded,
                temperature=self.args.get("temperature", 0.25),
            )
        text = self._tokenizer.decode(decoded[0].tolist(), skip_special_tokens=False)
        detok = (
            "".join(text.split(" "))
            .replace("Ġ", " ")
            .replace("[EOS]", "")
            .replace("[BOS]", "")
            .replace("[PAD]", "")
            .strip()
        )
        return _post_process(detok)

    def __call__(self, image: Any) -> str:
        return self.recognize(image)
