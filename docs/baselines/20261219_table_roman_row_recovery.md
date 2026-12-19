# 表格罗马数字漏行补回：rotate 结构一致率 7/9 → 8/9

## 问题

公开扫描件表格 rotate-0.7 基线剩余失败页为黑龙江病历 p13（体检表肋间 II/III/IV/V）。
低清旋转后 OCR 把 `III` 整行漏掉、`II` 误读成 `I1`，OCR 文本块只剩 3 行罗马数字：

```
I1  y=614..652
IV  y=710..749
V   y=762..799
```

投影/网格矩阵因此只有 5×3（II / IV / V + 表头 + 表尾），真值为 6×3（II / III / IV / V + 表头 + 表尾）。
此前 `ruling_grid._fix_roman_column` 只能纠正列内已有单元格的竖笔误读，无法补回整行丢失。

## 修复

`convert_tool/infrastructure/tables/image_table.py` 新增 `_complete_roman_rows`，
在 `build_table_with_image` 的所有矩阵返回路径上调用：

1. 逐列收集可解析为规范罗马数字的单元格（把 OCR 常见的 `1/l/|` 归一成 `I`，
   并要求换算值与 `_to_roman` 互逆），至少 2 个才参与。
2. 仅当同列相邻行恰好跳号 2（如 II → IV）且其余相邻行连续 +1 时，才视为候选漏行。
3. 用 OCR 文本框纵向中心做几何佐证：命中该列罗马数字的文本框数量必须与矩阵条目数一致，
   候选缺口的纵向间距须 ≥ 其余最小行距的 1.6 倍；否则不插入，避免给真实跳号表补假行。
4. 满足条件时在对应两行之间插入新行，写出缺失罗马数字（如 `III`），并同步下移合并区行下标。

## 数据

单文档复现（`--only 病历基础模板_黑龙江 --docs 1 --pages 2 --scan 90 --conditions rotate-0.7`）：

| 指标 | 修复前 | 修复后 |
|---|---:|---:|
| 单元格 CER | 2.80% | **0.00%** |
| 结构一致率 | 0/1 | **1/1** |
| 耗时 | 103.4s | 104.4s |

全量公开表格基线（5 份文档 / 10 页；clean-200 与 jpeg-50 未受影响的路径本次未重跑，沿用同日稍早基线）：

| 条件 | 单元格 CER | 单元格 F1 | 官方结构一致率 | 人工校对结构一致率 |
|---|---:|---:|---:|---:|
| clean-200 | 0.49% | 0.9667 | 88.89%（8/9） | 100%（9/9） |
| jpeg-50 | 0.45% | 0.9667 | 88.89%（8/9） | 100%（9/9） |
| rotate-0.7 | **0.45%**（前 0.55%） | **0.9647**（前 0.9667） | **88.89%（8/9）**（前 77.78%） | **100%（9/9）**（前 88.89%） |

人工校对口径 rotate-0.7：单元格 CER **0.26%**（前 0.36%）、F1 **0.9689**（前 0.9710）、结构 **100%**。
官方口径 rotate 仍有全国数据资源 p18：`find_tables` 把热力表头并成 32×2，产品输出 32×4 并清理色标行，
按人工校对真值已计为通过（与上一条基线一致，不修改官方真值口径）。

## 验证

- `tests/test_image_table.py`：`test_complete_roman_rows_inserts_ocr_missed_middle_numeral`（漏行 II/IV/V 且行距翻倍时补回 III）、`test_complete_roman_rows_keeps_real_skipped_roman_without_vertical_gap`（无行距证据不插入）；定向 `pytest tests/test_image_table.py tests/test_table_cer_metrics.py tests/test_docs_consistency.py tests/test_benchmark_dashboard.py -q` **43 passed**，全量后端测试 **1607 passed in 412.02s**。
- 单文档 rotate 复现结构 1/1、CER 0.00%；全量 rotate 官方/人工校对基线分别刷新至结构 8/9 与 9/9。
- ruff check / ruff format --check / mypy、文档一致性测试、`tools.build_benchmark_dashboard --check` 均通过。

## 复现

```powershell
$env:PYTHONNOUSERSITE='0'; $env:PYTHONPATH='E:\zwl\convert'
& 'C:\Program Files\Python312\python.exe' -m tools.eval_table_cer `
  --only '可信数据空间,云计算白皮书,全国数据资源,黑龙江' `
  --docs 5 --pages 2 --scan 90 --conditions rotate-0.7 `
  --output docs/baselines/table_cer.json --markdown docs/baselines/table_cer.md
& 'C:\Program Files\Python312\python.exe' -m tools.eval_table_cer `
  --only '可信数据空间,云计算白皮书,全国数据资源,黑龙江' `
  --docs 5 --pages 2 --scan 90 --conditions rotate-0.7 --truth-dir 'tests/表格真值校对' `
  --output docs/baselines/table_cer_verified.json --markdown docs/baselines/table_cer_verified.md
```