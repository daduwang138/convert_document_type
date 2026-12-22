# 2026-12-22 PDF→Word 框线与逻辑行保真（table_rules / form layout）

## 复现样本

- `tests/测试文件/2027年军队文职人员公开招考准考证.pdf`
  - 1 页 A4，源页 36 条 `0.5pt` 黑色点线框线（PyMuPDF `dashes="[ 1 1 ] 0"`），另有 35 个白底填充矩形（不是线）。
  - 「注意事项」正文区 y≈312.3–640.4 内没有横向框线；标题行与正文行之间由源 PDF y=312.3 的一条点线分隔，正文各视觉行之间无横线。
  - 「部分规定提示」正文区 y≈656.5–776.7 同理。
- 合成样本：`tests/test_pdf_table_rules.py::_make_dotted_table_pdf` 生成同样的点线外框 + 无内部横线正文，分别覆盖“表单/坐标引擎”和“pdf2docx 流式引擎 + table_rules pass”。

## 根因

1. `form_layout_geometry._collect_rules` 只取颜色/线宽，丢弃 PDF `dashes`；`form_layout_docx._cell_xml` 写边框固定 `val="single"`。点线/虚线一律变实线。
2. `form_layout_geometry._layout_band` 对无内部竖线的单栏带仍按 `_group_lines` 每视觉行生成一个 Word 表格行；源 PDF 行间没有横线，但 Word 表格行之间的网格线/拆行结构被显示出来。
3. `pdf2docx` 流式路线同样只写实线，保真链缺少按源 PDF 框线恢复边框显隐/线型的 pass。

## 修复

- `Rule` 增加 `style`（`single` / `dotted` / `dashed`）；`_collect_rules` 从 drawing `dashes` 推导线型（`[1 1]` → dotted，更长 dash 周期 → dashed），并跳过白底等填充矩形。
- `form_layout_docx._cell_xml` 的 `tcBorders` 使用 `rule.style`；`_layout_band` 在单栏且无内部竖线、无内部横线时把一个带内的连续文本行合并成一行多段。
- 新增 `fidelity/table_rules.py`（pass 名 `table_rules`，仅 pdf2docx 引擎）：按源 PDF 文本行匹配表行，按源矢量框线还原单元格四边显隐、线型、线宽、颜色；把同栏且源行间无横线的连续整行合并为一个逻辑单元格。

## 修复前后指标（真实准考证 flow 模式）

| 项 | 修复前 | 修复后 |
|---|---|---|
| 表格行数 | 42 | **15** |
| 注意事项正文 | 21 行 / 21 个表格行 | **1 行 / 21 段** |
| 部分规定提示正文 | 8 行 / 8 个表格行 | **1 行 / 8 段** |
| 单元格边框线型 | 全部 `single`（实线） | 全部 **`dotted`**（0.5pt 点线） |
| 源页无横线的行间 | 每行一个表格行（Word 网格线可见） | 同一单元格多段，无多余行线 |
| 右侧照片列边线 | 全边实线 | 按源 PDF 仅保留实际顶/底边与左右边 |

## 回归

- `tests/test_pdf_table_rules.py`：5 passed
  - `test_dash_style_maps_pdf_dash_pattern_to_word_border`
  - `test_form_engine_keeps_dotted_borders_and_merges_notes_lines`
  - `test_pdf2docx_engine_table_rules_restores_source_dotted_borders`
  - `test_table_rules_post_pass_merges_phantom_line_rows_and_restores_dotted`
  - `test_admission_ticket_notes_area_has_no_extra_lines_and_dotted_border`
- 定向回归：`test_pdf_form_layout.py`、`test_pdf_form_layout_synthetic.py`、`test_pdf_fixed_layout.py`、`test_fidelity_architecture.py`、`test_fidelity_flow_lines.py`、`test_pdf_table_rebuild.py`、`test_pdf_table_rules.py`、`test_pdf_docx_plan.py` 共 **139 passed**（新增专项测试后随全量门禁复核）。
- 全量门禁：`py -3.12 -m tools.dev full` **16 个步骤全部通过**，pytest **1949 passed, 2 skipped**；ruff check / format、mypy、基准门禁、CLI/前端/Playwright 全部通过。

## 后续通用加固（2026-12-22 审计）

- 透明路径过滤：`form_layout_geometry._collect_rules` 读取 `stroke_opacity` / `fill_opacity`，忽略透明度 ≤ 0.01 的不可见描边与填充，避免把透明构造线/色块当成 `Rule`，切出伪表格行或额外边框。
- 点线判别修正：`_dash_style` 改为按 PDF dash 数组首个实线段长度判别，`[0 2.25]`、`[0.5 3]` 等“短 dash + 大间隔”点线映射为 `dotted`，不再因最大间隔 >1.5 误判 `dashed`。
- 回归：`tests/test_pdf_table_rules.py` 6 passed（新增透明描边/填充合成用例）；表单/固定版式/保真链/表格重建 5 个相关测试文件 51 passed；全量门禁 `tools.dev full` **16 步全过**，pytest **1950 passed, 2 skipped**，ruff/format/mypy/基准门禁/doctor 烟雾均通过。