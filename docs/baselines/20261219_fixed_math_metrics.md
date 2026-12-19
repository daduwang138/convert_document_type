# 2026-12-19 固定版式数学字体度量与单字符补宽

## 问题

`公开-arxiv_math_pr_01.pdf` 严格对齐长期卡在 0.8564（目标 ≥0.88），剩余失败行绝大多数是纯行宽差（dx/dy 已对齐、`dw` 超 5%），集中在三类：

1. **Times 符号度量失真**：`_measure_font("Times New Roman")` 走 PyMuPDF base14 `tiro`，`≥`、`≤`、`∞` 等 Unicode 符号的 `text_length` 退化成 1 em（实测 `≥` 10pt 返回 10.0pt，真实 Times New Roman 5.49pt），字距/缩放补偿全部按错值计算。
2. **LaTeX 可伸缩括号漏切字体**：`_is_math_symbol` 只覆盖 0x2100–0x22FF/0x27C0–0x2AFF，LMMathExtension 的 `⎫ ⎧ ⎨ ⎬ ⎡ ⎤ ⎢ ⎣ ⎝ ⎠`（U+2300–23FF）仍落 Times New Roman，LibreOffice 回退渲染宽度只有约 3pt（源 6.6–8.9pt），且单字符没有字间空隙，原 `_line_compensation` 直接 `return 0, 0`。
3. **LMMathItalic 单字母行宽偏窄**：`t`、`j`、`i` 等单字符数学斜体行源宽 3.1–3.4pt，Times 渲染仅 2.2pt，偏差 27%–38%，原提前返回导致完全没有补偿。

## 改动

- `convert_tool/infrastructure/converters/pdf_fixed_layout.py`
  - `_measure_font` 对 Times New Roman 优先读取本机 `times.ttf` / `timesbd.ttf`（缺失时退回 base14），`≥` 10pt 度量恢复 5.49pt；
  - `_is_math_symbol` 增加 `0x2300–0x23FF`，LMMathExtension 分段括号统一切到 Cambria Math；
  - `_line_compensation` 对单字符数学符号或 `LMMath*` 字母按「源 bbox 宽 / 目标字体度量」写 `w:w` 水平缩放（0.6–2.0 区间，偏差 >3% 才启用），不再一律提前返回 `(0, 0)`。
- `tests/test_pdf_fixed_layout.py` 新增 4 项回归：扩展花括号切 Cambria Math、LMMath 单字母缩放、单字符数学括号缩放、真实 Times 符号度量。

## 结果

公开 36 份样本 / 31 份可评估（2026-12-19 全量刷新）：

| 口径 | 行位置分 | 严格对齐 | 块 IoU | 块召回 | 顺序 τ | 页匹配 |
|---|---:|---:|---:|---:|---:|---:|
| flow 改造前 | 0.9788 | 0.9745 | 0.8020 | 0.9041 | 0.9921 | 1.0000 |
| flow 改造后 | **0.9800** | **0.9794** | 0.8008 | 0.9032 | 0.9921 | 1.0000 |
| fixed 改造前 | 0.9788 | 0.9733 | 0.8170 | 0.9477 | 0.9926 | 1.0000 |
| fixed 改造后 | **0.9806** | **0.9813** | 0.8135 | 0.9465 | 0.9923 | 1.0000 |

数学样本严格对齐全部越过 0.88：

| 样本 | flow 前 → 后 | fixed 前 → 后 |
|---|---|---|
| `公开-arxiv_math_pr_01` | 0.8564 → **0.8989** | 0.8409 → **0.9353** |
| `公开-arxiv_math_st_01` | 0.8636 → **0.8884** | 0.8839 → **0.9280** |
| `公开-arxiv_math_ap_01` | 0.9147 → **0.9320** | 0.8908 → **0.9284** |
| `公开-arxiv_math_na_01` | 0.9361 → **0.9703** | 0.9317 → **0.9665** |
| `公开-arxiv_math_ph_01` | 0.9551 → 0.9551 | 0.9316 → 0.9316 |
| `公开-arxiv_deepseekmath_01` | 0.9957 → 0.9957 | 0.9959 → 0.9959 |

同步受益的英文论文：`cs_cv_01` flow 0.9843→0.9928 / fixed 0.9858→0.9943，`cs_cv_02`、`cs_lg_01` flow 0.9924→0.9971，`econ_em_01` flow 0.9418→0.9511 / fixed 0.9459→0.9587；无样本回退。

## 验证

- `pytest tests/test_pdf_fixed_layout.py tests/test_fidelity_flow_lines.py -q`：75 passed。
- 定向 `test_docs_consistency.py test_benchmark_dashboard.py test_pdf_fixed_layout.py test_fidelity_flow_lines.py`：86 passed；全量后端测试 **1612 passed in 400.39s**。
- 基线文件 `docs/baselines/layout_iou_flow.*`、`layout_iou_fixed.*` 已更新。