# 表题与色标清理：扫描件表格结构一致率 7/9 → 8/9

## 问题

公开扫描件表格基线中两页结构不符：

- 可信数据空间 p38：表带上端带进正文尾巴「潜力。」和表题「表 1 部分行业领域…」，
  SLANet 输出 12×4，真值 10×4。
- 全国数据资源 p18：该页是热力表，`find_tables` 把表头并成 32×2；图下还有色标刻度
  行（`高` + `35001000 | 500 | 400300 | 2001000`），会被 OCR 当表体最后一两行。

历史上曾试过把窄短单块也剥掉，虽然行数变成 10×4，但裁图边界跟着上移，模型输入的
尺度变了，多行格框整体错位，cell CER 从 0.35% 涨到 5.24%，因此回退。

## 修复

1. `_trim_prose_rows` 保留旧裁图边界（包含短句尾与表题行），只用于 crop；
   `_strip_caption_rows` 仅从送入模型的文本块列表中剥离：
   - 表题：`表/图/Table/Figure + 编号`（允许编号后直接接中文，如 `表1部分行业…`）；
   - 单块且以 `。！？；` 结尾、长度 ≤16 或近全宽的正文尾巴。
2. 模型输出后 `_trim_boundary_empty_rows` 去掉首尾全空行，删除合并区并按 `top`
   平移合并区下标。
3. `_trim_scale_legend_rows` 清理底部色标行：
   - 单行色标：首格以 `高/低` 开头，其余只含数字与刻度符号；
   - 拆分色标（JPEG/旋转常见）：倒数第二行只有一格 `高/低`，最后一行为纯数字刻度行；
   - 若最后一行是纯数字但前面没有 `高/低` 标记，不删除，避免误伤真实数据行。
4. `tools/eval_table_cer.py` 支持人工校对 JSON 的 `"shape"` 字段；全国数据资源 p18
   校对 JSON 记录 `"shape": [32, 4]`，verified 口径不再拿 `find_tables` 的 32×2 错值比。
5. 产品仍会从 p18 输出 32×4 矩阵并去掉色标刻度行；官方 `find_tables` 口径由于真值
   仍为 32×2，继续保持该页结构不计为通过（不做指标口径掩饰）。

## 数据

官方口径（`docs/baselines/table_cer.json`，5 份文档 / 10 页）：

| 条件 | 单元格 CER | 单元格 F1 | 结构一致率 |
|---|---:|---:|---:|
| clean-200 | 0.49% | 0.9667 | 88.89%（8/9） |
| jpeg-50 | 0.45% | 0.9667 | 88.89%（8/9） |
| rotate-0.7 | 0.55% | 0.9667 | 77.78%（7/9） |

人工校对真值口径（`docs/baselines/table_cer_verified.json`）：

| 条件 | 单元格 CER | 单元格 F1 | 结构一致率 |
|---|---:|---:|---:|
| clean-200 | 0.29% | 0.9710 | 100%（9/9） |
| jpeg-50 | 0.26% | 0.9710 | 100%（9/9） |
| rotate-0.7 | 0.36% | 0.9710 | 88.89%（8/9） |

- 可信数据空间 p38：10×4，cell CER 0.35% → 0.35%（结构修正且没有文字错位）。
- 全国数据资源 p18：预测从含色标伪行的 33×4/34×4 收敛到 32×4；官方真值 32×2
  仍不计通过，人工校对真值记为通过。
- rotate-0.7 剩余失败页为黑龙江病历 p13：低清旋转后单格罗马数字 `II/III/IV` 被识别为
  `II/IV/V`，导致一行缺失（6×3 → 5×3）；这是单格 OCR 识别问题，不是表带或网格错位。
  该条件下全表 CER 0.55% 仍低于 1% 目标。

## 验证

- `tests/test_learned_table.py`：表题/短句尾剥离且保留裁图行、首尾空行平移合并区、
  单行色标、拆分色标、非色标纯数字行保留等回归。
- `tests/test_table_cer_metrics.py`：人工校对 `shape` 读取与缺省回退。
- `tests/test_benchmark_dashboard.py`：看板当前表格指标与历史曲线分离。
- 定向 `pytest tests/test_learned_table.py tests/test_table_cer_metrics.py tests/test_benchmark_dashboard.py -q`：**29 passed**。
- 全量后端测试：**1602 passed / 2 skipped in 400.47s**（含既有 torch/albumentations 警告，与本次改动无关）。
- `ruff check`、`ruff format --check`、`mypy convert_tool/infrastructure/tables/learned_table.py`、文档一致性测试 15 passed、`tools.build_benchmark_dashboard --check` 均通过。
- 复现：

```powershell
$env:PYTHONNOUSERSITE='0'; $env:PYTHONPATH='E:\zwl\convert'
& 'C:\Program Files\Python312\python.exe' -m tools.eval_table_cer `
  --only '可信数据空间,云计算白皮书,全国数据资源,黑龙江' `
  --docs 5 --pages 2 --scan 90 `
  --output docs/baselines/table_cer.json --markdown docs/baselines/table_cer.md
& 'C:\Program Files\Python312\python.exe' -m tools.eval_table_cer `
  --only '可信数据空间,云计算白皮书,全国数据资源,黑龙江' `
  --docs 5 --pages 2 --scan 90 --truth-dir 'tests/表格真值校对' `
  --output docs/baselines/table_cer_verified.json --markdown docs/baselines/table_cer_verified.md
```