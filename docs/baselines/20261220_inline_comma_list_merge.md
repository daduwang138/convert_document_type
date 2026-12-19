# 固定版式行内公式逗号变量链合并（2026-12-20）

## 背景

`_inline_math_spans()` 以数学模型 token 为锚点合并相邻 token。原逗号衔接规则为 `gap == ", "` 且下一 token 本身是 `anchor` 且当前 run 尚无锚点；遇到逗号分隔的多个前导变量（如 `for some h, Q ≥1`）时：

- `h,` 被识别为 `plain`，但逗号后的 `Q` 也是 `plain`（不是锚点），于是 `run` 被刷新截断；
- `h` 单独没有锚点被丢弃，只能切出 `Q ≥1`，导致正文中的变量 `h` 漏转 OMML。

## 实现

- `convert_tool/infrastructure/converters/docx_layout_fidelity.py`
  - `_inline_math_spans()` 的 `comma_gap` 改为「gap 为 `,` 或 `, ` 且当前 run 尚无数学锚点」，不再要求逗号后的下一个 token 本身是锚点；前导纯变量链因此可继续并入后续数学锚点（`for some h, Q ≥1` → `h, Q ≥1`）。
  - 遇到英文单词/未知词（如 `some`）仍会刷新截断，已遇到锚点后的逗号列表行为不变；固定版式转换仍受源数学字体占比 ≥0.35、括号平衡、叙述词过滤约束。
- `tests/test_formula_restore.py` 新增：
  - `test_inline_math_spans_merges_leading_comma_variable_list`：断言 `independent copies of M1/2Y . Assume that, for some h, Q ≥1,` 切出 `["M1/2Y", "h, Q ≥1"]`。

## 实测结果

- `tests/test_formula_restore.py`：**27 passed**（原 26 项 + 新增 1 项）。
- 全量 18 份含公式样本（3189 行）：保留率 **1.0**；保守可编辑率 **0.8805→0.8812**（2808→2810/3189）；可评估可编辑率 **0.9680→0.9687**（2783→2785/2875）；独立公式行保持 **100.00%**（2258/2258）；混排行内 **0.8509→0.8541**（525→527/617）；OMML 对象总数 **5826→5860**。
- 5 份 arXiv 数学论文（2534 行）：保留率 1.0；保守 **0.9049→0.9057**（2293→2295）、可评估 **0.9849→0.9858**（2283→2285/2318）、行内 **0.9266→0.9308**（442→444/477）；`math_pr` 行内 **0.9618→0.9695**、可评估 **0.9887→0.9909**、OMML 对象 **1786→1813**；`math_ap` OMML 1508→1512（可编辑率不变）；无样本可编辑率回退。
- `公开-arxiv_math_st_01.pdf` 第 4 页 `independent copies of M1/2Y . Assume that, uniformly in dimension, for some h, Q ≥1,` 中 `h, Q ≥1` 合并为一个行内 OMML，OMML 对象 568→567（两个片段合并为一个对象，变量 `h` 不再漏转）。
- 基线文件已刷新：`docs/baselines/formula_retention.json` / `formula_retention.md`；`docs/BENCHMARK.md` 重新生成。
- 全量后端测试（`pytest --ignore=tests/test_frontend_render.py -q`）：**1628 passed in 394.56s**；ruff check / format --check / mypy 通过。