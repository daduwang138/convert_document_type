# 公式评测 OMML 签名 XML 实体解码修正（2026-12-20）

## 背景

`tools/eval_formula_retention.py::docx_formula_parts()` 直接对 `word/document.xml` 原文做正则提取 `<m:t>` 与全文签名，没有处理 XML 实体：

- 公式里的 `>`、`<`、`&` 在 XML 中序列化为 `&gt;`、`&lt;`、`&amp;`，原实现把它们签名成字母 `gt`、`lt`、`amp`，插入公式字符序列。
- 对独立公式，`z := M0 > 0` 的 OMML 签名变成 `zm0gt0`，目标签名 `zm00` 的相邻 bigram `00` 丢失，命中率从 1.0 掉到 0.67，被误判为未转 OMML（`math_pr` 中 `s≤T, |x|>R`、`z := M0 > 0,`、`(︁SL−1 > C′` 等即此原因）。
- 对混排行内公式，评测使用全文所有 OMML 签名并集；只含 `>`/`<`/`&` 的对象会以 `gt`/`lt`/`amp` 这种假签名进入并集，与源数学变量字母偶然拼出 bigram，造成少量行内假匹配。

## 实现

- `tools/eval_formula_retention.py`
  - `docx_formula_parts()` 对每个 `<m:t>` 文本先 `html.unescape` 再 `signature()`；全文先剥离标签再 `html.unescape` 后签名，避免 `gt`/`lt`/`amp` 污染签名。
- `tests/test_eval_formula_retention.py` 新增：
  - `test_docx_formula_parts_unescapes_xml_entities`：构造 `z := M_{0} > 0` 的 OMML，断言签名严格为 `zm00`、不含 `gt`。

## 实测结果

- `tests/test_eval_formula_retention.py`：**7 passed**。
- 5 份 arXiv 数学论文（2534 行）：
  - 独立公式行可编辑 **99.46% → 100.00%**（1831 → 1841/1841，`math_ap`/`math_na`/`math_pr` 含不等号公式不再误判）。
  - 可评估可编辑率 **0.9827 → 0.9849**（2278 → 2283/2318），保守可编辑率 **0.9025 → 0.9049**（2287 → 2293/2534）。
  - 行内公式在剔除 `gt`/`lt`/`amp` 假签名假匹配后为 **0.9266**（442/477，原 0.9371/447）；分样本可评估率：`math_na` **0.9975**、`math_ap` **0.9877**、`math_ph` 1.0、`math_pr` **0.9887**、`math_st` **0.9372**。
- 全量 18 份含公式样本（3189 行）：保留率 **1.0**；独立公式行 **100.00%**（2258/2258，原 99.56%）；可评估 **0.9680**（2783/2875，原 0.9663）；保守可编辑率 **0.8805**（2808/3189，原 0.8786）；混排行内 **0.8509**（525/617，原 0.8590，主要为剔除假匹配）。
- 基线文件已刷新：`docs/baselines/formula_retention.json` / `formula_retention.md`；`docs/BENCHMARK.md` 重新生成。
- 全量后端测试（`pytest --ignore=tests/test_frontend_render.py -q`）：**1627 passed in 398.33s**；ruff check / format --check / mypy 通过。