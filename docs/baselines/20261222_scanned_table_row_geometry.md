# 扫描件表格短横分隔线误合并与 Word 列宽/行高比例失真（2026-12-22）

## 复现样本

- 本地 `tests/测试文件/2026-2027-1-交通本科2026101-C语言程序设计 -实践成绩试卷分析.pdf`（按仓库约定不入库）。
- 2 页 A3 扫描 PDF，无文本层，每页单张位图约 2318×6388；问题集中在第 1 页试卷分析表的「分数段 / 人数 / 百分比」区块。

## 用户可见缺陷

1. 源 PDF 中「人数」「百分比」为上下两个独立单元格，转出的 Word 中两行被垂直合并成同一格，文字变成「人数 百分比」。
2. 转出的 Word 表格列宽/行高与源 PDF 比例不符：`70-79`、`60分以下` 等单列被压成与其他两列合并单元格同宽，整体行高也被均分。
3. 复核时发现同一表头「60-69」被整页 OCR 误读为「69-09」。

## 根因与修复

| 问题 | 根因 | 修复 |
|---|---|---|
| 人数/百分比被垂直合并 | 200 dpi 渲染图中该行左段横线仅约 304 px（图宽 13%，低于 `MIN_H_RUN_RATIO=0.20` 的 468 px），且比右段行线低约 5 px，`_scan_lines` 过滤后 `_cell_groups` 找不到分隔线，两格被并为垂直合并区 | `ruling_grid._complete_row_segments` 围绕已检出的每个行边界（band 取容差与上下行距/2 的较小值）扫描短横段，要求长度 ≥max(24, 中位列宽×0.4)、两端对齐列边界、覆盖整格 ≥50%，补回 `(980.0, 328, 2168)` 行线 |
| 列宽/行高比例失真 | `_matrix_and_merges_from_grid` 返回删空列后的归约矩阵，丢失被合并区吸收的窄列（丢列宽 21/51/53 px）及交错几何宽度；`_write_table` 用页宽/列数等分所有列，行高也未写回 | 新增 `TableLayout(matrix, merges, column_widths, row_heights)` 与 `table_layout_from_image_bytes`，版面矩阵保留全部 13 列（宽度和 1999 px，与源 200 dpi 像素一致）及 12 行行高（和 2375 px）；`_write_table` 按 `content_width/sum(column_widths)` 缩放写 `gridCol`、每格 `tcW`，合并区 `tcW` 设为跨列宽之和，行高写 `trHeight=round(px*scale)`（`AT_LEAST`） |
| 60-69 读成 69-09 | 整页 OCR 把数字区间倒读（置信度 0.999），单格裁剪重认可读回 60-69 | `_repair_reversed_ranges` 对 `^\d+[-~—–]\d+$` 且起点大于终点的单元格用单格裁剪重认一次，仍倒挂则保留原文 |

原有 `matrix_and_merges_from_image_bytes` / `declarations` 仍返回归约矩阵（12×10）保持旧调用兼容；`build_table_layout_with_image` 仅供 Word 输出走版面几何。

## 修复后验证（样本页 1）

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 表 1 形状 | 12 行 × 10 列（等宽 1547 twips） | **12 行 × 13 列**，列宽比与源 200 dpi 像素吻合 |
| 行 5 / 行 6 | 合并区 vMerge 同一格「人数 百分比」 | **独立两行**：行 5「人数」、行 6「百分比」 |
| 分数段表头 | `69-09` | **`60-69`**（`90分以上 / 80-89 / 70-79 / 60-69 / 60分以下`） |
| 数据列合并后宽度 | 交错不等 | 6 个成绩数据列合并后宽 **307/308 px** 一致 |
| 行高 | 均分 | 按源 102/102/101/102/105/96/89/356/355/453/373/141 px 写入 |
| 产物 | 旧 12×10 合并错格 | `out_fixed.docx` 两表 12×13 与 31×8，转换耗时 15.46 s，39,892 B |

## 回归测试

新增 4 项：

1. `tests/test_ruling_grid.py::test_short_stepped_row_separator_is_not_merged_vertically`（关闭 `_complete_row_segments` 时复现 `['人数 百分比', ...]` 与合并区 `(1,0,2,0)`，开启后两行独立）；
2. `tests/test_ruling_grid.py::test_layout_keeps_staggered_sliver_columns_and_widths`（布局矩阵保留被吸收窄列及列宽/行高）；
3. `tests/test_ruling_grid.py::test_reversed_numeric_range_is_reread_from_cell_crop`（倒挂编号区间单格重认）；
4. `tests/test_scanned_table.py::test_write_table_preserves_source_column_widths_and_row_heights`（Word `gridCol`/`tcW`/行高按源比例写入）。

定向与回归结果：

- `tests/test_ruling_grid.py tests/test_scanned_table.py tests/test_table_structure_fixes.py`：**38 passed**；
- 扩展 13 个表格/扫描链路测试文件（`test_ruling_grid`、`test_scanned_table`、`test_scanned_docx`、`test_scanned_pdf_xlsx`、`test_table_structure_fixes`、`test_learned_table`、`test_pdf_table_rebuild`、`test_image_table`、`test_p2_tables`、`test_p2_advanced_tables`、`test_table_fidelity_gate`、`test_nested_tables`、`test_eval_conversion`）：**141 passed in 166.20s**；
- `ruff check` / `ruff format --check` / `mypy`（3 个改动模块）全部通过。
- 说明：本机无 LibreOffice / Microsoft Word，未能渲染 DOCX 做像素级目视校验，Word 侧结论来自 `document.xml` 的 `tblGrid/gridCol`、`tcW`、`trHeight` 与 `vMerge/gridSpan` 结构核对；打包目录中的服务 exe 为修复前版本，若经由打包服务复测需重新打包。