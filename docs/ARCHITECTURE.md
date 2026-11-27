# 文档格式转换器 · 当前架构与实现方案

> 状态：现行架构（对应 HEAD `a49f59e`，2026-11-17）
> 运行环境：Windows / Python 3.12.10 / FastAPI / 单进程 uvicorn
> 事实来源：`convert_tool/` 代码、能力矩阵实测、`README.md`、`docs/archive/CAPABILITY_AUDIT_2026-11-14.md`

---

## 1. 项目定位

本地运行的文档格式转换工具：Python 后端 + 原生 JS 单页，文件不上传云端。单机部署、并发用户 ≤5、按 CPU 逻辑核数自动推导并发上限（1–5，本机 16 核 → 5）。全部依赖单源于 `pyproject.toml`，`requirements.lock` 为实测版本快照。

## 2. 分层与依赖方向

```text
interfaces/http  →  application  →  domain
infrastructure   →  domain（实现端口）
```

- `interfaces/http/`：FastAPI app、路由、Pydantic schema、依赖注入视图、组合根 Container
- `application/`：用例编排（`use_cases/`）、上传策略、DTO、CAS 重试
- `domain/`：实体 `ConversionTask`、值对象、端口（Protocol）、异常、领域服务
- `infrastructure/`：全部外部实现——转换器、OCR、公式识别、存储、归档、探测、可观测性
- `config/`：Settings（dataclass，环境变量解析 + SSRF 校验）
- `doctor.py`：命令行环境诊断与烟雾测试

依赖规则：`domain` 不 import 任何外层；外层通过 Protocol 端口访问内层；组合根在启动时装配具体实现。

## 3. 请求链路

```text
浏览器 JS
  │ apiFetch（自动带 Bearer token）
  ▼
FastAPI middleware（request_id / 认证 / 指标 / 错误 envelope）
  │
  ├─ 同步 def 路由 → Starlette 线程池（CPU 密集任务同步执行）
  │    ├─ 上传校验：MagicNumberValidator + 100MB 单文件 / 500MB 批次上限
  │    ├─ LocalFileStorage：blob 落 storage/blobs/<uuid>.<ext>
  │    ├─ TaskRepository（json 或 sqlite，CAS version 防旧快照覆写）
  │    └─ BackgroundTasks + GatedTaskExecutor（SemaphoreGate，上限 1–5）
  │          └─ RunBatchUseCase → ConverterRegistry / OperationRegistry
  │                                 └─ 页级取消探针 + OCR + 公式链 + result 发布
  └─ 前端轮询 GET /api/tasks（800ms → 指数退避 ≤8s → 8 次失败停止）
```

任务状态：`pending → running → completed / failed / expired`，终态不可回退（`resume` 显式从 `failed` 重置为 `pending`）。取消是协作式：写 `cancel_requested` 标记，执行器在任务边界与页级循环检查。

## 4. 格式化能力 → 实现文件映射（事实：35 条转换能力 / 23 项文档操作）

所有注册集中在 `convert_tool/infrastructure/converters/factory.py`（`build_converter_registry`），探测由 `infrastructure/probers.py` 提供。可用性按运行时探测，未安装依赖的能力自动标记不可用，不阻塞其余能力。

### 4.1 图片 / PDF（PyMuPDF + Pillow）

| 转换 | 实现类 | 实现文件 | 依赖探测 | 当前可用 |
|---|---|---|---|---|
| jpg/png/webp/bmp/tiff/gif → pdf | `ImageToPdfConverter` | `converters/image.py` | PIL | ✓ |
| pdf → png（单页 PNG / 多页自动 ZIP） / tiff | `PdfToImageConverter` | `converters/pdf.py` | PyMuPDF+PIL | ✓ |
| pdf → txt | `PdfToTextConverter` | `converters/pdf.py` | PyMuPDF | ✓ |
| pdf → md（标题/列表/表格） | `PdfToMarkdownConverter` | `converters/pdf_markdown.py` | PyMuPDF | ✓ |
| pdf → xlsx（表格） | `PdfToXlsxConverter` | `converters/table.py` | PyMuPDF+openpyxl | ✓ |
| pdf → docx（扫描件自动 OCR 回退） | `PdfToDocxConverter` | `converters/pdf.py` | pdf2docx | ✗（未装 extra） |
| pdf → pptx（扫描件自动 OCR 回退） | `PdfToPptxConverter` | `converters/pdf_pptx.py` | python-pptx | ✓ |

### 4.2 Office / 文本（LibreOffice）

| 转换 | 实现类 | 实现文件 | 依赖探测 | 当前可用 |
|---|---|---|---|---|
| doc/docx/odt/rtf/xls/xlsx/ppt/pptx/txt/html → pdf | `LibreOfficeConverter` | `converters/office.py` | soffice | ✗（未装 LibreOffice） |

### 4.3 文本 / 标记（纯 Python）

