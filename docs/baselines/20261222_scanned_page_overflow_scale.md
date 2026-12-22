# 扫描件 OCR 表格按页面比例缩放与禁止页数守护降级（2026-12-22）

## 复现样本

- 本地 `tests/测试文件/教师系列职称评审表-带水印.pdf`（下称 052，18 页，扫描件，按仓库约定不入库）。
- 本地 `tests/测试文件/超大pdf-229页.pdf`（下称 068，229 页扫描件）；本次复测抽取前 3 页做快速验证。
- 本地 `tests/测试文件/2026-2027-1-交通本科2026101-C语言程序设计 -实践成绩试卷分析.pdf`（下称 001，2 页扫描件，非回归样本）。

## 用户可见缺陷

全量 69 份 PDF→Word 审计发现：

1. `052` 输出虽然为 18 页，但实际是 **19 张整页图片、0 字、0 张可编辑表格**，DOCX 体积 4.8 MB。
2. `068` 输出虽然为 229 页，但实际是 **231 张整页图片、0 字**，DOCX 体积 172 MB，耗时 51 分 43 秒。
3. 日志显示两份文件在 OCR 后输出页数都曾超过源页数（052：18→30 页；068：229→368 页），随后触发“优先保证页数一致，改用保留原格式落版”，把整页图片覆盖了 OCR 可编辑结果。

## 根因

| 环节 | 根因 |
|---|---|
| 表格缩放 | `OcrTableDocxFallback._write_table` 拿到局部框线网格的 `column_widths` 后，统一用 `content_width / sum(column_widths)` 把表格拉满版心宽度。052 第 1 页表单下划线被框线检测误检为 181 px 宽 × 352 px 高的 4×3 小网格，拉满 18.6 cm 版心相当于放大 3.5 倍；行高同步从 89 px/行放大到 **9.14 cm/行**，4 行合计 36 cm，超过 A4 页高 29.7 cm，整页被撑成 3 页，18 页变成 30 页。068 同理存在大量窄网格被拉满后溢出。 |
| 页数守护 | `Route.SCANNED` 调用 `page_guard.enforce_page_count` 时未区分“OCR 可编辑结果”与“流式/固定版式结果”：页数不一致就依次回退固定版式、整页原图，最终覆盖了 OCR 已产出的可编辑文本。 |

## 修复

1. **按源页面物理比例缩放表格**
   - `_write_table` 增加可选 `page_geometry=(page_width_cm, page_height_cm, page_px_width, page_px_height)`。
   - 有页面几何且传入列宽时：`cm_per_px = min(page_width_cm / page_px_width, content_width_cm / sum(column_widths), content_height_cm / sum(row_heights))`，列宽与行高共用这一比例；表格宽度不再无条件等于版心宽，而是 `sum(column_widths) * cm_per_px` 并居中，同时保证单张表不超版心宽高。
   - 未传 `page_geometry` 的旧调用保持 `content_width / sum(column_widths)` 兼容行为，原有单元测试不变。
2. **扫描件路线禁止降级为整页图片**
   - `enforce_page_count` / `_judge_page_count` 增加 `allow_degrade: bool = True`。
   - `Route.SCANNED` 在 OCR 回退写盘后调用 `_enforce_page_count(context, source_pages, allow_degrade=False)`：页数不一致时记录警告并返回 `kept`，保留可编辑 OCR 结果，不再用固定版式/整页图片覆盖。

## 修复前后对比

| 样本 | 修复前 | 修复后 |
|---|---|---|
| 052（18 页，全量生产链路） | 18 页、0 字、0 表、19 张整页图、4,823,514 B、5m19s | **18 页、4,237 字、18 张真实 Word 表、0 图片、44,993 B、5m16s** |
| 068（前 3 页抽取） | 全量 229 页输出 231 张整页图、0 字、172 MB、51m43s | 3 页样本：**3 页、567 字、2 张表、0 图片、37,992 B、59.8 s** |
| 001（非回归） | 2 页、2 表（12×13 / 31×8）、人数/百分比独立两行、60-69 正确 | 2 页、2 表（12×13 / 31×8），结构不变；列宽由拉满版心改为按源页比例（列宽和约 14,184 twips），耗时 25.6 s |

> 说明：068 全量 229 页未在本轮重跑，避免约 50 分钟重复耗时；已用同配置抽取前 3 页验证无溢出、无降级。修复本身不依赖具体页，但建议后续单独跑一次 068 全量确认页数与耗时。

## 回归测试

1. `tests/test_scanned_table.py::test_write_table_uses_page_relative_scale_for_small_table`：模拟 052 封面 181 px×352 px 小网格，断言表格总宽约 1200–1400 twips、总行高 ≤2700 twips，不拉满版心。
2. `tests/test_scanned_table.py::test_write_table_caps_table_to_content_area_when_source_is_full_bleed`：源表超版心时仍受版心宽高上限约束。
3. `tests/test_page_count_guard.py::test_enforce_page_count_can_preserve_editable_output_on_mismatch`：`allow_degrade=False` 返回 `kept` 且目标文件字节不变。
4. `tests/test_page_count_guard.py::test_scanned_route_never_degrades_editable_ocr_to_raster`：空白扫描 PDF + 假 OCR 回退，页数不一致时保留文本、不出现整页图片锚点，且固定版式/整页原图兜底函数不被调用。

验证结果：

- `tests/test_scanned_table.py tests/test_page_count_guard.py tests/test_ruling_grid.py tests/test_scanned_docx.py`：**49 passed in 38.30 s**；
- 扩展 13 个表格/扫描链路测试文件（含上述文件）：**143 passed in 179.71 s**；
- 提交前全量门禁（compileall / ruff / mypy / node check / benchmark gate / pytest full）：**1930 passed, 2 skipped in 677.88 s**；
- `ruff check` / `ruff format --check`（5 个改动/测试文件）与 `mypy`（`scanned_table.py`、`page_guard.py`）全部通过。

## 未改项

- 004 准考证（42×4 vs Acrobat 15×4）属于拆表策略差异，文本召回 1.000，本轮未改；
- 057–063 电子发票、066 的表格数量/形状差异属于合并单元格与拆表策略差异，文本召回 0.995–1.000，本轮未改。