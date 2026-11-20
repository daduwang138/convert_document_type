# 待办清单

对标 `docs/FEATURE_GAP.md` 中尚未实现的功能，按「高精度优先 + 用户价值」排序。

## ✅ 已完成

- [x] **1. PDF 转 Markdown**（补全部分项）
  - `PdfToMarkdownConverter`，注册 `pdf → md`
  - 文本按页输出，页间 `---` 分隔
  - 标题按字号相对正文识别 `#` / `##` / `###`
  - `page.find_tables()` 转 Markdown 管道表格
  - 行首符号识别为列表，相邻列表项合并为紧凑列表
  - 精度：纯文本/单栏精度高；多栏与复杂表格会退化（Markdown 表达力限制）
  - 测试：`tests/test_pdf_extras.py::test_pdf_to_markdown_*`（3 例）

- [x] **2. 比较 PDF**（新增能力）
  - `OperationType.COMPARE_PDF`，输入 2 个 PDF，输出 Markdown 报告
  - 逐页 `difflib.unified_diff`，含页数差异、有差异页数、逐页 diff 块
  - 完全相同内容时给出一致结论
  - 精度：文本层 diff 高精度；扫描件需先 OCR
  - 测试：`tests/test_pdf_extras.py::test_compare_pdf_*`（3 例）

- [x] **3. 扫描件增强**（新增能力）
  - `OperationType.ENHANCE_SCAN`
  - 2 倍渲染 → 灰度 → 自动对比度 → 可选二值化 → 输出 PDF
  - `threshold=0` 时只增强对比度不二值化
  - 精度：印刷体效果好；手写/低质量原件需调阈值
  - 测试：`tests/test_pdf_extras.py::test_enhance_scan_*`（2 例）

- [x] **4. PDF 转 PDF/A**（依赖外部工具）
  - `GhostscriptRunner` + `GhostscriptProber`（`infrastructure/external/ghostscript.py`）
  - 命令参数：`-dPDFA=2 -dPDFACompatibilityPolicy=1 -sColorConversionStrategy=RGB`
  - 未安装时能力置为不可用，并提示「需要安装 Ghostscript（gswin64c / gs）」
  - 精度：转换本身确定性；严格合规仍需 ICC 色彩配置（当前以 RGB 尽力兼容）
  - 测试：`tests/test_pdf_extras.py::test_pdfa_without_ghostscript_reports_clear_error`

## 追加完成

- [x] **5. 去除文字水印**（`REMOVE_WATERMARK`）
  - 人工输入水印文字（逗号分隔多个），逐页 `search_for` → redaction 底层删除
  - 与「标记密文」共用 `_remove_texts`；45° 斜向水印也能命中（按文本层匹配，不看渲染角度）
  - 限制：仅文字水印；图片/底纹水印无法去除；正文中相同的词会一并删除
  - 测试：`tests/test_pdf_operations.py::test_remove_*`（3 例，含加水印→去水印往返）

## 追加完成

- [x] **6. 文档解析结果导出为 Markdown / Word**
  - 解析后新增「导出 Markdown」「导出 Word」「导出 JSON」三个按钮
  - Markdown：前端按页码与类型把 insights 渲染为标题/章节/键值/表格与公式标注 + 校对备注
  - Word：新增 `POST /api/understand/export`，`ExportUnderstandingDocxUseCase` 用 python-docx 生成真 .docx（可编辑），非图片拼接
  - 解析结果记录源文件名用于导出命名
  - 测试：后端 DOCX 结构断言 + 前端 harness Markdown 采样

## 不实施（技术或合规原因）

- [x] ~~**PDF 签名**~~ — 需 CA 证书与信任链，自签证书无法律效力，本地工具不应替代
- [x] ~~**PDF 翻译**~~ — 依赖翻译引擎 + 版面重排，语义精度无法保证

## 结论

对标清单 30 项已全部处理完毕：**28 项已实现**（含 4 项本批新增），**2 项明确不实施**（签名、翻译，属合规/精度限制）。

## 备注

- 每项完成后：补测试 → 全量 `pytest` + `mypy` + `ruff` → 更新本文件状态 → 提交
- 提交信息控制在 20 字以内
