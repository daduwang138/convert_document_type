# 2026-12-18 图册长文档直走固定版式与 PDF 文本提取复用

## 问题

54 页 / 37 MB 图册型论文（`公开-arxiv_cs_lg_02.pdf`）此前自动模式先跑完整流式 `pdf2docx`（约 20 s）+ 一次 WPS 页数核验（约 7 s），发现页数膨胀后才回退固定版式；同时固定版式构建与 `restore_formulas_fixed_layout` 各自逐页调用一次 PyMuPDF `get_text("dict")`，54 页重复提取约 4.7 s。

## 修改

1. `pdf.py` 新增 `_dense_figure_fixed_fallback`：自动模式（`context.layout is None`）下，源 PDF ≥20 页且文件 ≥20 MB，并且抽样页中 ≥1/4 的页面含图片时，直接走固定版式（复用 `page_guard._fallback_fixed` 的页数核验与整页原图兜底，带明确日志原因）；显式 `LayoutMode.FLOW` 仍尊重用户，不走此捷径。
2. `pdf_fixed_layout.build_fixed_layout(..., text_cache=...)`：构建时缓存每页 `get_text("dict")["blocks"]`；`restore_formulas_fixed_layout(..., pdf_text_cache=...)` 与 `_pdf_formula_line_evidence` 直接复用缓存，避免二次提取；无缓存调用保持原行为。
3. `page_guard._fallback_fixed` 在构建固定版式、公式还原间传递同一份文本缓存，并继续使用「合并一次页数核验」逻辑。

## 验证

- 54 页图册论文同机两次：**26.19 s / 27.81 s**（此前 63.73 s → 单次核验 57.22 s）；固定版式约 11.7–12.5 s、公式 OMML 3.58–3.65 s（原 8.24–8.62 s）、页数核验 7.5–8.1 s，达到 ≤30 s 性能目标。
- 新增测试：`test_formula_restore.py` 缓存复用与独立提取结果一致（OMML 数量与转换数一致）；`test_page_count_guard.py` 验证 ≥20 页 / ≥20 MB / 图片页占比判据命中、短文档/纯文本不命中、显式 `LayoutMode.FLOW` 不命中。
- 全量：`pytest --ignore=tests/test_frontend_render.py` **1524 passed**（400.86 s）；ruff / mypy 通过。

