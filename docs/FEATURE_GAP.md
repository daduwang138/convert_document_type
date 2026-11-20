# 功能对标清单

对标来源：网上流传的「PDF 格式转换 · 人工代转换」服务清单（30 项）。
本工具是**本地自动化工具**，与人工代转定位不同——确定性的转换/处理可做，需语义理解或法律效力的（签名、翻译）不适合本地自动化。

状态：`✅ 已做` / `◐ 部分` / `❌ 未做`。
统计：**23 已做 · 2 部分 · 5 未做**。

## ✅ 已做（23 项）

### 格式转换

| 功能 | 实现 |
|---|---|
| PDF 转 Word | `PdfToDocxConverter`（文本层 pdf2docx；扫描件 OCR 回退可编辑 DOCX） |
| PDF 转 PowerPoint | `PdfToPptxConverter`（文本层按坐标还原；扫描件 OCR 回退可编辑 PPTX） |
| PDF 转 Excel | `PdfToXlsxConverter`（表格提取，跨页合并、多表分 sheet） |
| PDF 转 JPG | `PdfToImageConverter`（选 PNG：单页得 PNG，多页自动打包 ZIP） |
| PDF 转 TIFF | `PdfToImageConverter`（多页 TIFF，上限 50 页） |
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
| 拆分 PDF | `SPLIT_PDF`（逐页 ZIP） |
| 压缩 PDF | `COMPRESS_PDF` |
| 添加页码 | `ADD_PAGE_NUMBERS`（位置、起始页码） |
| 加水印 | `ADD_WATERMARK`（45° 斜向，支持中文 CJK 字体） |
| 旋转 | `ROTATE_PDF`（90/180/270） |
| 裁剪 | `CROP_PDF`（四边按百分比） |
| 加密 | `ENCRYPT_PDF`（AES-256，用户/权限双密码） |
| 解锁 | `DECRYPT_PDF`（凭密码移除加密） |
| 标记密文 | `REDACT_PDF`（底层内容真正删除，非视觉遮挡） |
| 填写表单 | `FILL_PDF_FORM`（AcroForm 字段） |
| 修复 / 精细压缩 | `OPTIMIZE_PDF`（sanitize + 三档位图片重采样） |

## ◐ 部分（2 项）

| 功能 | 现状 | 缺口 |
|---|---|---|
| PDF 转 Markdown | 有 MD→TXT/HTML、TXT/MD→DOCX | 缺 `PdfToMarkdownConverter`；表格/多栏会退化（格式表达力限制） |
| 编辑 PDF 文件 | 扫描件可转可编辑 Word/PPT | 无真正的 PDF 原地编辑（增删改文字/图片/页） |

## ❌ 未做（5 项）

| 功能 | 难点 | 可行性 |
|---|---|---|
| 扫描件增强 | 图片→PDF 已有，缺去噪/二值化/纠偏 | 中：图像算法，效果依赖参数，印刷体效果好、手写件差 |
| PDF 转 PDF/A | pymupdf 无原生 `convert_to_pdfa` | 中：需 Ghostscript 外部依赖，转换本身确定性 |
| PDF 签名 | 需数字证书与 CA 信任链 | 低：技术上可签名，但自签证书无法律效力，本地工具不该做 |
| PDF 翻译 | 需翻译引擎 + 版面重排 | 低：语义精度无法保证 |
| 比较 PDF | 文本 diff + 视觉 diff | 中：文本 diff 可高精度，视觉 diff 需容差易误报 |

## 下一步候选

按"高精度 + 用户价值"排序：

1. **PDF 转 Markdown**（补全部分项，纯文本场景精度高）
2. **比较 PDF**（文本层 diff 可做到高精度）
3. **扫描件增强**（需调参，中等精度）
4. **PDF 转 PDF/A**（需引入 Ghostscript，需权衡依赖体积）
5. **PDF 签名 / 翻译**（不建议本地实现）
