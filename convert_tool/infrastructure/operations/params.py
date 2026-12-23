"""操作参数解析助手与类型化参数值对象（from_mapping 在边界一次性解析校验）。"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.domain.value_objects import OperationType

_INT_TEXT = re.compile(r"[+-]?[0-9]+")


def _reject_json_constant(value: str) -> None:
    """标准 JSON 不允许 NaN/Infinity，避免它们进入整数转换或业务计算。"""
    raise ValueError(f"不支持非有限数值 {value}")


def _strict_int_text(raw: str, name: str) -> int:
    text = raw.strip()
    if not _INT_TEXT.fullmatch(text):
        raise InvalidOperationInputError(f"{name} 必须是整数，收到 {raw!r}")
    try:
        return int(text)
    except ValueError as error:
        # 超长数字串等触发 int() 限制时也归为输入错误。
        raise InvalidOperationInputError(f"{name} 必须是整数，收到 {raw!r}") from error


def _json_int(value: object, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须是整数")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if _INT_TEXT.fullmatch(text):
            try:
                return int(text)
            except ValueError as error:
                raise ValueError(f"{field} 必须是整数") from error
    raise ValueError(f"{field} 必须是整数")


def _param(params: Mapping[str, str], name: str, default: str) -> str:
    value = params.get(name)
    if value is None or value == "":
        return default
    return str(value).strip() or default


def _int_param(params: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = _param(params, name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise InvalidOperationInputError(f"{name} 必须是整数，收到 {raw!r}") from error
    if not low <= value <= high:
        raise InvalidOperationInputError(f"{name} 必须在 {low}–{high} 之间，收到 {value}")
    return value


def _page_number(token: str, expression: str) -> int:
    try:
        return int(token.strip())
    except ValueError as error:
        raise InvalidOperationInputError(f"页码表达式格式错误：{expression!r}") from error


def validate_page_expression(expression: str) -> None:
    """只校验页码表达式语法；具体页码范围在拿到文档页数后再检查。"""
    if not expression.strip():
        raise InvalidOperationInputError("需要 pages 参数，例如 1-3,5")
    has_item = False
    for chunk in expression.split(","):
        item = chunk.strip()
        if not item:
            continue
        has_item = True
        if "-" in item:
            left, _, right = item.partition("-")
            if left.strip():
                _page_number(left, expression)
            if right.strip():
                _page_number(right, expression)
        else:
            _page_number(item, expression)
    if not has_item:
        raise InvalidOperationInputError("pages 未选中任何页面")


def parse_page_selection(expression: str, total: int) -> list[int]:
    """解析 1-based 页码表达式（如 1-3,5 / 2- / -3），返回 0-based 有序去重列表。"""
    validate_page_expression(expression)
    if total <= 0:
        raise InvalidOperationInputError("PDF 中没有可编辑的页面")
    selected: list[int] = []
    for chunk in expression.split(","):
        item = chunk.strip()
        if not item:
            continue
        if "-" in item:
            left, _, right = item.partition("-")
            start = _page_number(left, expression) if left.strip() else 1
            end = _page_number(right, expression) if right.strip() else total
        else:
            start = end = _page_number(item, expression)
        if start < 1 or end > total or start > end:
            raise InvalidOperationInputError(f"页码 {item} 超出范围 1-{total} 或起止颠倒")
        selected.extend(range(start - 1, end))
    if not selected:
        raise InvalidOperationInputError("pages 未选中任何页面")
    deduped: list[int] = []
    for index in selected:
        if index not in deduped:
            deduped.append(index)
    return deduped


# 兼容既有调用方与测试的旧私有名。
_parse_page_selection = parse_page_selection


@dataclass(frozen=True)
class OptimizeParams:
    """pdf_optimize 的类型化参数：入口一次性解析校验，内部助手只读字段。

    D2 参数类型化试点：字符串参数袋在边界处转为冻结值对象，
    其余操作家族后续按同一模式渐进迁移。
    """

    mode: str = "basic"
    level: str = "medium"
    threshold: int = 180

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> OptimizeParams:
        mode = _param(params, "mode", "basic")
        if mode not in ("basic", "strong", "pdfa", "enhance"):
            raise InvalidOperationInputError("mode 只能是 basic / strong / pdfa / enhance")
        level = _param(params, "level", "medium")
        if level not in ("low", "medium", "high"):
            raise InvalidOperationInputError("level 只能是 low / medium / high")
        threshold = _int_param(params, "threshold", 180, 0, 255)
        return cls(mode=mode, level=level, threshold=threshold)


@dataclass(frozen=True)
class PasswordParams:
    """pdf_password 的类型化参数。action 在边界校验；
    加密/解密各自的必填字段仍由 encrypt_pdf / decrypt_pdf 把关。"""

    action: str = "encrypt"
    user_pw: str = ""
    owner_pw: str = ""
    password: str = ""

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> PasswordParams:
        action = _param(params, "action", "encrypt")
        if action not in ("encrypt", "decrypt"):
            raise InvalidOperationInputError("action 只能是 encrypt / decrypt")
        return cls(
            action=action,
            user_pw=params.get("user_pw") or "",
            owner_pw=params.get("owner_pw") or "",
            password=params.get("password") or "",
        )


@dataclass(frozen=True)
class FormParams:
    """fill_pdf_form 的类型化参数：fields JSON 在边界一次性解析为字符串字典。"""

    fields: dict[str, str]

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> FormParams:
        raw = params.get("fields") or ""
        if not raw.strip():
            raise InvalidOperationInputError("填写表单需要 fields 参数（JSON 对象）")
        try:
            parsed = json.loads(raw, parse_constant=_reject_json_constant)
        except ValueError as error:
            raise InvalidOperationInputError(f"fields 不是合法 JSON: {error}") from error
        if not isinstance(parsed, dict):
            raise InvalidOperationInputError("fields 必须是 JSON 对象（字段名 → 值）")
        return cls(fields={str(key): str(value) for key, value in parsed.items()})


@dataclass(frozen=True)
class EditTextParams:
    """pdf_edit_text 的类型化参数：replacements JSON 在边界一次性解析为替换对。

    形如 `[{"old": "张三", "new": "李四"}, ...]`。old 必填非空，new 允许空字符串
    （等价于仅删除）。一次操作可携带多组替换对。
    """

    replacements: tuple[tuple[str, str], ...]

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> EditTextParams:
        raw = params.get("replacements") or ""
        if not raw.strip():
            raise InvalidOperationInputError("文本替换需要 replacements 参数（JSON 数组）")
        return cls(replacements=_parse_replacements(raw))


@dataclass(frozen=True)
class EditContentParams:
    """pdf_edit_content 的类型化参数（块级编辑：改字 / 删字 / 换图 / 贴图 / 批注）。

    与 `pdf_edit_text` 的区别：一次可以选不同 `action`，文字编辑能按「缩字号」或
    「允许溢出」两种策略处理长文本，图片与批注走同一套坐标参数。参数全部是表单字符串，
    在边界一次性解析与校验，实现层不再碰原始字符串。
    """

    action: str = "update_text"
    replacements: tuple[tuple[str, str], ...] = ()
    text: str = ""
    fit: str = "shrink"  # shrink | overflow | keep
    page: int | None = None  # 1-based；None = 全部页（文字）/ 第 1 页（图片、批注）
    rect: tuple[float, float, float, float] | None = None
    x: float | None = None
    y: float | None = None
    width: float | None = None
    anchor: str = "top-left"
    style: str = "highlight"
    content: str = ""
    opacity: float = 1.0
    field_name: str = ""
    field_value: str = ""
    field_type: str = "text"

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> EditContentParams:
        action = _param(params, "action", "update_text")
        if action not in (
            "update_text",
            "delete_text",
            "replace_image",
            "insert_image",
            "signature",
            "annotate",
            "flatten_annotations",
            "add_form_field",
            "update_form_field",
        ):
            raise InvalidOperationInputError(
                "action 只能是 update_text / delete_text / replace_image / insert_image / signature / annotate / flatten_annotations / add_form_field / update_form_field"
            )
        fit = _param(params, "fit", "shrink")
        if fit not in ("shrink", "overflow", "keep"):
            raise InvalidOperationInputError("fit 只能是 shrink / overflow / keep")
        anchor = _param(params, "anchor", "top-left")
        if action == "signature" and not params.get("anchor"):
            anchor = "bottom-center"
        if anchor not in ("top-left", "center", "top-center", "bottom-center"):
            raise InvalidOperationInputError(
                "anchor 只能是 top-left / center / top-center / bottom-center"
            )
        style = _param(params, "style", "highlight")
        if style not in (
            "highlight",
            "underline",
            "strikeout",
            "note",
            "freetext",
            "rect",
            "circle",
            "line",
        ):
            raise InvalidOperationInputError(
                "style 只能是 highlight / underline / strikeout / note / freetext / rect / circle / line"
            )
        field_type = _param(params, "field_type", "text")
        if field_type not in ("text", "checkbox"):
            raise InvalidOperationInputError("field_type 只能是 text / checkbox")
        return cls(
            action=action,
            replacements=_parse_replacements(params.get("replacements") or ""),
            text=params.get("text") or "",
            fit=fit,
            page=_optional_int(params.get("page"), "page", 1, 100000),
            rect=_parse_rect(params.get("rect") or ""),
            x=_optional_float(params.get("x"), "x"),
            y=_optional_float(params.get("y"), "y"),
            width=_optional_float(params.get("width"), "width"),
            anchor=anchor,
            style=style,
            content=params.get("content") or "",
            opacity=_optional_float(params.get("opacity"), "opacity", 0.2, 1.0) or 1.0,
            field_name=params.get("field_name") or "",
            field_value=params.get("field_value") or "",
            field_type=field_type,
        )


def _parse_replacements(raw: str) -> tuple[tuple[str, str], ...]:
    if not raw.strip():
        return ()
    try:
        parsed = json.loads(raw, parse_constant=_reject_json_constant)
    except ValueError as error:
        raise InvalidOperationInputError(f"replacements 不是合法 JSON: {error}") from error
    if not isinstance(parsed, list) or not parsed:
        raise InvalidOperationInputError("replacements 必须是非空 JSON 数组")
    pairs: list[tuple[str, str]] = []
    for item in parsed:
        if not isinstance(item, dict):
            raise InvalidOperationInputError("replacements 的每项必须是 {old, new} 对象")
        old = str(item.get("old", ""))
        if not old:
            raise InvalidOperationInputError("replacements 的每项 old 不能为空")
        pairs.append((old, str(item.get("new", ""))))
    return tuple(pairs)


def _parse_rect(raw: str) -> tuple[float, float, float, float] | None:
    if not raw.strip():
        return None
    try:
        values = [float(part) for part in raw.replace("，", ",").split(",")]
    except ValueError as error:
        raise InvalidOperationInputError(f"rect 不是合法坐标（x0,y0,x1,y1）: {error}") from error
    if len(values) != 4:
        raise InvalidOperationInputError("rect 需要 4 个数字（x0,y0,x1,y1）")
    if not all(math.isfinite(value) for value in values):
        raise InvalidOperationInputError("rect 坐标必须是有限数字（不能为 NaN 或 Infinity）")
    x0, y0, x1, y1 = values
    if x1 <= x0 or y1 <= y0:
        raise InvalidOperationInputError("rect 要求 x1 > x0 且 y1 > y0")
    return (x0, y0, x1, y1)


def _optional_int(raw: str | None, name: str, low: int, high: int) -> int | None:
    if raw is None or not raw.strip():
        return None
    value = _strict_int_text(raw, name)
    if not low <= value <= high:
        raise InvalidOperationInputError(f"{name} 超出范围 {low}-{high}")
    return value


def _optional_float(
    raw: str | None, name: str, low: float = 0.0, high: float = 100000.0
) -> float | None:
    if raw is None or not raw.strip():
        return None
    try:
        value = float(raw)
    except ValueError as error:
        raise InvalidOperationInputError(f"{name} 必须是数字: {error}") from error
    if not math.isfinite(value) or not low <= value <= high:
        raise InvalidOperationInputError(f"{name} 超出范围 {low}-{high}")
    return value


@dataclass(frozen=True)
class CleanupParams:
    """content_cleanup 的类型化参数。mode 在边界校验；
    text/types/min_pages 由各助手按需读取（types 的领域解析仍在 sensitive 模块）。"""

    mode: str = "watermark"
    text: str = ""
    types: str = ""
    min_pages: int | None = None

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> CleanupParams:
        mode = _param(params, "mode", "watermark")
        if mode not in ("watermark", "text", "sensitive"):
            raise InvalidOperationInputError("mode 只能是 watermark / text / sensitive")
        return cls(
            mode=mode,
            text=params.get("text") or "",
            types=params.get("types") or "",
            min_pages=(
                _int_param(params, "min_pages", 2, 2, 100) if params.get("min_pages") else None
            ),
        )


@dataclass(frozen=True)
class PageNumberParams:
    """add_page_numbers 的类型化参数。"""

    position: str = "bottom"
    start: int = 1

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> PageNumberParams:
        position = _param(params, "position", "bottom")
        if position not in ("bottom", "top"):
            raise InvalidOperationInputError("position 只能是 bottom 或 top")
        return cls(position=position, start=_int_param(params, "start", 1, 0, 99999))


@dataclass(frozen=True)
class RotateParams:
    """rotate_pdf 的类型化参数：angle 为 90 的倍数。"""

    angle: int = 90

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> RotateParams:
        angle = _int_param(params, "angle", 90, 1, 359)
        if angle % 90 != 0:
            raise InvalidOperationInputError("angle 必须是 90 的倍数")
        return cls(angle=angle)


@dataclass(frozen=True)
class CropParams:
    """crop_pdf 的类型化参数：四边裁掉百分比（0-40）。"""

    left: int = 0
    right: int = 0
    top: int = 0
    bottom: int = 0

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> CropParams:
        return cls(
            left=_int_param(params, "left", 0, 0, 40),
            right=_int_param(params, "right", 0, 0, 40),
            top=_int_param(params, "top", 0, 0, 40),
            bottom=_int_param(params, "bottom", 0, 0, 40),
        )


@dataclass(frozen=True)
class WatermarkParams:
    """add_watermark 的类型化参数：text 必需，opacity 为透明度百分比。"""

    text: str = ""
    opacity: int = 15

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> WatermarkParams:
        text = _param(params, "text", "")
        if not text:
            raise InvalidOperationInputError("water mark 需要 text 参数")
        return cls(text=text, opacity=_int_param(params, "opacity", 15, 1, 100))


PAGE_EDIT_ACTIONS = (
    "delete",
    "extract",
    "reorder",
    "insert_blank",
    "remove_blank",
    "nup",
    "poster",
    "deskew",
    "toc",
)
MANAGE_PAGES_ACTIONS = ("merge", *PAGE_EDIT_ACTIONS)


@dataclass(frozen=True)
class PageEditParams:
    """edit_pages 的类型化参数：action=delete|extract|reorder|insert_blank|remove_blank|nup|toc。

    merge 由 manage_pages 先行分流。pages 用于删除/提取/重排/插页位置；
    count 为插页数量；per_sheet 为 N-up 每张页数；toc 为书签 JSON。
    """

    action: str = ""
    pages: str = ""
    count: int = 1
    per_sheet: int = 2
    rows: int = 2
    cols: int = 2
    overlap_mm: int = 0
    toc: tuple[tuple[int, str, int], ...] = ()

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> PageEditParams:
        action = _param(params, "action", "")
        if action not in PAGE_EDIT_ACTIONS:
            raise InvalidOperationInputError(f"action 只能是 {' / '.join(PAGE_EDIT_ACTIONS)}")
        return cls(
            action=action,
            pages=_param(params, "pages", ""),
            count=_int_param(params, "count", 1, 1, 50),
            per_sheet=_int_param(params, "per_sheet", 2, 2, 9),
            rows=_int_param(params, "rows", 2, 1, 10),
            cols=_int_param(params, "cols", 2, 1, 10),
            overlap_mm=_int_param(params, "overlap_mm", 0, 0, 20),
            toc=_parse_toc(params.get("toc") or ""),
        )


def _parse_toc(raw: str) -> tuple[tuple[int, str, int], ...]:
    """解析书签 JSON：`[{"title": "第一章", "page": 1, "level": 1}, ...]`。"""
    if not raw.strip():
        return ()
    try:
        parsed = json.loads(raw, parse_constant=_reject_json_constant)
    except ValueError as error:
        raise InvalidOperationInputError(f"toc 不是合法 JSON: {error}") from error
    if not isinstance(parsed, list) or not parsed:
        raise InvalidOperationInputError("toc 必须是非空 JSON 数组")
    entries: list[tuple[int, str, int]] = []
    for item in parsed:
        if not isinstance(item, dict):
            raise InvalidOperationInputError("toc 的每项必须是 {title, page, level} 对象")
        title = str(item.get("title", "")).strip()
        if not title:
            raise InvalidOperationInputError("toc 的每项 title 不能为空")
        try:
            page = _json_int(item.get("page", 0), "page")
            level = _json_int(item.get("level", 1), "level")
        except (TypeError, ValueError, OverflowError) as error:
            raise InvalidOperationInputError("toc 的 page/level 必须是整数") from error
        if page < 1:
            raise InvalidOperationInputError("toc 的 page 从 1 开始")
        if level < 1 or level > 3:
            raise InvalidOperationInputError("toc 的 level 只能是 1-3")
        entries.append((level, title, page))
    return tuple(entries)


@dataclass(frozen=True)
class CompareParams:
    """pdf_compare 的类型化参数：mode=diff|score，context_lines/dpi 分别供两种模式使用。"""

    mode: str = "diff"
    context_lines: int = 3
    dpi: int = 1

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> CompareParams:
        mode = _param(params, "mode", "diff")
        if mode not in ("diff", "score"):
            raise InvalidOperationInputError("mode 只能是 diff / score")
        return cls(
            mode=mode,
            context_lines=_int_param(params, "context_lines", 3, 0, 20),
            dpi=_int_param(params, "dpi", 1, 1, 3),
        )


@dataclass(frozen=True)
class ClassifyParams:
    """classify_archive 的类型化参数：min_fields=判定阈值。"""

    min_fields: int = 2

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> ClassifyParams:
        return cls(min_fields=_int_param(params, "min_fields", 2, 1, 10))


@dataclass(frozen=True)
class MergeDocumentsParams:
    """merge_documents 的类型化参数：bookmark=on|off。"""

    bookmark: str = "on"

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> MergeDocumentsParams:
        bookmark = _param(params, "bookmark", "on").lower()
        if bookmark not in ("on", "off"):
            raise InvalidOperationInputError("bookmark 只能是 on / off")
        return cls(bookmark=bookmark)


@dataclass(frozen=True)
class MergeImagesParams:
    """merge_documents_images 的类型化参数：format/dpi/quality。"""

    format: str = "png"
    dpi: int = 150
    quality: int = 88

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> MergeImagesParams:
        image_format = _param(params, "format", "png").lower()
        if image_format == "jpeg":
            image_format = "jpg"
        if image_format not in ("png", "jpg"):
            raise InvalidOperationInputError("format 只能是 png / jpg")
        return cls(
            format=image_format,
            dpi=_int_param(params, "dpi", 150, 72, 600),
            quality=_int_param(params, "quality", 88, 30, 100),
        )


@dataclass(frozen=True)
class CollageParams:
    """image_collage 的类型化参数：direction/columns/gap/background/max_width。"""

    direction: str = "grid"
    columns: int | None = None
    gap: int = 12
    background: str = "#ffffff"
    max_width: int = 4000

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> CollageParams:
        direction = _param(params, "direction", "grid").lower()
        if direction not in ("grid", "vertical", "horizontal"):
            raise InvalidOperationInputError("direction 只能是 grid / vertical / horizontal")
        columns_raw = params.get("columns")
        columns = _int_param(params, "columns", 0, 1, 20) if columns_raw not in (None, "") else None
        gap = _int_param(params, "gap", 12, 0, 200)
        background = _param(params, "background", "#ffffff").lower()
        if background not in ("white", "black") and not (
            background.startswith("#")
            and len(background) in (4, 7)
            and all(char in "0123456789abcdef" for char in background[1:])
        ):
            raise InvalidOperationInputError("background 只能是 white / black 或 #rgb / #rrggbb")
        return cls(
            direction=direction,
            columns=columns,
            gap=gap,
            background=background,
            max_width=_int_param(params, "max_width", 4000, 200, 20000),
        )


def validate_operation_params(
    operation: OperationType, params: Mapping[str, str] | None = None
) -> dict[str, str]:
    """提交时校验操作参数静态合法性（不依赖输入文件）；非法立即抛业务错误。

    需要文档页数/内容才能判断的条件（页码范围、密码是否正确等）仍留在执行期。
    """
    values = dict(params or {})
    if operation in (
        OperationType.SPLIT_PDF,
        OperationType.IMAGES_TO_PDF,
        OperationType.MERGE_WORD,
        OperationType.MERGE_PRESENTATION,
        OperationType.PDF_OUTLINE,
        OperationType.INVOICE_LEDGER,
    ):
        return values
    if operation is OperationType.MANAGE_PAGES:
        action = _param(values, "action", "merge")
        if action not in MANAGE_PAGES_ACTIONS:
            raise InvalidOperationInputError(f"action 只能是 {' / '.join(MANAGE_PAGES_ACTIONS)}")
        if action == "merge":
            return values
        page_opts = PageEditParams.from_mapping(values)
        if action in ("delete", "extract", "reorder", "insert_blank") or (
            action == "deskew" and page_opts.pages.strip()
        ):
            validate_page_expression(page_opts.pages)
        return values
    if operation is OperationType.ROTATE_PDF:
        RotateParams.from_mapping(values)
    elif operation is OperationType.CROP_PDF:
        CropParams.from_mapping(values)
    elif operation is OperationType.ADD_PAGE_NUMBERS:
        PageNumberParams.from_mapping(values)
    elif operation is OperationType.ADD_WATERMARK:
        WatermarkParams.from_mapping(values)
    elif operation is OperationType.MERGE_DOCUMENTS:
        MergeDocumentsParams.from_mapping(values)
    elif operation is OperationType.MERGE_DOCUMENTS_IMAGES:
        MergeImagesParams.from_mapping(values)
    elif operation is OperationType.IMAGE_COLLAGE:
        CollageParams.from_mapping(values)
    elif operation is OperationType.PDF_OPTIMIZE:
        OptimizeParams.from_mapping(values)
    elif operation is OperationType.PDF_PASSWORD:
        password_opts = PasswordParams.from_mapping(values)
        if password_opts.action == "encrypt" and not password_opts.user_pw:
            raise InvalidOperationInputError("加密需要 user_pw 参数")
        if password_opts.action == "decrypt" and not password_opts.password:
            raise InvalidOperationInputError("解锁需要 password 参数")
    elif operation is OperationType.CONTENT_CLEANUP:
        CleanupParams.from_mapping(values)
    elif operation is OperationType.FILL_PDF_FORM:
        FormParams.from_mapping(values)
    elif operation is OperationType.PDF_EDIT_TEXT:
        EditTextParams.from_mapping(values)
    elif operation is OperationType.PDF_EDIT_CONTENT:
        content_opts = EditContentParams.from_mapping(values)
        if content_opts.action in ("update_text", "delete_text") and not content_opts.replacements:
            raise InvalidOperationInputError(
                '改字/删字需要 replacements 参数（JSON 数组，形如 [{"old": "张三", "new": "李四"}]）'
            )
    elif operation is OperationType.PDF_COMPARE:
        CompareParams.from_mapping(values)
    elif operation is OperationType.PDF_ANNOTATIONS:
        pages = (values.get("pages") or "").strip()
        if pages:
            validate_page_expression(pages)
    elif operation is OperationType.EXTRACT_FIELDS:
        from .extraction import parse_template

        try:
            parse_template(values.get("template") or "")
        except ValueError as error:
            raise InvalidOperationInputError(str(error)) from error
    elif operation is OperationType.CLASSIFY_ARCHIVE:
        ClassifyParams.from_mapping(values)
    else:  # pragma: no cover - OperationType 穷举，新增类型时触发测试提醒
        raise InvalidOperationInputError(f"尚未接入参数校验的操作: {operation.value}")
    return values