| 转换 | 实现类 | 实现文件 | 依赖探测 | 当前可用 |
|---|---|---|---|---|
| docx → txt | `DocxToTextConverter` | `converters/text.py` | python-docx | ✓ |
| txt/md → docx | `TextToDocxConverter` | `converters/text.py` | python-docx | ✓ |
| md → html / txt | `MarkdownToHtmlConverter` / `MarkdownToTextConverter` | `converters/markup.py` | stdlib | ✓ |
| html → txt | `HtmlToTextConverter` | `converters/markup.py` | stdlib | ✓ |

可疑公式行写回 Word 可编辑 OMML 对象：`converters/omml.py`。

### 4.4 表格数据（openpyxl / stdlib）

| 转换 | 实现类 | 实现文件 | 依赖探测 | 当前可用 |
|---|---|---|---|---|
| xlsx → csv / json | `SpreadsheetToCsvConverter` / `SpreadsheetToJsonConverter` | `converters/spreadsheet.py` | openpyxl | ✓ |
| csv → xlsx | `CsvToXlsxConverter` | `converters/spreadsheet.py` | openpyxl | ✓ |
| json → xlsx | `JsonToXlsxConverter` | `converters/data.py` | openpyxl | ✓ |
| json ↔ csv | `JsonToCsvConverter` / `CsvToJsonConverter` | `converters/data.py` | stdlib | ✓ |

### 4.5 页面级操作（23 项）

注册于 `infrastructure/operations/factory.py`，实现在 `infrastructure/operations/handlers.py`。签名统一为 `handler(sources, target, params)`，带参操作从表单读取 `params`。界面参数定义集中在 `web/operation-fields.js`，网页版（`app.js`）与桌面版（`desktop.js`）共用同一份，`tests/test_operation_fields_shared.py` 断言其与路由 `Form` 字段一致。

| 操作 | 实现函数 | 说明 |
|---|---|---|
| `merge_pdf` | `merge_pdfs` | 合并多个 PDF |
| `split_pdf` | `split_pdf` | 逐页拆分为 ZIP |
| `compress_pdf` | `compress_pdf` | 基础压缩 |
| `images_to_pdf` | `images_to_pdf` | 多图合并为 PDF |
| `add_page_numbers` | `add_page_numbers` | 页码（位置 / 起始页） |
| `rotate_pdf` | `rotate_pdf` | 旋转 90/180/270 |
| `crop_pdf` | `crop_pdf` | 四边按百分比裁剪 |
| `add_watermark` | `add_watermark` | 45° 斜向水印，支持中文 |
| `remove_watermark` | `remove_watermark` | 去水印（`watermark_auto.py` + `image_watermark.py` 自动识别文字/图片，`text` 可强制指定） |
| `encrypt_pdf` | `encrypt_pdf` | AES-256 加密 |
| `decrypt_pdf` | `decrypt_pdf` | 凭密码移除加密 |
| `redact_pdf` | `redact_pdf` | 标记密文（底层删除） |
| `fill_pdf_form` | `fill_pdf_form` | 填写 AcroForm 字段 |
| `optimize_pdf` | `optimize_pdf` | 精细压缩（图片重采样 + sanitize） |
| `compare_pdf` | `compare_pdf` | 两 PDF 文本 diff → Markdown 报告 |
| `enhance_scan` | `enhance_scan` | 扫描件灰度 / 对比度 / 二值化 |
| `pdf_to_pdfa` | `pdf_to_pdfa` | PDF/A-2 归档（需 Ghostscript） |
| `edit_pages` | `edit_pages` | 页面删除 / 提取 / 重排（`1-3,5` 语法） |
| `smart_redact` | `smart_redact` | 自动识别证件/手机/卡号/邮箱并脱敏（含校验位） |
| `quality_report` | `compare_quality` | 原文 vs 结果的文本召回与渲染相似度报告 |
| `extract_fields` | `extract_fields` | 按发票/合同/简历模板抽取字段为 JSON |
| `invoice_ledger` | `invoice_ledger` | 批量发票 → Excel 台账（数值金额 + SUM 合计） |
| `classify_archive` | `classify_archive` | 按模板命中数分类归档为目录 ZIP + 清单 |

### 4.6 OCR 与公式识别

- OCR 引擎选择：`infrastructure/ocr/factory.py`（RapidOCR → Tesseract → Windows.Media.Ocr → 不可用），运行时探测由 `ocr/runtime.py` 单飞 + TTL 缓存；本机 `Windows.Media.Ocr`（`ocr/windows_engine.py`）可用，语言 `zh-Hans-CN`。
- 可搜索 PDF / TXT 写回：`infrastructure/ocr/writer.py`。
- 公式识别链：`infrastructure/analysis/recognizers.py`，优先级 外部 HTTP 模型(3) → 进程内 pix2tex(4) → 启发式(10) → Windows OCR(20)。pix2tex 通过 `InProcessPix2TexRecognizer` 在本进程加载一次模型；可选常驻服务 `tools/formula_service.py` 供多进程共享。评测基线见 `tools/eval_pix2tex.py`。
- 版面分析：`infrastructure/analysis/pdf_analysis.py`（文本块 / 表格 / 图片 / 页眉页脚区域，图片公式只送宽扁图、单页预算跨页共享）。

