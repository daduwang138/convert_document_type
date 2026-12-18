# 固定版式源 PDF 公式签名匹配与基线上下标重建（2026-12-18）

> 后续轮次已在此之上增加固定版式行内数学片段与源 PDF 拆行防护，最新指标与完整说明见
> `docs/baselines/20261218_fixed_layout_inline_formula.md`；本文保留为本轮历史基线。

## 背景

页数守护回退固定版式后，上一轮 `restore_formulas_fixed_layout` 只依靠 DOCX 段落
`w:rFonts` 的数学字体字符占比识别公式。但 `pdf_font_map.map_font()` 为保持行宽，
会把 LMMath / CMMI / CMSY 等映射成 Times New Roman；结果 DOCX 内数学字体占比接近 0，
只有显式 `^_`/`/`/符号密集等少数行能转 OMML，5 份数学论文可编辑率仅 0.1630。

同时，`pdf_fixed_layout._span_position` 已经按源 PDF 基线偏移把上下标写进 run 的
`w:position`（单位 half-points），但原实现读取 `Paragraph.text` 时把该信息拍平，
`to_latex()` 只能靠纯文本启发式猜上下标，公式结构丢失。

## 改动

`convert_tool/infrastructure/converters/docx_layout_fidelity.py`：

1. **源 PDF 公式签名回查**（`_pdf_formula_line_keys()`）
   - 用 PyMuPDF 遍历源 PDF 文本行，按 `math_font_ratio(spans)` + `is_formula_line()` 找公式行；
   - 只收集纯公式行：长度 ≤80、ASCII 签名 ≥4 位、`_looks_like_prose()` 不命中、
     不含 `_FIXED_FORMULA_PROSE` 及新增 `_FIXED_FORMULA_SOURCE_PROSE` 的 and/for/with/from 等连接词；
   - 以去空白全文作为 key（逐字一致才匹配），`restore_formulas_fixed_layout(..., source_pdf=...)`
     对文本框段落先走 DOCX 自身线索，再查源签名集合；
   - `page_guard._fallback_fixed()` 调用时传入 `source_pdf`。
2. **基线上下标重建**（`_fixed_paragraph_with_scripts()` / `_run_script_kind()`）
   - 读取 run 的 `w:position`（≥2 半磅=上标，≤-2=下标）与 `w:vertAlign` 兜底；
   - 合并相邻同类脚本 run，生成 LaTeX `^{...}` / `_{...}`；仅当脚本紧跟在字母/数字/希腊字母/
     右括号/竖线之后才挂结构，空格或运算符（如 `= 1` 中抬高的分子数字）保持普通文本；
   - 仍只替换文本框段落除 `w:pPr` 外的子元素，保留文本框定位与行距；页数变化时仍由
     `page_guard` 回退无 OMML 的固定版式。

## 证据

### 公式保留率（`tools.eval_formula_retention`，默认转换 + 页数守护）

| 样本 | 公式行 | 保留率 | 可编辑率（改前） | 可编辑率（改后） | OMML 对象 |
|---|---:|---:|---:|---:|---:|
| 公开-arxiv_math_ap_01.pdf | 787 | 1.0 | 0.1004 | **0.7789** | 623 |
| 公开-arxiv_math_na_01.pdf | 415 | 1.0 | 0.1904 | **0.9614** | 425 |
| 公开-arxiv_math_ph_01.pdf | 94 | 1.0 | 0.6596 | 0.6596 | 142 |
| 公开-arxiv_math_pr_01.pdf | 965 | 1.0 | 0.1523 | **0.6477** | 677 |
| 公开-arxiv_math_st_01.pdf | 273 | 1.0 | 0.1685 | **0.5678** | 167 |
| **arXiv math 5 份汇总** | **2534** | **1.0000** | **0.1630** | **0.7316** | — |
| **全量 18 份含公式样本** | **3189** | **1.0000** | **0.1838** | **0.7212** | — |

其他明显提升样本：`cs_cl_01` 0.5→**0.9286**、`cs_cl_02` 0→**1.0**、
`cs_cv_01` 0.0256→**0.8974**、`cs_cv_02` 0.3333→**1.0**、
`cs_lg_01` 0.3333→**1.0**、`cs_lg_02` 0.0935→**0.5612**、
`econ_em_01` 0.3504→**0.7033**、`deepseekmath_01` 0.7778→**0.8889**、
`gpt4_01` 0→**0.6667**、`zephyr_01` 0.5→**1.0**。
完整逐样本表见 `docs/baselines/formula_retention.md/.json`。

### 页数与视觉核对

- 4 页 `math_pr` 切片固定版式改后：可编辑率 **0.6486**（源签名 + 基线重建验证态），
  页数 4=4；完整 40 页默认转换页数仍 40=40（`math_ap` 52=52、`math_na` 37=37、
  `math_ph` 14=14、`math_st` 20=20）。
- 人工渲染对比 `math_pr` 前 4 页（改前无 OMML 固定版式 vs 改后）：
  页面内容位置基本一致，公式上下标结构更接近原式（如 `e^{−λ|x|}`、`∂_t U^η`），
  未出现新增的文本框重叠或页面溢出。

## 边界与未采用方案

- 仍不做固定版式全量 OMML：含连接词/叙述词的混排行、超长行、复杂多行公式碎片保留原文。
- 源签名匹配只在全文去空白后逐字一致时触发；不能仅凭相同公式碎片跨段落复用，
  也不放宽到正文句子里的行内数学。
- 页数核验仍守门：固定版式转 OMML 后若渲染页数变化，自动重建无 OMML 固定版式。

## 测试

`tests/test_formula_restore.py` 新增 3 项（文件共 13 项）：

- `test_restore_formulas_fixed_layout_rebuilds_baseline_scripts`：上标 `w:position=8`、
  下标 `-4` 重建为 `m:sSup`/`m:sSub`，`=` 后抬高的数字不被误挂为上标，`pPr` 行距保留；
- `test_restore_formulas_fixed_layout_matches_source_pdf_formula_signature`：源 PDF 用
  Symbol 字体写 `t > 0, xy`，固定版式 Times 文本自身无法识别，传入 `source_pdf` 后转 OMML；
- `test_restore_formulas_fixed_layout_source_match_rejects_connector_words`：源行含 `with`
  时源签名集合拒绝匹配。

定向回归：`tests/test_formula_restore.py tests/test_formula_ocr_pass.py tests/test_omml.py
tests/test_page_count_guard.py tests/test_fidelity_architecture.py tests/test_docs_consistency.py`
共 **65 passed**；全量 `pytest --ignore=tests/test_frontend_render.py` **1509 passed**（394.44 s）；
ruff format/check 与 mypy 通过。