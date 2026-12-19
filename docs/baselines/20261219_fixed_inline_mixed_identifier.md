# 固定版式行内公式混合大小写标识符补齐（2026-12-19）

## 背景

固定版式行内 OMML 转换 `restore_formulas_fixed_layout()` 依赖 `_inline_math_spans()` 先切出数学片段，再由 `_is_inline_math_token()` 把 token 分类为 `anchor` / `plain` / `None`。实测 `公开-arxiv_math_na_01.pdf` 第 7 页仅剩一条行内公式未通过评估：

```
sRFr(UL) −sLFr(UR) + sLsR(UR −UL)
```

源 PDF 该行 bbox `(215.5, 450.0, 402.4, 461.5)`，数学字体掩码 33 字符中 19 位命中（`MM.M..M.MMMM.M..M...MMMMM..MMM.M.`），无局部遮挡。但 `sRFr(UL)`、`−sLFr(UR)`、`sLsR(UR` 因包含 4 字母未知英文词且无单独数学符号，被 `_is_inline_math_token` 判为 `None`；只有末尾 `−UL)` 成为锚点，仅切出 `(29, 33) '−UL)'`，源数学字体占比 0.5 且括号不平衡，被 `_fixed_inline_fragment_ok` 拒绝。

这些 token 实际是数学论文中常见的混合大小写变量标识符（`sRFr`、`sLFr`、`sLsR`）加括号参数，不应按英文叙述词拦截；同时流式叙述里 `(GitHub)`、`(iPhone)` 这类括号词不能被误判为公式，因此放行范围必须限定在固定版式行内分支。

## 实现

- `convert_tool/infrastructure/converters/docx_layout_fidelity.py`
  - `_is_inline_math_token(core, *, allow_mixed_identifiers=False)` 新增开关：当 `allow_mixed_identifiers` 开启、token 长度 ≤24、含 `()`/`[]` 且存在至少一个同时包含大小写字母的 2+ 字母 run 时返回 `anchor`；默认关闭保持流式保守口径。
  - `_inline_math_spans(text, *, allow_mixed_identifiers=False)` 透传开关到 token 分类；`restore_formulas_fixed_layout()` 固定版式行内分支显式开启，流式 `restore_formulas()` 与既有调用默认关闭。
  - 原有源数学字体占比、括号平衡、英文叙述词/掩码叙述词过滤不变；`(GitHub)` 即使开启也因缺少数学符号/数字与源占比校验不会转 OMML。
- `tests/test_formula_restore.py` 新增：
  - `test_inline_math_spans_mixed_identifier_parentheses_fixed_only`：验证整行在固定版式开关下合并为 `['sRFr(UL) −sLFr(UR) + sLsR(UR −UL)']`，流式默认仍只切 `['−UL)']`，且 `(GitHub)` 默认返回 `None`、固定开关返回 `anchor`。

## 实测结果

- `tests/test_formula_restore.py`：**26 passed**（原 25 项 + 新增 1 项）。
- `公开-arxiv_math_na_01.pdf`：公式行 415、保留率 1.0；可编辑 **403→404**（0.9711→0.9735），可评估 **0.9902→0.9926**（404/407），行内 **80.00%→100.00%**（4/5→5/5），OMML 对象 **544→545**；第 7 页 `sRFr(UL) −sLFr(UR) + sLsR(UR −UL)` 转为行内 OMML。
- 5 份 arXiv 数学论文（2534 行）：保留率 1.0；同分母保守 **0.9021→0.9025**（2286→2287）、可评估 **0.9823→0.9827**（2277→2278/2318）、行内 **0.9350→0.9371**（446→447/477）；`math_ap` OMML 1505→1508、`math_st` 559→569、`math_pr` 保持 1787，无样本可编辑率回退。
- 全量 18 份含公式样本（3189 行）：保留率 **1.0**；同分母保守 **0.8780→0.8786**（2800→2802/3189）、可评估 **0.9656→0.9663**（2776→2778/2875）、混排行内 **0.8558→0.8590**（528→530/617）；OMML 对象总数 **5837→5856**。
- 基线文件已刷新：`docs/baselines/formula_retention.json` / `formula_retention.md`；`docs/BENCHMARK.md` 重新生成。
- 全量后端测试（`pytest --ignore=tests/test_frontend_render.py -q`）：**1626 passed in 403.16s**；ruff check / format --check / mypy 通过。