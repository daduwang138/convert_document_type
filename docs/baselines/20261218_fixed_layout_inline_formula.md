# 固定版式正文行内数学片段转 OMML 与源 PDF 拆行防护（2026-12-18）

> 后续轮次已收紧拆行碎片判定（窄行且重叠占比达阈值，正常行尾轻擦不再误跳过行内公式），
> 最新指标见 `docs/baselines/20261218_fixed_layout_overlap_ratio.md`；本文保留为本轮历史基线。

## 背景

上一轮固定版式公式还原只处理「整行纯公式」文本框：源 PDF 数学字体签名匹配 + run `w:position`
基线重建把 5 份数学论文可编辑率从 0.1630 提到 0.7316，但正文句子里的行内数学仍保持普通文本。
固定版式把数学字体映射成 Times New Roman 后，行内片段只能依赖源 PDF 逐字符字体证据，不能靠
DOCX 自身字体或启发式猜；同时源 PDF 的上下标会被拆成同一排互相重叠的多个「行」，
若逐行独立转换会把 `1/2 ∂xx` 拆成 `1` 和 `2∂xx` 两段，转换后丢失分子/分母并挤坏相邻文本框。

## 改动

`convert_tool/infrastructure/converters/docx_layout_fidelity.py`：

1. **连接词边界修复**：`_FIXED_FORMULA_SOURCE_PROSE` 不再用裸 `\b` 匹配 `at/as/so/or` 等短词，
   要求连接词位于空白/行首/括号/标点边界；`e−at`、`e−as` 这类数学表达式不再被误判成英文连接词。
2. **源 PDF 行证据升级为 `(keys, inline_masks)`**：
   - `_pdf_formula_line_evidence()` 一遍扫描同时产出纯公式签名集合与所有含数学字体行的逐字符掩码；
   - 同页按行 bbox 检查：若两行水平重叠 >1pt 且垂直重叠超过较矮行高的 50%，判定为上下标拆行碎片，
     整组跳过行内掩码（`keys` 仍保留原逻辑），防止 `1/2∂xx`、`P_0 v` 这类跨行公式被拆开转换；
   - 跳过长度 >240 或以中文开头的行。
3. **固定版式行内转换**（`restore_formulas_fixed_layout` 的 inline 分支）：
   - 仅在传入 `source_pdf`、段落 `raw_text == text`、长度 ≤240、只含 `w:rPr`/`w:t` 普通文本 run 时尝试；
   - 源 PDF 行文本必须与文本框逐字一致；按 `_inline_math_spans()` 找片段，要求源数学字体字符占比 ≥0.35、
     长度 2..80、无中文、括号平衡、不以右括号开头/左括号结尾、含字母或希腊字母、含数学符号/数字，
     英文叙述连接词按边界过滤，粘连在 `∞`/括号后的非数学字体连接词（如 `∞for`）额外拒绝；
   - 片段 LaTeX 由 `_fixed_span_with_scripts()` 保留 run 的 `w:position` 上下标；OMML 通过
     `latex_to_omml(latex)[0]` 取行内 `m:oMath`；`_rewrite_fixed_paragraph_with_inline_formulas()`
     按字符偏移重建普通 run，深拷贝原 `rPr` 并保持 `w:pPr`，不丢周围正文、空格和基线格式；
   - 无源 PDF 证据或过滤不通过时保持原文本，不猜测行内公式；无 `source_pdf` 的旧调用语义不变。

## 证据

### 公式保留率与 OMML 对象数（`tools.eval_formula_retention`，默认转换 + 页数守护）

5 份 arXiv 数学论文（2534 条公式行，保留率全部 1.0）：

| 样本 | 公式行 | 保留率 | 可编辑率（上轮） | 可编辑率（本轮） | OMML 对象（上轮→本轮） |
|---|---:|---:|---:|---:|---:|
| 公开-arxiv_math_ap_01.pdf | 787 | 1.0 | 0.7789 | **0.7802** | 623→**1202** |
| 公开-arxiv_math_na_01.pdf | 415 | 1.0 | 0.9614 | 0.9614 | 425→510 |
| 公开-arxiv_math_ph_01.pdf | 94 | 1.0 | 0.6596 | 0.6596 | 142→**224** |
| 公开-arxiv_math_pr_01.pdf | 965 | 1.0 | 0.6477 | **0.656** | 677→**1316** |
| 公开-arxiv_math_st_01.pdf | 273 | 1.0 | 0.5678 | 0.5678 | 167→367 |
| **arXiv math 5 份汇总** | **2534** | **1.0000** | **0.7316** | **0.7352** | — |
| **全量 18 份含公式样本** | **3189** | **1.0000** | **0.7212** | **0.7241** | — |

