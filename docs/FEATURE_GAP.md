# 功能对标清单

对标来源：网上流传的「PDF 格式转换 · 人工代转换」服务清单（30 项）。
本工具是**本地自动化工具**，与人工代转定位不同——确定性的转换/处理可做，需语义理解或法律效力的（签名、翻译、比较、修复）不适合本地自动化。

状态：`✅ 已做` / `◐ 部分` / `❌ 未做`。

## ✅ 已做（13 项）

| 功能 | 实现 |
|---|---|
| PDF 转 Word | `PdfToDocxConverter`（文本层 pdf2docx；扫描件 OCR 回退可编辑 DOCX） |
| PDF 转 PowerPoint | `PdfToPptxConverter`（文本层按坐标还原；扫描件 OCR 回退可编辑 PPTX） |
| PDF 转 Excel | `PdfToXlsxConverter`（表格提取，跨页合并、多表分 sheet） |
| Word 转 PDF | `LibreOfficeConverter`（docx → pdf） |
| PowerPoint 转 PDF | `LibreOfficeConverter`（ppt/pptx → pdf） |
| Excel 转 PDF | `LibreOfficeConverter`（xls/xlsx → pdf） |
| HTML 转 PDF | `LibreOfficeConverter`（html → pdf） |
| PDF 转 JPG | `PdfToImageConverter`（选 PNG：单页得 PNG，**多页自动打包 ZIP**；jpg 走别名） |
| JPG 转 PDF | `ImageToPdfConverter` |
| 合并 PDF | `OperationType.MERGE_PDF` |
| 拆分 PDF | `OperationType.SPLIT_PDF`（逐页 ZIP） |
| 压缩 PDF | `OperationType.COMPRESS_PDF` |
| OCR PDF | `RunOcrUseCase` + Windows / Tesseract / RapidOCR 三引擎 |

## ◐ 部分（2 项）

| 功能 | 现状 | 缺口 |
|---|---|---|
| PDF 转 Markdown | 有 Markdown 相关转换（MD→TXT/HTML、TXT/MD→DOCX） | 没有 PDF→MD，需新增 `PdfToMarkdownConverter` |
| 编辑 PDF 文件 | 扫描件可转可编辑 Word/PPT 间接实现 | 没有真正的 PDF 原地编辑（增删改文字/图片/页） |

## ❌ 未做（15 项）

### 低-中难度（建议优先，基于现有 pymupdf）

| 功能 | 实现思路 | 难度 |
|---|---|---|
| ~~PDF 添加页码~~ | ✅ 已做：`OperationType.ADD_PAGE_NUMBERS` | 完成 |
| ~~PDF 加水印~~ | ✅ 已做：`OperationType.ADD_WATERMARK`（含中文 CJK 字体） | 完成 |
| ~~PDF 旋转~~ | ✅ 已做：`OperationType.ROTATE_PDF` | 完成 |
| ~~裁剪 PDF~~ | ✅ 已做：`OperationType.CROP_PDF`（按百分比裁四边） | 完成 |
| 扫描为 PDF | 图片→PDF 已有；可加扫描件增强（去噪/二值化） | 低 |
| ~~PDF 加密~~ | ✅ 已做：AES-256，`OperationType.ENCRYPT_PDF` | 完成 |
| ~~PDF 解锁~~ | ✅ 已做：凭密码移除密码，`OperationType.DECRYPT_PDF` | 完成 |
| ~~PDF 标记密文~~ | ✅ 已做：底层内容删除（非遮挡），`OperationType.REDACT_PDF` | 完成 |
| ~~PDF 表单~~ | ✅ 已做：AcroForm 字段填写，`OperationType.FILL_PDF_FORM` | 完成 |
| ~~修复 PDF~~ | ✅ 并入精细压缩（`garbage=4, clean=True` sanitize） | 完成 |
| ~~PDF 精细压缩~~ | ✅ 已做：三档位图片重采样+冗余清理，`OperationType.OPTIMIZE_PDF` | 完成 |
| PDF 转 PDF/A | 需 Ghostscript，暂缓 | 中 |

### 高难度（需新依赖/新领域，不推荐本地自动化）

| 功能 | 难点 |
|---|---|
| PDF 解锁 | 需处理加密/权限，有合法边界风险 |
| PDF 加密 | pymupdf 加密 API + 密钥管理 |
| PDF 签名 | 需数字证书（PKI）与信任链 |
| PDF 标记密文 | 需 redaction，且要防底层数据残留 |
| PDF 翻译 | 需翻译引擎/API |
| 比较 PDF | 需文本 diff + 视觉 diff |
| PDF 精细压缩 | 现为基础压缩；人工级需重编码图片优化 |

## 实施优先级（已排期）

1. PDF 添加页码
2. PDF 旋转
3. PDF 裁剪
4. PDF 加水印
5. （后续评估）PDF→Markdown、PDF 转 PDF/A、修复 PDF、表单
