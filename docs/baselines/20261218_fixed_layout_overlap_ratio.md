# 固定版式拆行碎片判定收紧：行尾轻擦不再误跳过行内公式（2026-12-18）

## 问题

`_pdf_formula_line_evidence()` 在识别“上下标被 PDF 拆成同排重叠行”时，原先只要两条 PDF 行
横向重叠 >1 pt 且纵向重叠 >50% 较矮行高，就把两行都标记为碎片、整行跳过行内公式掩码。
实际 PDF 中正常排版的两条相邻/同排文本行也常在行尾横向轻擦 3–4 pt（例如行尾斜体/公式
与下一段首行或同排另一段），结果整条正文行（如 `2∂xxu + |u|γ ˙W (0 < γ ≤1), pathwise ...`）
被误判成碎片，段落里的公式前缀完全不做行内 OMML。

## 改动

碎片判定新增“窄行 + 重叠占比”约束：

- 较窄行宽 `min(width_a, width_b) <= 120 pt`；
- 横向重叠 `overlap_x >= 0.15 * min(width_a, width_b)`；
- 仍要求 `overlap_x > 1 pt` 且纵向重叠 `> 50% * min(height_a, height_b)`。

这样 `t`/`i`/`2`/`(e2` 等被拆开的窄上下标碎片仍然整组跳过（例如 `math_pr` 第 4 页
`½∂xx` 的分子 `1`），而只横向轻擦 4.2 pt、较窄行宽 78–374 pt 的正常文本行不再被跳过。
`restore_formulas_fixed_layout` 其余边界不变：仍需源 PDF 数学字体占比 ≥0.35、括号平衡、
无叙述/粘连连接词、纯文本 run 与 `pPr` 保留。

## 基准结果（默认转换，页数守护后）

18 份含公式样本 3189 行保留率 **1.0000**、可编辑率 **0.7241→0.7247**（2309→2311）：

- `math_pr` 633→**634** / 965（0.656→**0.657**），`m:oMath` 对象数 1316→**1534**；
- `econ_em` 275→**276** / 391（0.7033→**0.7059**），OMML 533→**551**；
- `math_ap` 可编辑 614 不变，OMML 1202→**1322**；`math_ph` 62 不变，OMML 224→**238**；
  `math_na` 399 不变，OMML 510→**529**；`math_st` 155 不变，OMML 367→**409**；
  `cs_ai_01` 4 不变，OMML 7→**10**；`cs_lg_02` 78 不变，OMML 179→**185**。
- 5 份 arXiv 数学论文汇总 2534 行可编辑率 **0.7352→0.7356**；页数保持 1:1（`math_pr` 40=40、
  `math_ph` 14=14、`math_na` 37=37、`math_st` 20=20、`math_ap` 52=52）。
- 整行可编辑率提升有限，是因为混合英文叙述行仍按整行签名匹配单个 `m:oMath` 统计；本轮主要
  实际收益是更多正文公式前缀变成可编辑行内公式（OMML 对象数明显增加），内容保留率仍 1.0。

## 测试与文档

- `tests/test_formula_restore.py` 新增 1 项（文件 18 项）：两条正常排版行仅横向轻擦 4.3 pt 时
  仍保留行内掩码并转换；原有“上下标拆成重叠行整组跳过”测试保持通过。
- 定向 `pytest tests/test_formula_restore.py tests/test_docs_consistency.py` **24 passed**；
  全量 `pytest --ignore=tests/test_frontend_render.py` **1514 passed**（386.31 s）；ruff format/check、mypy 通过。
- 同步刷新 `docs/baselines/formula_retention.md/.json`、`docs/baselines/README.md`、
  README、DESIGN、CAPABILITY_INVENTORY、INDUSTRY_LEADER_GAP、todolist。

## 边界

- `min(width)` 超过 120 pt 的宽行重叠仍按普通排版处理，不做碎片保护；
- 被拆开的窄碎片（`≤120 pt` 且重叠 ≥15%）继续整组跳过，跨文本框重组不做；
- 行内 OMML 仍可能让行宽因 Cambria Math 字体替换产生极小幅变化，已由页数守护保证页数 1:1。