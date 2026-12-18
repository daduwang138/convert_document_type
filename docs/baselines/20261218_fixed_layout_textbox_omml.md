# 固定版式文本框公式转 OMML（2026-12-18）

> 后续更新：源 PDF 数学字体公式签名回查 + `w:position` 基线上下标重建已把 5 份数学论文
> 可编辑率从 0.1630 提升到 **0.7316**，全量 18 份从 0.1838 提升到 **0.7212**；
> 见 `docs/baselines/20261218_fixed_layout_source_baseline_formula.md` 与 `formula_retention.md`。

## 背景

页数一致性守护上线后，公式密集的 PDF 流式输出页数往往多于源 PDF，会回退到固定版式。
固定版式把每一行文字（含公式行）放进独立文本框，原先完全没有 OMML，导致：

- 页数严格 1:1、行位置与视觉版式准确；
- 但 `tools/eval_formula_retention` 测得的公式可编辑率为 **0.0000**（5 份数学论文 2534 条公式行，OMML 对象 0）。

## 改动

`convert_tool/infrastructure/converters/docx_layout_fidelity.py` 新增
`restore_formulas_fixed_layout()`；`converters/page_guard.py` 的固定版式回退在页数核验通过后调用：

1. 只遍历 `w:txbxContent` 内的段落，不触碰正文和表格；
2. 复用 `is_formula_line(text, math_font_ratio)`：固定版式保留源 PDF 的 run 字体，
   从段落 `w:rFonts` 计算 Cambria Math / CMMI / STIX 等数学字体字符占比，捕获
   没有显式数学符号但源 PDF 用数学字体排版的完整公式；
3. 过滤正文段：`_looks_like_prose()` 或包含常见叙述英文词（let/set/since/where/...）、
   文本 > 80 字符时不转换，宁缺毋滥保留原文；
4. 替换段落除 `w:pPr` 外的全部子元素为 `m:oMath`，保留文本框定位/字号/行距；
5. 转换后再次核验页数，若页数变化则重建无 OMML 的固定版式。

## 证据

### 单样本 `公开-arxiv_math_ph_01.pdf`（源 14 页，默认转换）

| 指标 | 固定版式（改前） | 固定版式 + 文本框 OMML | 说明 |
|---|---:|---:|---|
| 输出页数 | 14 | 14 | 与源一致 |
| 公式可编辑行 | 0 / 94 | **62 / 94（0.6596）** | OMML 对象 142 |
| 公式保留率 | 1.0 | 1.0 | DOCX 文本/OMML 均保留 |
| 行位置分 | 0.9342 | **0.9502** | 上升 |
| 严格对齐 | 0.8616 | **0.9329** | 上升 |
| 阅读顺序 τ | 0.9878 | **0.9907** | 上升 |
| 块 IoU | 0.4736 | **0.4846** | 上升 |
| 块召回 | 0.7658 | 0.6967 | 导回 PDF 的 OMML 字形提取与原文 bigram 口径差异；DOCX 层公式保留率仍 1.0 |

人工渲染核对第 3、9、11 页：与未转换的固定版式基线相比，页面元素位置一致，
复杂分式/求和等仍沿用固定版式碎片位置；未出现新增错位或内容丢失。
（固定版式基线本身存在的多行公式文本框重叠问题属于历史局限，本次未放大。）

### 5 份 arXiv 数学论文（默认转换，页数守护回退固定版式）

| 样本 | 公式行 | 保留率 | 可编辑率 | OMML 对象 |
|---|---:|---:|---:|---:|
| 公开-arxiv_math_ap_01.pdf | 787 | 1.0 | 0.1004 | 58 |
| 公开-arxiv_math_na_01.pdf | 415 | 1.0 | 0.1904 | 30 |
| 公开-arxiv_math_ph_01.pdf | 94 | 1.0 | **0.6596** | 142 |
| 公开-arxiv_math_pr_01.pdf | 965 | 1.0 | 0.1523 | 141 |
| 公开-arxiv_math_st_01.pdf | 273 | 1.0 | 0.1685 | 48 |
| **汇总** | **2534** | **1.0000** | **0.1630** | — |

相对页数守护后“固定版式 0 可编辑”，5 份数学论文可编辑率从 **0.0000 → 0.1630**；
其中 `math_ph` 达到 **0.6596**，接近历史纯流式基线水平（0.6275～0.7360），
且页数与源 PDF 严格一致。

## 未采用的高风险方案

- **固定版式全量 OMML 转换**：按 `looks_like_formula` 对文本框全转会导致混合正文段变成公式字、
  复杂公式撑破文本框，历史实测块召回下降明显，本次只做安全子集。
- **按源 PDF 公式行签名匹配全量转换**（实验：`math_ap` 额外转换 595 个文本框，可编辑率可到
  0.81）：但复杂公式在固定文本框内被 `to_latex`/OMML 重排后发生上下标/分式重叠，视觉明显变差，
  已放弃；保持固定版式视觉优先、宁缺毋滥。

## 测试

- `tests/test_formula_restore.py` 新增 3 项：固定版式仅转换安全文本框公式、保留 `pPr`、
  正文段落不参与、长混合叙述跳过、数学字体占比识别（文件共 4 项）。
- 定向 `pytest tests/test_formula_restore.py tests/test_page_count_guard.py`：**13 passed**。
- `tools/eval_real_fidelity.py` 的 `docx_text()` 原先只提取 `w:t`，漏掉 OMML 的 `m:t`，
  导致被测样本 `利用正射影像立体像对的无人机测图系统.pdf` 中 `∆` 从 6→5 被误判丢失；
  已改为同时提取 `(w|m):t` 并补 1 条单测。全量单测 **1501 passed / 2 skipped** 后，
  修复该评测口径并复跑相关 7 个测试文件：**82 passed**（含真实保真门禁 4 项、固定版式、页数守护、
  流式锁行、OCR 公式与文档一致性）。
- `tools/eval_formula_retention --only arxiv_math` 重新落盘到
  `storage/tmp_formula_math_v3.json/md`；全量 18 份刷新到 `docs/baselines/formula_retention.json/.md`；
  5 份数学论文汇总见上表。