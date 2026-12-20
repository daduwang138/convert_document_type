# 扫描件框线表 → 可编辑 Word（2026-12-20）

## 复现样本

- 本地 `tests/测试文件/2026-2027-1-交通本科2026101-C语言程序设计 -实践成绩试卷分析.pdf`（按仓库约定不入库）。
- 2 页 A3 扫描 PDF，无可用文本层，每页单张位图约 2318×6388；第 1 页为试卷分析表，第 2 页为 31 行 × 8 列成绩登记表。

## 修复前

- 选择 `flow`「尽力还原-可编辑」转 DOCX 时，OCR 表格默认 A4/默认字号导致页数守护从源 2 页变成 4 页而触发回退；固定版式落版对无文本扫描页只能整页原图输出。
- 用户下载产物：1,203,042 字节，2 个 `<w:drawing>`，实际 Word 显示 4 页。

## 根因与修复

| 问题 | 修复 |
|---|---|
| 浅灰框线灰度约 235–240，低于原 220 兜底阈值 | `ruling_grid._adaptive_faint_threshold` 按纸张底色自适应（220–242 上限；244 会把抗锯齿表头串成假行线，31 行变 33 行） |
| 第二页 31×8=248 格超过 `MAX_CELLS=200` | `MAX_CELLS=480` |
| 同 x 上下断开的竖线被 `_group_parallel` 跨缺口拼成整条 | 同一粗线带内区间按起止并集合并，真实缺口保持分段 |
| 真正跨列合并单元格被 `_split_spanning_cells` 硬切 | 跨列间无竖线分隔时视为真合并，不切分 |
| `image_table` 只回传矩阵，Word 丢失合并区 | `_matrix_and_merges_from_grid` 返回删空行/空列后的矩形合并区，`build_table_with_image` 透传 |
| 扫描回退默认 A4 排版导致超页 | `OcrTableDocxFallback` 按源 PDF 页尺寸/方向分节、固定页宽、按行数缩字号、表外标题/校名/日期写段落 |
| 长表空白格逐格 OCR 拖慢转换 | `_blank_reader` 对原图无墨迹空白格直接返回空串，同一两页样本 64 s→20 s |

## 修复后验证（HTTP 全链路）

请求：`POST /api/conversions`，`target_format=docx`、`layout=flow`（尽力还原-可编辑）。

| 指标 | 修复前 | 修复后 |
|---|---:|---:|
| 渲染页数 | 4 | **2** |
| 图片 drawing 数 | 2（整页图） | **0** |
| Word 表格数 | 0 | **2** |
| 表格行数（两表合计） | 0 | **43**（12 + 31） |
| 垂直合并 / 跨列合并 | 0 / 0 | **5 / 24** |
| 可编辑文本字数 | 0（仅图） | **1372** |
| 产物大小 | 1,203,042 B | 39,526 B |

产物首段可编辑文本包含：`西安信息职业大学 2026-2027学年第一学期实践科C语言程序设计考试试卷分析表 填表日期：2026年11月10日 课程名称 C语言程序设计 …`；第二页 31 行数据首行为 `1 | 261110122 | 任思佳 | 71 | 31 | 2611110131 | 显海洋 | 73`。渲染 2 页目视检查：表外标题/日期保留、两页均为真实表格、无整页图片。

## 回归测试

新增 `tests/test_ruling_grid.py`：

1. 近白浅灰框线阈值恢复 + 自适应上限 242；
2. 原图无墨迹空白格跳过 OCR，有墨迹格仍调用 OCR；
3. 整列垂直合并返回矩形合并区 `(0,0,3,0)`；
4. 行内缺竖线水平合并保留合并区 `(1,1,1,2)` 且文本不拆碎。

定向测试命令与结果：

```powershell
$env:PYTHONNOUSERSITE="0"; $env:PYTHONPATH="E:\zwl\convert"
& "C:\Program Files\Python312\python.exe" -m pytest `
  tests/test_ruling_grid.py tests/test_table_structure_fixes.py tests/test_scanned_table.py `
  tests/test_learned_table.py tests/test_pdf_table_rebuild.py tests/test_eval_conversion.py -q
```

结果：**83 passed in 83.67s**；全量测试 **1646 passed, 2 skipped in 442.19s**，ruff / format / mypy 通过。