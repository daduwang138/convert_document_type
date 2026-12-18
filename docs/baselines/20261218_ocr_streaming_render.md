# OCR 逐页流式渲染与临时文件即时清理（2026-12-18）

## 1. 问题

Tesseract 与 Windows OCR 引擎在识别前调用 `render_pages()`，把整份 PDF 每一页
都渲染成 PNG 字节放进列表，再逐页识别；Tesseract 还会把每页 PNG 与红章/R 通道/
单字恢复变体全部写进同一个临时目录，直到整份文档结束才随 `TemporaryDirectory`
一起删除。229 页扫描件（约 245 MB）场景下：

- 内存峰值 ≈ 全部页面位图之和（2x 渲染下单页 PNG 可达 1–3 MB，解码后位图更大）；
- 临时盘峰值 ≈ 全部中间 PNG 之和；
- 这是 P1-5「大文件性能与稳定性」中与并行无关的一块。

默认引擎 RapidOCR 本来就按页调用 `render_page()`（每工作线程各自开文档），本次
把同样的流式语义补齐到另外两个引擎，并抽出统一生成器。

## 2. 改动

`convert_tool/infrastructure/ocr/engines.py`：

- 新增 `iter_render_pages(document, storage, zoom)`：文档只打开一次，逐页
  `get_pixmap(...).tobytes("png")` 并 `yield`，消费完即可释放该页字节；
  `render_pages()` 改为 `list(iter_render_pages(...))`，对外行为不变。
- `TesseractOcrEngine.recognize()`：先 `page_count()` 取总数，再逐页渲染；
  每页处理放在 `try/finally` 中，页末删除本页 `page_NNN*.png` 与 `id_*.png`
  临时文件（删除失败不影响识别结果）；进度回调总数用总页数。

`convert_tool/infrastructure/ocr/windows_engine.py`：同样改为
`page_count()` + `iter_render_pages()`，不再持有整份页面列表。

不改的部分：

- `scanned_table.render_document_images()` 仍一次性取页，因为它要与
  `pdf_rerender.make_renderers()` 的逐页重渲器按下标配对并随机访问；表格链路
  的内存模型不在本次范围。
- OCR 结果 `tuple[OcrPage]` 仍按页累积（文本与框坐标远小于位图），保证下游
  用例签名不变；本次只消除**位图字节**与**临时 PNG**两个峰值。

## 3. 验证

新增 `tests/test_ocr_streaming_render.py`（3 项）：

1. 3 页 PDF 流式产出 3 个 PNG 字节；
2. `render_pages()` 与流式结果逐字节一致；
3. 只取一页就 `close()` 生成器时 PDF 文档被及时关闭（懒渲染 + finally 释放）。

同步更新两处把 `render_pages` 打桩为整页列表的旧测试
（`test_p1_pipeline.py`、`test_geometry_capability_contracts.py`）为
`iter_render_pages` + `page_count`。

定向：`test_ocr_streaming_render / test_p1_pipeline /
test_geometry_capability_contracts / test_windows_ocr / test_p1_ocr`
共 **37 passed**；全量 `pytest --ignore=tests/test_frontend_render.py`
**1551 passed**（396.68 s）。

## 4. 口径

没有长扫描件真机峰值数字（229 页样本完整 OCR 约 16 分钟，本轮不跑），因此
不宣称具体下降百分比；可确定的是 Tesseract/Windows 路径的位图内存与临时盘
占用从「随总页数线性累积」变为「约单页工作集」。RapidOCR 默认路径行为不变。