### 4.7 文档解析（结构化理解）

`infrastructure/understanding/`：`heuristic.py` 为 PDF 本地启发式实现，`http_provider.py` 为外部 AI HTTP 后端（契约 `POST {"filename","content_base64"}` → `{"page_count","provider","summary","insights","warnings"}`），`docx_provider.py` 直接读取 DOCX 的 Heading 样式与表格（精度高于 PDF 启发式）。后端通过 `formats` 声明支持的源格式，`ParseDocumentUseCase` 按文件格式路由可用后端，同格式内按注册顺序失败回退。当前支持 `pdf` / `docx`。

## 5. API 端点（17 个）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查与任务计数 |
| GET | `/api/metrics` | Prometheus 指标（免鉴权） |
| GET | `/api/transformations` | 唯一能力数据源（conversion/operation/ocr/understanding） |
| POST | `/api/conversions` | 多文件上传 + `target_format`，返回 `task_ids` |
| POST | `/api/ocr/pipeline` | OCR 流水线，返回 `task_ids` |
| POST | `/api/ocr/analyze` | 版面分析 |
| POST | `/api/ocr` | 扫描件 → 可搜索 PDF 或 TXT（同步） |
| POST | `/api/understand` | 结构化解析 |
| POST | `/api/operations` | 页面级操作 |
| GET | `/api/tasks` | 批量任务查询 |
| GET | `/api/tasks/{task_id}/result` | 结果下载 |
| POST | `/api/tasks/{task_id}/cancel` | 协作式取消 |
| POST | `/api/tasks/{task_id}/resume` | 断点续传 |
| POST | `/api/tasks/archive` | 打包下载（≤50 个 / 200MB） |
| DELETE | `/api/tasks/{task_id}` | 删除任务并回收文件 |
| DELETE | `/api/tasks` | 批量删除（`?ids=a,b`） |
| POST | `/api/understand/export` | 解析条目导出为可编辑 Word |

## 6. 状态与并发

- 任务仓储：`json` 默认（`storage/tasks.json`），`CONVERT_TASK_STORE=sqlite` 切 SQLite（首次自动迁移）。两者均用 `RLock` + `version` CAS。
- 执行器：`infrastructure/execution/gated_executor.py`，`DeferredWork` 状态机 + `SemaphoreGate`，`drain()` 供优雅关闭；所有提交路径（转换 / OCR 流水线 / 续传）统一经 `executor.deferred`。
- 单实例：`infrastructure/concurrency.py` 文件锁（`msvcrt` / `fcntl`），避免多进程同时写同一 `storage/`。
- 清理：`infrastructure/persistence/janitor.py` 守护线程按 TTL 清 blob 与过期任务元数据。

## 7. 可观测性与稳定性

- 结构化 JSON 日志（`infrastructure/observability.py`）+ `X-Request-ID`；每次启动在 `storage/logs/` 新建 `app-<时间>-<pid>.log`（`CONVERT_LOG_LEVEL=DEBUG` 打开调试日志，`CONVERT_LOG_FILE=0` 只走 stderr，`CONVERT_LOG_KEEP` 控制保留份数）。
- Prometheus 指标（`observability_metrics.py`）：请求数 / 耗时直方图 / 活跃任务 / 状态迁移；label 使用路由模板避免无界基数。
- 外部 HTTP 后端（AI 解析 / 公式模型）内置轻量熔断（`infrastructure/resilience.py`）：连续 5 次失败短路 30 秒，失败时回退本地。
- 认证：默认回环无需 token；非回环绑定强制 `CONVERT_API_TOKEN`，401 保持原 envelope（不被 500 吞）。前端 token 通过 `?token=` 初始化到 sessionStorage，所有 API 请求与结果下载均走 `apiFetch`。

## 8. 测试策略

- 单元 / 契约：领域状态机、用例编排、适配器、错误 envelope。
- 三层接口验证：同步直调路由 → 孙进程 ASGI `TestClient` 全栈 → 孙进程 `uvicorn` + `httpx` 真实 TCP。
- 移植矩阵：用孙进程模拟 1/2/4/8/16/64 核、自定义存储路径与绑定地址，剔除宿主 `CONVERT_*` 变量。
- 静态检查：`ruff check` + `ruff format --check` + `mypy`（93 源文件），三项均通过。
- 当前基线：670 passed。

## 9. 已知边界

- pix2tex 常驻约 1–2 GB 内存；低内存机器可不装 `formula` extra 或改用 `CONVERT_FORMULA_ENDPOINT` 外部服务。
- `pdf2docx` / LibreOffice 为可选 extra，未装时相应能力显示不可用，其余不受影响。
- 非 Windows 系统无 Windows.Media.Ocr，需装 Tesseract 或 RapidOCR。
- 任务取消为协作式； converter 最后一次检查后到结果发布间存在极小窗口，结果可能被发布后再标记取消（旧产物由续传清理）。
