# 流式正文行内数学片段拆分（2026-12-18）

## 背景

`restore_formulas` 原先只要 `looks_like_formula(text)` 命中就把整段替换成 OMML。
pdf2docx 经常把英文叙述和行内数学并成一段（如 `The derivative ∂f/∂x is computed...`），
段落因为夹着 `∂`、`/` 或希腊字母被命中，整段英文都变成数学斜体公式字，正文不可读。

## 改动

`convert_tool/infrastructure/converters/docx_layout_fidelity.py`：

1. 新增 `_has_prose_words()`：识别段落中的叙述性英文词（≥2 字母，排除数学函数名与常见符号词）。
2. 新增 `_inline_math_spans()`：在正文段落里保守定位行内数学片段。
   - 以数学符号、希腊字母、上下标（含 Unicode）、`^`/`_`、运算符为锚点；
   - 只向两侧合并紧邻的纯数学/操作数 token，遇到英文单词或句读立即截断；
   - 片段首尾不能是二目运算符；含 `=` 时两侧都必须有操作数；长度限制 2–80；
   - 过滤 URL、域名、纯数字百分比等非公式内容。
3. `restore_formulas` 对含叙述词的段落：
   - 只把定位到的片段替换为行内 `m:oMath`，周围正文保留为普通 `w:r`，段落 `w:pPr` 不变；
   - 无安全片段时整段保持原样；
   - 含超链接、图片（`w:drawing`）或换行（`w:br`）的段落跳过重建，避免丢非文字节点；
   - 无叙述词的纯公式段落仍按原逻辑整段转 OMML。

## 证据

### 原始 pdf2docx 草稿（`公开-arxiv_math_ph_01.pdf`，14 页）

统计范围包含表格单元格内的全部段落（811 段）：

| 指标 | 改前 | 改后 |
|---|---:|---:|
| `looks_like_formula` 命中段 | 27 | 27 |
| 其中含英文叙述词的段 | 23 | 23 |
| 被整段转成 OMML 的叙述段 | **23（整段变公式字）** | **0**（17 段拆出 26 个行内 `m:oMath`，6 段无可信片段保持原文） |
| 纯公式段整段转 OMML | 4 | 4 条路径不变 |

代表性拆分结果：

- `The derivative ∂f/∂x is computed in section 2.` → 正文保留，只把 `∂f/∂x` 转为行内 OMML；
- `Here we show α² + β² = γ² in prose text.` → 正文保留，只把 `α² + β² = γ²` 转为行内 OMML；
- `We use E = mc^2 and x_i ≥ 1 here.` → 拆出 `E = mc^2`、`x_i ≥ 1` 两个行内 OMML；
- `Section 1 = intro...`、`http://www.example.com/a/b`、`12.5%` → 不转换。

### 单元测试

`tests/test_formula_restore.py` 新增 6 项（文件共 10 项）：

- 英文叙述段只拆行内公式、正文保留为普通文本；
- 一段多个行内片段分别转换；
- 无可信片段的叙述段不整段转 OMML；
- URL/百分比不误判；
- 行内重建保留段落 `w:pPr`（缩进）；
- 含超链接的段落跳过重建。

定向测试：`test_formula_restore.py`、`test_formula_ocr_pass.py`、
`test_fidelity_architecture.py`、`test_page_count_guard.py` 共 **39 passed**；
全量 `pytest --ignore=tests/test_frontend_render.py` **1499 passed**，
`ruff format --check` / `ruff check` / `mypy convert_tool` 全通过。

## 范围与影响

- 本改动只影响流式路径（页数一致或关闭页数守护时）；默认页数守护下数学论文仍因页数漂移回退固定版式，
  因此不改变固定版式回退路径的 `formula_retention.md` 全量指标（该轮当时保留率 1.0、可编辑率 0.1838；后续源签名/基线重建已刷新为 0.7212）。
- 固定版式文本框内的行内数学仍按“宁缺毋滥”原则保留原文，避免固定文本框重排造成公式重叠；
  本次不改变固定版式行为。