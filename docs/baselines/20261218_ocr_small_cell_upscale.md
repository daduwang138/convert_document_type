# 表格小字 OCR 自适应放大

日期：2026-12-18

## 背景

图片/扫描表格的单元格裁剪图经常只有几十像素高。RapidOCR 对这类小图可能在高置信度下错误切行；直接放大整页又会增加大图预处理成本，并可能让 OCR 返回框坐标与原表格网格错位。

## 实现

新增 `convert_tool/infrastructure/ocr/enhance.py` 区域图增强辅助：

- 短边小于 128 px 时按整数倍 Lanczos 放大，最高 4 倍，且放大后长边不超过 4096 px；
- 首次结果为空或有效行平均置信度低于 0.90 时，对长边不超过 2048 px 的输入再放大 2 倍重试；
- 放大图返回的 `bbox` 按总放大倍数缩回原始裁剪图坐标系；
- 重试结果沿用既有 `choose_better` 综合分规则，不优于首次结果时保留原结果；
- RapidOCR、Tesseract、Windows OCR 的 `recognize_image_boxes` 三条区域/表格识别入口统一接入。

## 合成探针

脚本：`storage/diag/ocr_upscale_probe.py`（诊断脚本，不入库）。

字体：Windows `simsun.ttc`；文本：`数据资源持有权`。

| 字号 | 原始结果 | 放大结果 |
|---:|---|---|
| 12 px | `数据资源持有权@1.00` | 一致 |
| 16 px | `数据资源持有权@1.00` | 一致 |
| 20 px | 错误切成 `数据资源持不@0.99` + `有权@1.00` | 2 倍/3 倍 Lanczos 均为 `数据资源持有权@1.00` |
| 28 px | 错误切成 `数据资@0.95` + `居资源持有权@1.00` | 2 倍 Lanczos 为 `数据资源持有权@1.00` |

该探针只证明“小图放大可改善错误切行”的机制有效，不代表真实表格单元格 CER 已整体提升。真实扫描表格仍需用 clean-200 或公开表格集做 A/B 复测；当前默认不改变整页 OCR 渲染 DPI，避免长文档内存和耗时普遍上涨。

## 回归

新增 `tests/test_ocr_detail_enhance.py` 5 项：

- 小图放大倍数与尺寸上限；
- 大图不做默认放大；
- bbox 坐标缩回；
- RapidOCR 小图首次放大与坐标映射；
- 低置信结果二次放大并择优。

定向回归：

```powershell
py -3.12 -m pytest tests/test_ocr_detail_enhance.py tests/test_p1_ocr.py `
  tests/test_image_table.py tests/test_pdf_table_rebuild.py `
  tests/test_p2_advanced_tables.py -q
# 67 passed
```

`ruff check`、`ruff format --check`、`mypy convert_tool/infrastructure/ocr` 通过；全量回归 **1562 passed**（359.07 s，忽略 `tests/test_frontend_render.py`）。
