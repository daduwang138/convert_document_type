# 浮动图与图注成组归位（2026-12-18）

## 背景

流式 PDF→Word 中，pdf2docx 对浮动图的段落顺序不稳定：

- 单页「左侧环绕文字 + 右侧浮动图 + 图注」：图片会被插到第一条环绕文字之后，图注则
  留在段末，中间隔着其余正文，图片与图注分离；
- 图在第二页或多页各一张图时：旧 `restore_image_position` 只读取源 PDF 第 1 页且只处理
  单图/单节表，图片仍落在图注下方正文之后，未回到它在页面上的阅读位置；
- 图注有时被源 PDF 的图内标签/前文拼接，不能只按段落开头判断归属。

## 改动

`convert_tool/infrastructure/converters/docx_layout_fidelity.py`：

1. 新增 `_pdf_figure_contexts`：扫描源 PDF 所有页，**每页至多一个图片块**时提取每张图的
   bbox、与图片纵向重叠的文字（按底行 y 优先、去重）以及最近图注：
   - 图注优先取图片下方 90 pt 内以 `图N` / `Figure N` / `Fig. N` 开头的行；
   - 图下方没有时，再取图片上方 60 pt 内的图注行并记录 `caption_above`；
   - 任一含图页有多个图片块（组合图/发票矢量碎片）直接返回 `None`，保守跳过。
2. 新增 `_restore_figures_with_captions`：按源页顺序与 DOCX 顶层图片段落配对（数量需
   完全一致且至少存在一处图注），逐图调用 `_restore_figure_with_caption`。
3. `_restore_figure_with_caption`：
   - 用归一化文本（去空白、小写）定位 DOCX 中对应图注段落，优先距图片最近的候选；
   - 按源 PDF 重叠文字从底行向上匹配段落，作为「环绕文字之后」锚点；
   - 把「图片 + 图注」作为整体移到锚点之后（图注在上时顺序为「图注 + 图片」），
     图注下方正文保持在块之后；若已紧邻排在锚点后则不重复搬动（幂等）。
4. 原单图无图注逻辑保留为 `_restore_single_image_legacy`；原有「单节单据多图移到表格
   之前」逻辑作为无图注/多图片块时的回退，不改变电子发票路径。

## 验证

合成 PDF 端到端（`PdfToDocxConverter`，默认页数守护）：

| 样本 | 页数 | 输出顺序 / 结果 |
|---|---|---|
| 单页浮动图 + 图注 | 1=1 | 左环绕文字 1/2/3 → 图片 → `Figure 1...` → 图下正文 |
| 2 页，图在第 2 页 | 2=2 | 第 1 页正文 → 左环绕文字 1/2/3 → 图片 → 图注 → 图下正文 |
| 2 页各一张图 + 各自图注 | 2=2 | 每页均为左环绕文字 1/2/3 → 图片 → 对应图注 → 该页图下正文 |

新增 `tests/test_figure_caption_position.py` 3 项回归；相关 4 个测试文件 **41 passed**。
无图注样本继续由 `tests/test_eval_layout_fidelity.py` 的 `image_relative_position` 门禁覆盖。
验证命令全绿：`ruff format/check`、`mypy`、`tests/test_docs_consistency.py`、
`tests/test_fidelity_architecture.py`、`tests/test_real_fidelity_gate.py` 共 20 passed；
全量 `pytest --ignore=tests/test_frontend_render.py` **1506 passed**（486.88 s）。

## 边界

- 单页包含多个图片块的组合图（如 arXiv 论文中由多张子位图拼成的图）暂不移动，避免把
  图片碎片拆散；真正 Word 文字环绕排版仍需固定版式或后续更细的图块聚类。
- 图注必须能按源 PDF 文本在 DOCX 中找到；图注与正文被合并成同一长段时只移动该合并段，
  不拆段。
- 搬动图注块可能改变流式分页；页数一致性守护继续优先保证页数与源 PDF 一致。