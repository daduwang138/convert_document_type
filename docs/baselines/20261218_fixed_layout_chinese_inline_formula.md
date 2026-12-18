# 2026-12-18 固定版式中文紧邻公式行内拆分

## 问题

中文正文没有空格，公式会直接与汉字/全角标点粘连（如“其中x > 0成立，且E = mc^2。”）。此前 `_inline_math_spans` 用 `\S+` 分词，整句被当成一个含中文的 token 丢弃；固定版式源 PDF 证据构建也跳过以中文开头的行，导致中文技术文档里的行内公式无法转为 OMML，甚至存在中文句被误当整行公式的风险。

## 修改

1. `_inline_math_spans` 把空白、中文汉字与全角标点（`\u3000-\u303f`、`\u3400-\u4dbf`、`\u4e00-\u9fff`、`\uf900-\ufaff`、`\uff00-\uffef`）作为天然分词边界；中文叙述里的公式片段可独立识别并保持原偏移。
2. `_has_prose_words` 将中文视为叙述文字，避免中文段落入整行公式分支；`restore_formulas` 对中文段走保守的行内片段分支，并要求片段至少含一个拉丁/希腊字母（避免把「3-5 天」这类数字区间转公式）。
3. `_fixed_formula_shape_ok` 拒绝含中文的整行候选；`_pdf_formula_line_evidence` 不再跳过中文开头的行，继续按源 PDF 数学字体掩码识别行内公式片段。
4. 中文行内片段仍受 `_fixed_inline_fragment_ok`（不含中文、长度 2–80、括号平衡、无叙述词）与源数学字体占比 ≥0.35 约束。

## 验证

- 新增 `tests/test_formula_restore.py` 2 项：中文无空格叙述段拆分 2 个行内 OMML 且保留中文正文；固定版式文本框中文紧邻公式结合源 PDF 掩码拆出 2 个行内 OMML 并保留中文。
- 定向测试：`test_formula_restore.py` 20 passed；相关 layout/flow/固定版式/文档一致性 70 passed。
- 英文公式基线无回退：`公开-arxiv_math_pr_01.pdf` 公式行 965、保留率 1.0、可编辑率 0.657、OMML 对象 1534（与改动前一致）。
- 全量：`pytest --ignore=tests/test_frontend_render.py` **1516 passed**（370.71 s），ruff format/check、mypy 通过。
