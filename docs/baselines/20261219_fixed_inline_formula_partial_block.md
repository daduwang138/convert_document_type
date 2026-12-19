# 固定版式行内公式局部遮挡与逗号前缀片段（2026-12-19）

## 背景

固定版式 PDF→Word 的行内 OMML 证据由 `_pdf_formula_line_evidence()` 生成：源 PDF 同一排的上下标会拆成多条 bbox 重叠的文本行，为避免把公式碎片单独转 OMML 丢掉分子/分母，原实现一旦判定整组重叠就把所有参与行从 `inline_masks` 中剔除。

实测 `公开-arxiv_math_st_01.pdf` 发现两类可无损修复的漏转：

1. **长正文行被极小碎片整行误伤**：第 9 页 `R/n for t ≤1. Multiplication by c−1`（bbox 宽 179.4 pt）只与独立的上下标碎片 `n`（bbox 宽 5.1 pt）重叠 5.1 pt，整条正文行退出行内转换；实际只需跳过被遮挡的 `c−1` span，`R/n` 与 `t ≤1` 可安全转 OMML。
2. **花括号片段被 token 切分截断**：`bounds at scale min{1, (R/n + 1/(nδ2))1/2} under...` 中 `min{1,` 被当作纯文本项、随后逗号隔断，只切出 `(R/n + 1/(nδ2))1/2}`，末尾孤立 `}` 使括号栈不平衡而被 `_fixed_inline_fragment_ok` 拒绝。允许纯文本项与后续数学锚点之间的逗号衔接后合并为完整平衡片段 `min{1, (R/n + 1/(nδ2))1/2}`。

## 实现

- `convert_tool/infrastructure/converters/docx_layout_fidelity.py`
  - `_pdf_formula_line_evidence()` 返回值扩展为 `(keys, inline_masks, inline_blocked)`；新增逐字符 `inline_blocked` 掩码，按 span bbox 与遮挡行 bbox 的重叠字符区间记录。
  - 重叠判定保留原保守条件（较窄行宽 ≤120 pt 且横向重叠 ≥15%，正常行尾轻擦仍忽略）；当较长行 >140 pt 且重叠范围 ≤ min(24 pt, 行宽 15%) 时，不整行跳过，只把实际重叠到的 span 记 blocked，其余片段继续参与行内转换；极窄碎片行（≤24 pt）仍整行跳过，短行重叠仍整组跳过。
  - `restore_formulas_fixed_layout()` 每个候选行内片段若包含任一 `inline_blocked` 字符则跳过，避免把缺失上下标的半截公式（如只保留 `c−1` 而漏掉下标 `n`）转成 OMML。
  - `_inline_math_spans()` 在 `run` 尚无数学锚点时允许 `, ` 间隙衔接后续数学锚点，使 `min{1, (...)}` 保持完整花括号；含数学锚点后的普通逗号列表仍按原行为分段。
  - `_pdf_formula_line_keys()` 与既有调用同步适配三元组返回值。
- `tests/test_formula_restore.py` 新增 2 项：
  - `test_inline_math_spans_joins_leading_term_before_balanced_brace`
  - `test_pdf_formula_evidence_blocks_only_overlapping_span_on_long_line`（同时覆盖证据 mask/blocked 与实际固定版式改写保留未遮挡片段、跳过 `c−1`）

## 实测结果

- `tests/test_formula_restore.py`：**25 passed**（原 23 项 + 新增 2 项）。
- `公开-arxiv_math_st_01.pdf`：`R/n for t ≤1. Multiplication by c−1` 转换出 `R/n`、`t ≤1` 两个行内 OMML，`c−1` 因与下标碎片重叠保持纯文本；`bounds at scale min{1, (R/n + 1/(nδ2))1/2}` 整片段转为 `min{1, (R/n + 1/(nδ2))1/2}` OMML。分样本保守率保持 **0.8388**、可评估 **0.9456**（该行 `bounds` 的评测数学签名仅 3 位，归入短行沿用整句分母），OMML 对象 **535 → 559**。
- `公开-arxiv_math_pr_01.pdf`：保守可编辑率 **0.9036 → 0.9047**、可评估 **0.9830 → 0.9841**、行内 **0.9618 → 0.9656**，OMML 对象 **1728 → 1787**。
- 5 份 arXiv 数学论文：保留率 1.0；同分母保守 **0.9017 → 0.9021**（2286/2534）、可评估 **0.9819 → 0.9823**（2277/2318）、行内 **0.9329 → 0.9350**（446/477）。
- 全量 18 份含公式样本（3189 行）：保留率 **1.0**；同分母保守 **0.8777 → 0.8780**（2800/3189）、可评估 **0.9652 → 0.9656**（2776/2875）、行内 **0.8541 → 0.8558**（528/617）；OMML 对象总数 **5715 → 5837**。
- 基线文件已刷新：`docs/baselines/formula_retention.json` / `formula_retention.md`。
- 全量后端测试（`pytest --ignore=tests/test_frontend_render.py -q`）：**1625 passed in 402.08s**；ruff check / format --check / mypy 175 源文件通过。