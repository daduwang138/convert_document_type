# 功能对标清单

> 历史对标快照：表中操作名为**合并前旧标识**（如 `MERGE_PDF`/`EDIT_PAGES`），现已合并为复合操作（`manage_pages`/`pdf_optimize`/`pdf_password` 等）；去水印已支持自动识别。现行能力以 [CONVERSION_MATRIX.md](CONVERSION_MATRIX.md) 与 [ARCHITECTURE.md](ARCHITECTURE.md) 为准。

对标来源：网上流传的「PDF 格式转换 · 人工代转换」服务清单（30 项）。
本工具是**本地自动化工具**，与人工代转定位不同——确定性的转换/处理可做，需语义理解或法律效力的（签名、翻译）不适合本地自动化。

状态：`✅ 已做` / `◐ 部分` / `❌ 未做`。
统计：表内 **29 项已做 · 2 项不实施**（签名、翻译）。对标来源自称 30 项，与表内条目数略有出入，以表内实际条目为准。

## ✅ 已做（25 项历史项 + 4 项本批新增 = 29 项）

### 格式转换

| 功能 | 实现 |
|---|---|
| PDF 转 Word | `PdfToDocxConverter`（文本层 pdf2docx；扫描件 OCR 回退可编辑 DOCX） |
| PDF 转 PowerPoint | `PdfToPptxConverter`（文本层按坐标还原；扫描件 OCR 回退可编辑 PPTX） |
| PDF 转 Excel | `PdfToXlsxConverter`（表格提取，扫描件无文本层页自动 OCR 重建，跨页合并、多表分 sheet） |
| PDF 转 JPG | `PdfToImageConverter`（JPG quality 90、4:4:4 无抽样；多页自动打包 ZIP，文件名带 `_jpg` 后缀） |
| PDF 转 PNG | `PdfToImageConverter`（单页直出，多页 ZIP） |
| PDF 转 JPEG 2000 | `PdfToImageConverter`（`jp2_lossless=True` 默认无损，多页 ZIP 带 `_jp2` 后缀） |
| PDF 转 TIFF | `PdfToImageConverter`（多页 TIFF，上限 50 页） |
| Word / Excel / PPT 转图片 | `OfficeToImageConverter`（先排版 PDF 再逐页渲染；docx 有内置兜底，xlsx/pptx 需 WPS / Office / LibreOffice） |
| PDF 转 HTML | `PdfToHtmlConverter`（语义模式：段落/标题/列表/真表格，默认文档模型渲染；扫描件/稀薄/乱码文本层自动 OCR；`CONVERT_PDF_MARKUP_ENGINE=classic` 回退旧链路；`CONVERT_PDF_HTML_MODE=fixed` 切绝对定位保真） |
| Excel 转 HTML | `SpreadsheetToHtmlConverter`（合并单元格/列宽行高/字体填充边框/多 sheet 导航） |
| Markdown 转 JSON / LaTeX | `MarkdownToJsonConverter`（AST + 源码行号）/ `MarkdownToLatexConverter`（`.tex`，中文自动 ctexart） |
| Word 转 PDF | `LibreOfficeConverter`（docx → pdf） |
| PowerPoint 转 PDF | `LibreOfficeConverter`（ppt/pptx → pdf） |
| Excel 转 PDF | `LibreOfficeConverter`（xls/xlsx → pdf） |
| HTML 转 PDF | `LibreOfficeConverter`（html → pdf） |
| JPG 转 PDF | `ImageToPdfConverter`（多帧图片上限 200） |
| OCR PDF | `RunOcrUseCase` + Windows / Tesseract / RapidOCR 三引擎 |

### PDF 操作

| 功能 | 实现 |
|---|---|
| 合并 PDF | `MERGE_PDF` |
| 混合合并（Word/PPT/Excel/图片/PDF） | `MERGE_DOCUMENTS`（按拖入顺序并成一份 PDF，每份一个书签） |
| 多图合成一张 | `IMAGE_COLLAGE`（网格/纵向/横向，可设列数、间距、底色、最大宽度） |
| 拆分 PDF | `SPLIT_PDF`（逐页 ZIP） |
| 压缩 PDF | `COMPRESS_PDF` |
| 添加页码 | `ADD_PAGE_NUMBERS`（位置、起始页码） |
| 加水印 | `ADD_WATERMARK`（45° 斜向，支持中文 CJK 字体） |
| 去除文字水印 | `REMOVE_WATERMARK`（人工输入水印文字，redaction 底层删除） |
| 页面管理（编辑 PDF） | `MANAGE_PAGES`（合并 / 删除 / 提取 / 重排 / 插空白页 / 清理空白页 / N-up 拼版 / 海报打印 / 自动纠偏 / 书签编辑，页码语法 `1-3,5`） |
| 旋转 | `ROTATE_PDF`（90/180/270） |
| 裁剪 | `CROP_PDF`（四边按百分比） |
| 加密 | `ENCRYPT_PDF`（AES-256，用户/权限双密码） |
| 解锁 | `DECRYPT_PDF`（凭密码移除加密） |
| 标记密文 | `REDACT_PDF`（底层内容真正删除，非视觉遮挡） |
| 填写表单 | `FILL_PDF_FORM`（AcroForm 字段） |
| 修复 / 精细压缩 | `OPTIMIZE_PDF`（sanitize + 三档位图片重采样） |

## 本批新增实现（4 项）

| 功能 | 实现 | 精度 |
|---|---|---|
| PDF 转 Markdown | `PdfToMarkdownConverter`（标题/列表/表格） | 纯文本高精度；多栏复杂版面会退化 |
| 比较 PDF | `COMPARE_PDF`（逐页 `unified_diff` → Markdown 报告） | 文本层高精度；扫描件需先 OCR |
| 扫描件增强 | `ENHANCE_SCAN`（灰度+自动对比度+可选二值化） | 印刷体好；手写件需调阈值 |
| PDF 转 PDF/A | `GhostscriptRunner`（`-dPDFA=2`） | 转换确定性；严格合规需 ICC 配置 |

## ❌ 不实施（2 项）

| 功能 | 原因 |
|---|---|
| PDF 签名 | 需 CA 证书与信任链，自签证书无法律效力，本地工具不应替代 |
| PDF 翻译 | 依赖翻译引擎 + 版面重排，语义精度无法保证 |

## 已知限制

- **编辑 PDF 文件**：已支持**页面级编辑**（删除 / 提取 / 重排页面）与**块级编辑**（`pdf_edit_content`：改字 / 删字 / 换图 / 贴图 / 批注，5/5 覆盖），以及等长查找替换；仍不支持**整段自动回流重排**——PDF 是绝对定位的绘制指令流而非流式文档，改大段内容需重建版面；如需整体重排，建议"扫描件 → 可编辑 Word/PPT → 再转 PDF"。
