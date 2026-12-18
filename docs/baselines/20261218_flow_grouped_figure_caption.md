# 流式版式：单页多图组合图 + 共享图注成组归位（2026-12-18）

## 背景

`restore_image_position` 此前的图注配对要求源 PDF 每页恰好一个图片块，遇到并排子图（a/b 面板）、上下组合图或多图共用一条图注的页面直接跳过，导致图片留在页面中部、图注被单独排在下方。

## 变更

- `_pdf_figure_contexts` 允许同页多张图片：过滤极小装饰图（任一边 <24pt）；多图需两两横纵间隙 ≤80pt 视为一张组合图，否则保守跳过；合并 bbox 用于定位图注与纵向重叠文字。
- 同一组合图只允许出现一个匹配 `图N`/`Figure N`/`Fig. N` 的图注候选，多个独立图注（例如左右子图各带 Figure 1/Figure 2）直接放弃整份文档的图注归位，避免误配。
- `_group_image_paragraphs` 按每页源图数量切分 DOCX 图片段落，支持“一个段落含多张 drawing”（pdf2docx 常把并排图合并进同一段）；总 drawing 数不一致时整体放弃。
- `_restore_figure_with_caption` 接收一组图片段落：图注在下时按 `[图片组, 图注]`、图注在上时按 `[图注, 图片组]` 整体移到环绕文字锚点之后；已就位不重复搬动。

## 验证

- 合成并排双图共享图注 PDF（无页数守护）：2 个 inline shape 共处一段，转换后顺序为 `左栏重叠文字 → 图片段落(两图) → 组合图图注 → 图下正文`。
- 合成并排双图各带 Figure 1/Figure 2 图注 PDF：`_pdf_figure_contexts` 返回 `None`，两条图注原文保留，不做搬迁。
- `tests/test_figure_caption_position.py` 扩为 5 项；相关 4 个测试文件 62 passed；ruff check/format 通过。
- 本地 `tests/测试文件` 69 份 PDF 扫描：19 份保持单图上下文，8 份含多图页面但均无匹配图注，无真实样本新增触发（行为零回归风险）。