- 整行公式口径只上升 `math_ap`（+1 行）和 `math_pr`（+8 行），仍是少数；行内数学主要体现在
  `m:oMath` 对象数量大幅增加（`math_pr` 677→1316、`math_ph` 142→224、`math_ap` 623→1202），
  因为行内片段不被已有「单个 OMML 覆盖整行签名」的可编辑率统计计入。
- 连接词边界修复单独恢复 `math_pr` 中 `e−at`/`e−as` 相关公式行；`math_ph` 仍保持 62/94 行。
- 全量 18 份其余 16 份数据与上轮一致；完整表见 `docs/baselines/formula_retention.md/.json`。

### 页数与人工视觉核对

- 默认转换（flow）先因页数不一致（`math_ph` 输出 27 页 vs 源 14；`math_pr` 78 vs 40）触发页数守护，
  回退固定版式；最终 `math_ph` **14=14**、`math_pr` **40=40**，与源页 1:1。
- 对固定版式产物（对应诊断副本）再做行内转换时：`math_ph` 转换 69 个文本框段落，
  `math_pr` 转换 485 个文本框段落；二次渲染仍为 14 页 / 40 页。
- 人工渲染对比 `math_ph` 第 1/4/8 页、`math_pr` 第 4/10 页（改前固定版式 vs 行内转换后）：
  - 页数与行位置保持不变，无新增文本框重叠或页面溢出；
  - 曾发现未做拆行防护时 `math_pr` 第 4 页底部 `for ½∂xx` 中分子 `1` 被相邻 OMML 遮挡/丢失，
    加入同排重叠行整组跳过后该行恢复原样；`for 1` + `2∂xx` 所属两个文本框均不再被行内转换；
  - OMML 行内公式使用 Cambria Math 字形，笔画风格与周围 Times 文本略有差异，属于可编辑化的预期代价。

### 版面评测（几何指标 vs 文本块指标）

| 样本 | 行位置分（上轮→本轮） | 严格对齐（上轮→本轮） | 阅读顺序 τ（上轮→本轮） | 块 IoU（上轮→本轮） | 块召回（上轮→本轮） | 页匹配 |
|---|---:|---:|---:|---:|---:|---:|
| 公开-arxiv_math_ph_01.pdf | 0.934→**0.9494** | 0.86→**0.9306** | 0.988→**0.9895** | 0.474→0.485 | 0.766→0.697 | 1.00 |
| 公开-arxiv_math_pr_01.pdf | 0.920→**0.9230** | 0.79→**0.8172** | 0.976→0.9726 | 0.617→0.502 | 0.887→0.673 | 1.00 |

- 几何型指标（行位置分、严格对齐率、页匹配）保持/提升；文本块 IoU 与块召回下降是因为评测器
  重新导出 PDF 后提取公式文本层时，OMML 公式文本与源 PDF 的字符 bigram 匹配失败（例如导出文本
  出现 `()(,)` 一类字形），属于评测口径对 OMML 的惩罚，并非页面内容漂移。
- 因为块指标口径混合，暂不刷新全量 `docs/baselines/layout_iou_flow.md` 汇总；该文件保留为
  「OMML 文本抽取口径」的历史对照，单样本几何指标记录于本文件。

## 测试

`tests/test_formula_restore.py` 17 项：

- `test_restore_formulas_fixed_layout_source_match_rejects_connector_words`：连接词行不整行转
  `m:oMathPara`，返回行内转换 1 且保留 `with xy` 正文；
- `test_restore_formulas_fixed_layout_inline_formula_from_source_pdf`：混合字体源行
  `We have x > 0 here.` 仅在传入源 PDF 后转行内 `m:oMath`，正文 run/段落 `pPr` 保留，无 `oMathPara`；
- `test_restore_formulas_fixed_layout_inline_keeps_baseline_scripts`：行内片段 `x2 > 0`
  的 `w:position=8` 上标重建为 `m:sSup`；
- `test_restore_formulas_fixed_layout_inline_skips_overlapping_pdf_fragments`：上下标拆成同排重叠行时
  整组跳过，避免拆坏公式；
- `test_restore_formulas_fixed_layout_inline_rejects_glued_prose_word`：`∞for` 粘连连接词不转换。

定向回归（`test_formula_restore`、`test_formula_ocr_pass`、`test_page_count_guard`、
`test_fidelity_architecture`、`test_figure_caption_position`）**49 passed**；ruff format/check 与 mypy 通过；
全量 `pytest --ignore=tests/test_frontend_render.py` **1513 passed**（421.62 s）；ruff format/check 与 mypy 通过。

## 边界与未做

- 拆成同排重叠行的公式碎片整组保持原文，不做跨文本框重组；
- 源 PDF 数学字体占比 <0.35、夹带英文叙述/粘连连接词、括号不平衡、超长行不转；
- 复杂多行公式、跨页公式碎片仍依赖流式路径或 OCR 兜底；固定版式不做全量 OMML。