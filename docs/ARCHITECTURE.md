# 文档格式转换器 · 当前架构与实现方案

> 状态：现行架构（2026-11-29 定稿，2026-12-22 核对）。文中数字以代码实测为准，勿直接引用本文的计数作为断言。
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

进程级共享资源（RapidOCR、SLANet+ / TableFormer ONNX 会话、pix2tex 公式模型、Office 常驻宿主池、页数校验用 Office 引擎）统一归 `infrastructure/resources.py` 的 `ProcessResources` 持有：`LazyResource` 槽懒加载（成功缓存、不可用记一次后记住、异常不记忆）、`office_pool()` 托管宿主池、`close()` 关闭宿主池并释放会话，进程退出由 `atexit` 关闭；测试用 `reset_process_resources()` 或各模块的 `reset_pool()` / `reset_model()` / `reset_rapidocr_engine()` / `reset_pix2tex_model()` 隔离。

实测（2026-12-21）：`application/` 对 `infrastructure/` **零 import**，`domain/` 对其他层 **零 import**——19 个 Protocol 是这条边界的全部支撑。端口按「依赖方向」而非「实现数量」保留：删掉任何单实现端口，都会让 `application` 直接依赖 `infrastructure`。

| 层 | 职责 | 规模 |
|---|---|---|
| `domain/` | `ConversionTask` 聚合根（状态机）、值对象、19 个 Protocol、异常 | 7 文件 / 1088 行 |
| `application/` | 用例编排（转换 / 文档操作 / OCR / 流水线 / 任务生命周期）、DTO、上传策略 | 18 文件 / 1910 行 |
| `infrastructure/` | 转换器、24 项操作、OCR、存储、探测、可观测 | 155 文件 / 35891 行 |
| `interfaces/http/` | 15 个端点、组合根、错误信封 | 8 文件 / 1640 行 |
| `config/` | `Settings.from_env()`（环境变量 + SSRF 校验 + 并发推导） | 2 文件 / 258 行 |

以上规模为 2026-12-21 实测快照；新增模块后会变化，不要当作硬断言。

### 2.1 目录结构

```text
convert_tool/
├── domain/                    纯标准库，不 import 任何框架
│   ├── entities.py            ConversionTask 状态机
│   ├── value_objects.py       FileFormat / ConversionKey / OperationType / Quality
│   ├── ports.py               19 个 Protocol（依赖边界）
│   ├── exceptions.py          DomainError 子类（自动注册错误码）
│   └── services.py            ConversionPolicy
│
├── application/               只依赖 domain 端口
│   ├── dto.py                 SourceContent / OperationSnapshot
│   ├── upload.py              UploadPolicy（限额校验）
│   └── use_cases/             用例：conversion / operations / ocr /
│                              queries / deletion / expiration /
│                              cancellation / resume / recovery / transformations /
│                              task_commits（任务 CAS 公共原语）
│
├── infrastructure/            第三方库一律函数内延迟导入
│   ├── probers.py             运行时探测（5s TTL）+ all_of 组合子
│   ├── resources.py           进程级共享资源归属（Office 宿主池、RapidOCR / 表格模型懒加载槽）
│   ├── validation.py          MagicNumberValidator（文件头校验）
│   ├── image_support.py       统一图片读取入口（HEIC 注册）
│   ├── converters/            格式转换器 + factory.py 注册表 + engine.py 执行器
│   │   ├── factory.py         177 条转换能力的唯一注册点
│   │   ├── registry.py        ConverterRegistry（按 key 索引 + 探针叠加）
│   │   ├── image*.py          图片互转 / 图片→PDF / 截图表格→Excel
│   │   ├── office_image.py    Word/Excel/PPT→图片（两段式：先 PDF 再逐页渲染）
│   │   ├── pdf_html.py        PDF→HTML（语义排版 / 绝对定位保真双模式）
│   │   ├── markdown_ast.py    Markdown→JSON(AST) / LaTeX
│   │   ├── spreadsheet_html.py Excel→HTML（合并单元格/样式/多 sheet）
│   │   ├── markdown_pdf.py    md→pdf（PyMuPDF Story）
│   │   ├── docx_pdf.py        docx→pdf（LibreOffice / WPS / Office 优先 + 内置兜底）
│   │   └── fidelity/          PDF→Word 保真链（17 pass）：docx_layout_fidelity.py 门面 +
│   │                          docx_{formula_text,formula_fixed,formula_ocr,tables,figures,titles}.py、
│   │                          table_rules.py（按源框线校正边框虚实/显隐与逻辑行）；
│   │                          flow_lines.py 门面 + flow_{source,match,paragraph,body,tables}.py
│   ├── operations/            24 项文档操作
│   │   ├── factory.py         注册表构建
│   │   ├── registry.py        OperationRegistry（run / run_paths）
│   │   ├── params.py          11 个冻结参数值对象（from_mapping 边界校验）
│   │   └── pages / optimize / security / compare / extraction*.py  各家族 handler
│   ├── ocr/                   RapidOCR → Tesseract → Windows OCR 三级回退
│   ├── analysis/              版面分析、公式识别
│   ├── persistence/           LocalFileStorage、JSON/SQLite 任务仓储、janitor
│   ├── execution/             GatedTaskExecutor、SemaphoreGate、SingleInstanceGuard
│   ├── tables/                表格识别（行聚类 + 列投影）
│   └── external/              LibreOffice / Office COM / Ghostscript 子进程
│
├── interfaces/http/
│   ├── container.py           唯一组合根
│   ├── routers.py             15 个端点
│   ├── form_params.py         表单参数 schema（操作参数 / 图片导出选项白名单）
│   ├── app.py                 create_app：异常注册、请求 ID、生命周期
│   └── dependencies.py        ReadDep / WorkDep / TaskControlDep / ArchiveDep
│
├── config/settings.py         Settings.from_env()
└── cli.py                     convert / ops / batch / info

web/                           原生 HTML/CSS/JS，无构建
├── core.js                    纯逻辑内核（文案、别名、阈值、任务视图模型）
├── operation-fields.js        操作参数 schema
├── app-core.js                页面公共层（请求与启动、状态/DOM 引用、通用工具）
├── app-convert.js             格式转换工作区
├── app-tasks.js               任务列表与轮询
├── app-operations.js          文档操作工作区
├── app-capabilities.js        能力中心
├── app.js                     页面入口（页签、全局事件与初始化）
└── style.css / index.html
```

前端按视图拆分为 `app-*.js` 经典脚本，共享全局词法环境，由 `index.html` 按 `operation-fields.js → core.js → app-core.js → app-convert.js → app-tasks.js → app-operations.js → app-capabilities.js → app.js` 的顺序加载；`app.js` 只保留页签、全局事件绑定与 `bootstrap()` 启动，静态契约测试统一经 `tests/conftest.py::web_app_source()` 按加载顺序拼接校验。

## 3. 请求链路

```text
浏览器 JS
  │ apiFetch（自动带 Bearer token）
  ▼
FastAPI middleware（request_id 校验 / 认证 / Origin / 指标 / 错误 envelope）
  │
  ├─ UploadBodyLimitMiddleware（ASGI 实际接收字节计数，含分块上传，超限 413）
  ├─ 同步 def 路由 → Starlette 线程池（CPU 密集任务同步执行；OCR/分析同步路由经 asyncio.to_thread）
  │    ├─ 上传校验：Content-Length 预检 + MagicNumberValidator + 单文件/批次上限
  │    ├─ LocalFileStorage：blob 落 storage/blobs/<uuid>.<ext>
  │    ├─ TaskRepository（默认 sqlite，CAS version 防旧快照覆写）
  │    └─ BackgroundTasks + GatedTaskExecutor（SemaphoreGate，上限 1–5）
  │          └─ RunBatchUseCase → ConverterRegistry / OperationRegistry
  │                                 └─ 页级取消探针 + OCR + 公式链 + result 发布
  └─ 前端轮询 GET /api/tasks（800ms → 指数退避 ≤8s → 8 次失败停止）
```

任务状态：`pending → running → completed / failed / expired`，终态不可回退（`resume` 显式从 `failed` 重置为 `pending`）。取消是协作式：写 `cancel_requested` 标记，执行器在任务边界与页级循环检查。

### 3.1 格式转换主链路

```text
POST /api/conversions (files, target_format)
   ▼
routers.create_conversions
   │ 1. _ensure_queue_capacity(executor)            队列满则 429
   │ 2. _collect_sources(files, upload_policy)      收集大小 + 上传限额校验（文件头校验在落盘时）
   │ 3. FileFormat(target_format)                   规范化（heif→heic 等别名）
   │ 4. create_batch.execute(sources, target)       建 PENDING 任务
   │ 5. background_tasks.add_task(
   │        executor.deferred(→ run_batch.execute_batch(ids), gated=False))
   ▼
GatedTaskExecutor.deferred                          批次登记不占槽位，排队计数仍含该批
   ▼
RunBatchUseCase.execute_batch(ids)                  批内守护线程并行（CONVERT_BATCH_TASK_WORKERS）
   │ 每个任务 executor.run(...) → SemaphoreGate    闸门按任务计数，上限 1–5
   ▼
ExecuteConversionUseCase.execute(task_id)
   │ tasks.get(task_id)                             TaskRepository 端口
   │ pending → running（CAS 更新，version 递增）
   │ runner.run(task)                               ConversionRunner 端口
   ▼
LocalConversionRunner.run(task)                     ← converters/engine.py
   │ key = ConversionKey(源格式, 目标格式)
   │ converter = registry.resolve(key)              探测不通过抛 UnsupportedConversionError
   │ storage.allocate_result(...)                   分配结果 blob
   │ context = ConversionContext(key, src, dst, should_abort)
   ▼
converter.convert(context)                          具体转换器，只关心文件路径
   │ 例：PillowImageConverter
   │   open_image(path)        ← image_support 统一入口（HEIC 注册）
   │   exif_transpose → 多帧则打包 ZIP
   │   return ".zip" | None    ← 返回实际扩展名
   ▼
回到 LocalConversionRunner
   │ storage.validate_result(allocated)             空文件/缺失则回收
   │ actual_extension != 目标 → _publish_renamed()  PDF 多页转 PNG 自动变 ZIP
   │ storage.publish_result(...)                    生成 BlobRef
   ▼
任务置 completed；前端每 800ms 轮询 GET /api/tasks
```

关键机制：

- **取消是协作式**：`should_abort` 闭包传入 context，转换器在页级/帧级循环调 `context.abort_if_requested()`。外部子进程（LibreOffice / Ghostscript）无法中途打断。
- **CAS 更新**：`tasks.update(task, expected_version=...)`，冲突不算业务失败，用例重取最新态重放终态。
- **扩展名协商**：converter 返回 `.zip` 时由 runner 改名发布，PDF 多页转 PNG 走的就是这条路径。

### 3.2 文档操作链路

```text
POST /api/operations (files, operation, ...Form 参数)
   ▼
routers.run_operation
   │ submit_operation → OperationTaskUseCase.create
   │   ensure_operation_accepts(capability, names)    准入校验（CLI 复用同一函数）
   │   validate_operation_params(operation, params)   提交边界参数校验（非法 400，不落盘）
   │   store_uploads → ConversionTask.create(operation, operation_params, inputs, kind=OPERATION)
   │   return BatchResponse(task_ids=[task_id])       与格式转换一致的提交语义
   │ background_tasks → executor.deferred(OperationTaskUseCase.execute)
   ▼
OperationTaskUseCase.execute
   │ require(operation) → allocate_result → CAS start
   │ OperationRegistry.run(operation, input_documents, ref, params)
   │   capability = require(operation)                探针叠加可用性
   │   handler = _handlers[operation]
   │   opts = RotateParams.from_mapping(params)       边界一次性解析 + 钳位 + 校验
   │   if angle % 90: raise InvalidOperationInputError
   │ 内部只读 opts.angle，不再碰字符串参数袋
   ▼
validate_result → publish_result（结果名改为 capability.result_name）
   │ CAS complete_stage("execute") + complete(result) → COMPLETED
   │ 失败/取消：释放未被采纳的结果，CAS 收敛为 FAILED（取消错误码 task_cancelled）
   ▼
前端每 800ms 轮询 GET /api/tasks；/api/tasks/{id}/resume 按 snapshot.kind 分派执行器（conversion / operation / ocr_pipeline）
```

文档操作与格式转换共用同一任务模型：任务以 `TaskKind` 区分转换 / 文档操作 / OCR 流水线，并记录 `operation` / `operation_params` / `inputs`（多文件操作的完整输入），可取消、可续传、进任务历史；参数值对象由 `validate_operation_params` 在提交/CLI 边界一次性校验。`RunDocumentOperationUseCase` 保留为同步执行入口（CLI 与测试复用），HTTP 路由只走后台任务。

### 3.3 能力探测与注册

```text
build_converter_registry()              build_operation_registry()
   │ 构造探针（probers.py）                  │  pymupdf / pil / openpyxl
   │  pil / pymupdf / heic / ...             │
   │  组合：all_of(pil, heic)                │
   ▼                                         ▼
ConverterRegistry(registrations, probers)   OperationRegistry(...)
   │ _effective(registration)               │ _effective(capability)
   │   prober() → 5s TTL 缓存               │   同上
   │   replace(reg, available, reason)      │
   ▼                                         ▼
GET /api/transformations  ← 合并 conversion + operation + ocr
   ▼
前端 splitCapabilityView() → 目标格式卡片 / 分类操作列表 / 能力中心
```

这是「缺依赖仍能启动」的实现基础：第三方库全部函数内延迟导入，探测失败只把该能力标为不可用。运行期装好依赖无需重启（TTL 5 秒后自动生效）。

### 3.4 两种入口如何复用同一套能力

```text
        ┌──────────────────┬──────────────────┐
        │ main.py          │ cli.py           │
        │ uvicorn + 浏览器  │ 无 HTTP           │
        └────────┬─────────┴────────┬─────────┘
                 │                  │
              HTTP               直接装配
                 │                  │
                 └────────┬─────────┘
                          ▼
                create_app(settings) → Container
                          ▼
        同一套 registry / probers / use_cases / 校验规则
```

双击 `run.bat`（或打包后的 `文档转换服务.exe`）启动本地服务，服务就绪后自动打开浏览器访问 `http://127.0.0.1:<port>/`；CLI 入口直接装配同一套能力，不经 HTTP。

## 4. 格式化能力 → 实现文件映射（事实：177 条转换能力 / 24 项文档操作）

所有注册集中在 `convert_tool/infrastructure/converters/factory.py`（`build_converter_registry`），探测由 `infrastructure/probers.py` 提供。可用性按运行时探测，未安装依赖的能力自动标记不可用，不阻塞其余能力。

### 4.1 图片 / PDF（PyMuPDF + Pillow）

| 转换 | 实现类 | 实现文件 | 依赖探测 | 当前可用 |
|---|---|---|---|---|
| jpg/png/webp/bmp/tiff/gif → pdf | `ImageToPdfConverter`（JPEG/PNG/BMP/GIF/TIFF/JPX/JP2 原图位流直嵌；WEBP 等 PyMuPDF 不认的容器先经 Pillow 转 PNG 位流；多帧逐页） | `converters/image.py` | PyMuPDF + PIL | ✓ |
| heic/heif → pdf | `ImageToPdfConverter`（HEIC 先解码为 PNG，其余位流直嵌） | `converters/image.py` | PyMuPDF + PIL + pillow-heif | ✓ |
| png/jpg/bmp/tiff/webp/gif/ico/avif/heic 互转（72 方向，含像素格式导出选项）；psd 合并图导出（9 栅格 + PDF） | `PillowImageConverter` | `converters/image_formats.py`（16-bit 编码 `image_pixel_codecs.py`，内嵌 ICC `icc_profiles.py`） | PIL + 内置编码器 + pillow-heif 编码 | ✓ |
| heic/heif → png/jpg/bmp/tiff/webp/gif/ico | `PillowImageConverter` | `converters/image_formats.py` | PIL + pillow-heif | ✓ |
| png/jpg/bmp/tiff/webp → xlsx（表格截图） | `ImageTableToXlsxConverter`（1x + 1.5x 双遍 OCR 按框重叠合并补漏，如单字序号；`normalize_text` 去中文缝隙） | `converters/image_table.py`、`tables/image_table.py` | 运行时 OCR + openpyxl | ✓ |
| heic/heif → xlsx（表格截图） | `ImageTableToXlsxConverter`（同上） | `converters/image_table.py`、`tables/image_table.py` | 运行时 OCR + openpyxl + pillow-heif | ✓ |
| pdf → png（单页 PNG / 多页自动 ZIP） / tiff / jpg / jp2 | `PdfToImageConverter`（`_encode_page`：PNG 直取、JPEG quality=90 无抽样、JP2 默认无损） | `converters/pdf.py` | PyMuPDF+PIL | ✓ |
| pdf → txt | `PdfToTextConverter` | `converters/pdf.py` | PyMuPDF | ✓ |
| pdf → md（标题/列表/表格，默认文档模型渲染；`CONVERT_PDF_MARKUP_ENGINE=classic` 回退旧链路） | `PdfToMarkdownConverter` | `converters/pdf_markdown.py` | PyMuPDF | ✓ |
| pdf → xlsx（表格） | `PdfToXlsxConverter` | `converters/table.py` | PyMuPDF+openpyxl | ✓ |
| pdf → docx（扫描件自动 OCR 回退） | `PdfToDocxConverter`（`_collect_facts` → `fidelity/decision.py::decide` 纯函数定路线 → `_run_plan` 执行；>30 页按页切片多进程并行 → `merge_docx` zip 级合并 → `FidelityChain` 一次加载/一次落盘） | `converters/pdf.py`、`converters/docx_chunks.py`、`converters/fidelity/decision.py`、`converters/fidelity/chain.py`、`converters/docx_session.py` | pdf2docx | ✗（未装 extra） |
| pdf → pptx（扫描件自动 OCR 回退） | `PdfToPptxConverter` | `converters/pdf_pptx.py` | python-pptx | ✓ |

### 4.2 Office / 文本 / 标记 → PDF

| 转换 | 实现类 | 实现文件 | 依赖探测 | 当前可用 |
|---|---|---|---|---|
| doc/rtf/xls/xlsx/ppt/pptx → pdf | `LibreOfficeConverter` + `OfficeEngine`（LibreOffice / WPS / Microsoft Office 任一条） | `converters/office.py`、`external/office_engine.py` | `soffice` 或 Office COM ProgID | ✓（本机走 Microsoft Office COM） |
| ods → xlsx / csv | `OdsToXlsxConverter` / `OdsToCsvConverter`（解析 `content.xml` 多工作表、类型、合并单元格） | `converters/odf.py` | Python 标准库 + openpyxl | ✓ |
| odp → pptx | `OdpToPptxConverter`（按页把 draw:frame 转可编辑文本框） | `converters/odf.py` | Python 标准库 + python-pptx | ✓ |
| odt → pdf | `OdtToPdfConverter`（LibreOffice → **仅真 Microsoft Word COM**（`is_wps` 排除 WPS，WPS 打开 .odt 会挂起）→ 解析 `content.xml` 转 DOCX 后内置排版） | `converters/odt_pdf.py` | Python 标准库 + python-docx + PyMuPDF（无 Office 也可用） | ✓ |
| docx → pdf | `DocxToPdfConverter`（`OfficeEngine` 优先，否则内置渲染） | `converters/docx_pdf.py` | python-docx + PyMuPDF | ✓ |
| html / txt → pdf | `HtmlToPdfConverter` / `TextToPdfConverter`（LibreOffice 时高保真，否则 PyMuPDF Story；排版前去掉 `<script>/<style>/<noscript>/<link>`，否则整站页会中途截断） | `converters/markdown_pdf.py` | PyMuPDF | ✓ |
| docx / pptx / ppt / xlsx / xls → png / jpg | `OfficeToImageConverter` / `SpreadsheetToImageConverter`（两段式：先排版 PDF 再逐页渲染；进度按 60% / 40% 分配） | `converters/office_image.py` | 同 → pdf 的探测 + PyMuPDF | ✓（docx 有内置兜底，Excel/PPT 缺套件时明确报错） |

**Office 导出的选路顺序**：`OfficeEngine.convert_to` 先用 LibreOffice（版式还原最完整），失败或未安装时退到本机 WPS / Microsoft Office 的 COM 导出（`external/office_com.py`），两者都没有才由调用方降级到内置排版。COM 这条路径**不引入 Python 依赖**：探测用 `winreg` 读 `HKCR\<ProgID>\CLSID`（`Word.Application`/`KWPS.Application`、`Excel.Application`/`KET.Application`、`PowerPoint.Application`/`KWPP.Application`），转换时生成一段带 UTF-8 BOM 的 `.ps1`（PowerShell 5.1 只认 BOM）交给 `powershell.exe`，Word 走 `ExportAsFixedFormat`、Excel 走 `ExportAsFixedFormat(0)`、PowerPoint 走 `SaveAs(..., 32)`。

两个实现细节决定了这条路径稳不稳：① Office 在导出完成后释放 COM 常抛 `0x800706BE`（RPC 失败），所以**以产物文件为准**而不是退出码；② 清理阶段（`Close`/`Quit`）的错误全部 `try{}catch{}` 吞掉，不让它把已成功的导出判成失败。已知边界：加密文件会让 Office 弹密码框并卡到 180 秒超时（报错提示先解密）；非 Windows 与未装套件的机器直接判不可用。WPS 会把 `Word.Application` 也注册到 `wps.exe /Automation`，`office_com._progid_is_wps()` 读 `CLSID\LocalServer32` 可执行路径区分真 Word 与 WPS；`odt → pdf` 据此跳过 WPS（WPS 的 `Documents.Open(.odt)` 会挂起）。

`xlsx → html` 用 `openpyxl.utils.get_column_letter` 算列宽（首行落在合并区时 `MergedCell` 没有 `column_letter`）；`xlsx → json` 单表输出二维数组、多表输出 `{表名: 二维数组}`，`xlsx → csv/tsv` 只导出活动工作表（文本表格单表语义）；XLSX 读取同时打开缓存值视图与公式视图，无缓存值的公式单元格回退为公式文本，避免程序生成但未计算的工作簿静默丢公式；CSV 与 TSV 转换器按源/目标格式切换逗号或制表符分隔；YAML 使用 `safe_load/safe_dump` 并复用 JSON 表格化行模型；通用 XML 使用 ElementTree 转数据树（属性加 `@`、重复子元素聚合、拒绝 DTD）；DOCM/XLSM/PPTM/PPSX 等 OOXML 扩展名在 `FileFormat` 层归一到 DOCX/XLSX/PPTX 引擎。

### 4.3 文本 / 标记（纯 Python）

| 转换 | 实现类 | 实现文件 | 依赖探测 | 当前可用 |
|---|---|---|---|---|
| docx → txt | `DocxToTextConverter`（含页眉/页脚文字，页眉居前页脚居后） | `converters/text.py` | python-docx | ✓ |
| docx → md / html（标题/列表/表格；正文为空时用页眉/页脚兜底） | `DocxToMarkdownConverter` / `DocxToHtmlConverter` | `converters/docx_markup.py` | python-docx | ✓ |
| txt/md → docx | `TextToDocxConverter` | `converters/text.py` | python-docx | ✓ |
| md → html / txt | `MarkdownToHtmlConverter` / `MarkdownToTextConverter` | `converters/markup.py` | stdlib | ✓ |
| md → pdf（Story 内置排版，中文/分页/文本层） | `MarkdownToPdfConverter` | `converters/markdown_pdf.py` | PyMuPDF | ✓ |
| html → txt | `HtmlToTextConverter` | `converters/markup.py` | stdlib | ✓ |
| md → json（AST，带源码行号） | `MarkdownToJsonConverter` | `converters/markdown_ast.py` | stdlib | ✓ |
| md → latex（`.tex`，中文自动 ctexart） | `MarkdownToLatexConverter` | `converters/markdown_ast.py` | stdlib | ✓ |
| xlsx → html（合并单元格/样式/多 sheet） | `SpreadsheetToHtmlConverter` | `converters/spreadsheet_html.py` | openpyxl | ✓ |
| pdf → html（语义 / 保真双模式；语义模式默认文档模型渲染，`CONVERT_PDF_MARKUP_ENGINE=classic` 回退旧链路） | `PdfToHtmlConverter`（`CONVERT_PDF_HTML_MODE`） | `converters/pdf_html.py` | PyMuPDF | ✓ |
| 混合合并（Word/PPT/Excel/图片/PDF → PDF） | `merge_documents` | `operations/merge.py` | PyMuPDF + 套件 | ✓ |
| 多图合成一张（网格/纵向/横向） | `image_collage` | `operations/merge.py` | Pillow | ✓ |

可疑公式行写回 Word 可编辑 OMML 对象：`converters/omml.py`。

### 4.4 表格数据（openpyxl / stdlib）

| 转换 | 实现类 | 实现文件 | 依赖探测 | 当前可用 |
|---|---|---|---|---|
| xlsx → csv / json | `SpreadsheetToCsvConverter` / `SpreadsheetToJsonConverter` | `converters/spreadsheet.py` | openpyxl | ✓ |
| csv → xlsx | `CsvToXlsxConverter` | `converters/spreadsheet.py` | openpyxl | ✓ |
| json → xlsx | `JsonToXlsxConverter` | `converters/data.py` | openpyxl | ✓ |
| json ↔ csv | `JsonToCsvConverter` / `CsvToJsonConverter` | `converters/data.py` | stdlib | ✓ |

### 4.5 页面级操作（24 项，按 7 类分组）

注册于 `infrastructure/operations/factory.py`，实现按家族拆在 `infrastructure/operations/` 下（`pages.py` / `optimize.py` / `security.py` / `compare.py` / `extraction_ops.py` 等）。签名统一为 `handler(sources, target, params)`；带参操作先用 `params.py` 的值对象 `from_mapping` 在边界一次性解析校验，内部只读字段。界面参数定义集中在 `web/operation-fields.js`，浏览器页面（`web/app-*.js`）使用这一份，`tests/test_operation_fields_shared.py` 断言其与路由 `Form` 字段一致。

同类能力在**注册层**合并为复合操作，用 `action` / `mode` 分流到具体实现函数——界面上的操作数对齐「用户想做的事」，而不是与实现函数一一对应。

| 分组 | 操作 | 分流参数 | 实现函数 |
|---|---|---|---|
| 页面与版面 | `manage_pages` | `action=merge\|extract\|delete\|reorder\|insert_blank\|remove_blank\|nup\|poster\|deskew\|toc`、`pages`、`count`、`per_sheet`、`rows`/`cols`/`overlap_mm`、`toc` | `manage_pages` → `merge_pdfs` / `edit_pages`（含插空白页、清空白页、N-up、海报打印、扫描页自动纠偏、书签编辑） |
| 页面与版面 | `split_pdf` | — | `split_pdf`（逐页 ZIP） |
| 页面与版面 | `rotate_pdf` | — | `rotate_pdf` |
| 页面与版面 | `crop_pdf` | — | `crop_pdf` |
| 页面与版面 | `add_page_numbers` | — | `add_page_numbers` |
| 页面与版面 | `add_watermark` | — | `add_watermark` |
| 页面与版面 | `images_to_pdf` | — | `images_to_pdf` |
| 页面与版面 | `merge_documents` | `bookmarks` | `merge_documents`（Word/PPT/Excel/图片/PDF → 一份 PDF，每份一个书签） |
| 页面与版面 | `merge_documents_images` | `format=png\|jpg`、`dpi`、`quality` | `merge_documents_images`（同一页序逐页出图，打包 ZIP；与 `merge_documents` 共用 `_merge_to_pdf`） |
| 页面与版面 | `merge_word` | — | `merge_word_documents`（多份 .docx/.doc/.rtf → 可编辑 .docx） |
| 页面与版面 | `merge_presentations` | — | `merge_presentations`（多份 .pptx/.ppt → 可编辑 .pptx） |
| 图片处理 | `image_collage` | `layout=grid\|vertical\|horizontal`、`columns`、`gap`、`background` | `image_collage` |
| 压缩与归档 | `pdf_optimize` | `mode=basic\|strong\|pdfa\|enhance` | `pdf_optimize` → `compress_pdf` / `optimize_pdf` / `pdf_to_pdfa` / `enhance_scan` |
| 安全与表单 | `pdf_password` | `action=encrypt\|decrypt` | `pdf_password` → `encrypt_pdf` / `decrypt_pdf` |
| 安全与表单 | `content_cleanup` | `mode=watermark\|text\|sensitive` | `content_cleanup` → `remove_watermark` / `redact_pdf` / `smart_redact` |
| 安全与表单 | `fill_pdf_form` | — | `fill_pdf_form` |
| 内容编辑 | `pdf_edit_text` | — | `edit_pdf_text`（查找替换，继承字号/颜色，近似等长） |
| 内容编辑 | `pdf_edit_content` | `action=update_text\|delete_text\|replace_image\|insert_image\|signature\|annotate\|flatten_annotations\|add_form_field\|update_form_field`、`fit=shrink\|keep\|overflow`、`page`、`rect`、`x`/`y`/`width`/`anchor`、`style`、`content`、`field_name`/`field_value`/`field_type` | `edit_pdf_content`（块级编辑：改字/删字/换图/贴图/签名图/批注/批注扁平化/表单字段创建编辑；前 1 个文件为 PDF，换图/贴图/签名图第 2 个文件为图片素材；擦除时保留矢量线稿，长文本按 `fit` 缩字号塞回原框） |
| 内容编辑 | `pdf_annotations` | `pages`（可选，页码表达式） | `export_annotations`（批注清单导出 JSON：页码/xref/类型/坐标/内容/作者/主题/透明度/颜色） |
| 比较与分析 | `pdf_compare` | `mode=diff\|score` | `pdf_compare` → `compare_pdf` / `compare_quality` |
| 比较与分析 | `pdf_outline` | — | `generate_outline`（标题层级 + 页码 → Markdown） |
| 数据抽取 | `extract_fields` | — | `extract_fields` |
| 数据抽取 | `invoice_ledger` | — | `invoice_ledger` |
| 数据抽取 | `classify_archive` | — | `classify_archive` |

去水印的自动识别实现在 `watermark_auto.py`（跨页重复文本 + 调用 `image_watermark.py` 的小图聚类），`text` 可强制指定水印文字。PDF/A 依赖 Ghostscript，缺依赖时在 `pdf_optimize` 执行期报错说明，不再单列为不可用能力。

### 4.6 OCR 与公式识别

- OCR 引擎选择：`infrastructure/ocr/factory.py`（RapidOCR → Tesseract → Windows.Media.Ocr → 不可用），运行时探测由 `ocr/runtime.py` 单飞 + TTL 缓存；本机 `Windows.Media.Ocr`（`ocr/windows_engine.py`）可用，语言 `zh-Hans-CN`。
- 可搜索 PDF / TXT 写回：`infrastructure/ocr/writer.py`。
- 公式识别链：`infrastructure/analysis/recognizers.py`，优先级 外部 HTTP 模型(3) → 进程内 pix2tex(4) → 启发式(10) → Windows OCR(20)。pix2tex 通过 `InProcessPix2TexRecognizer` 在本进程加载一次模型；可选常驻服务 `tools/formula_service.py` 供多进程共享。评测基线见 `tools/eval_pix2tex.py`。
- 版面分析：`infrastructure/analysis/pdf_analysis.py`（文本块 / 表格 / 图片 / 页眉页脚区域，图片公式只送宽扁图、单页预算跨页共享）。

## 5. API 端点（15 个）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查与任务计数（仓储级状态统计） |
| GET | `/api/metrics` | Prometheus 指标（未配置 token 时免鉴权） |
| GET | `/api/transformations` | 唯一能力数据源（conversion/operation/ocr） |
| POST | `/api/conversions` | 多文件上传 + `target_format`，返回 `task_ids` |
| POST | `/api/ocr/pipeline` | OCR 流水线，返回 `task_ids`（失败 / 取消后可续传） |
| POST | `/api/ocr/analyze` | 版面分析 |
| POST | `/api/ocr` | 扫描件 → 可搜索 PDF 或 TXT（同步） |
| POST | `/api/operations` | 文档操作：提交时校验参数，非法 400；成功返回 `task_ids` |
| GET | `/api/tasks` | 批量任务查询；响应含 PDF→Word 产物形态摘要字段（`artifact_kind` 等） |
| GET | `/api/tasks/{task_id}/result` | 结果下载 |
| POST | `/api/tasks/{task_id}/cancel` | 协作式取消 |
| POST | `/api/tasks/{task_id}/resume` | 断点续传（转换 / 文档操作 / OCR 流水线） |
| POST | `/api/tasks/archive` | 打包下载（≤50 个 / 200MB） |
| DELETE | `/api/tasks/{task_id}` | 删除任务并回收文件 |
| DELETE | `/api/tasks` | 批量删除（`?ids=a,b`） |

## 6. 状态与并发

- 任务仓储：`sqlite` 默认（`storage/tasks.sqlite3`）；`CONVERT_TASK_STORE=json` 已弃用，仅为兼容旧配置保留（启动时打印弃用告警，后续版本移除），切回 `sqlite` 后首次启动自动迁移 `tasks.json`（逐条判重、可续迁）。两者均用 `RLock` + `version` CAS，新代码统一使用 `SqliteTaskRepository`；`status_counts` / `list_active` / `terminal_versions_before` / `completed_since` 供健康检查与清理轻量查询，`purge_terminal_versions` 提供 id+version+终态条件删除。
- 执行器：`infrastructure/execution/gated_executor.py`，`DeferredWork` 状态机 + `SemaphoreGate`，`drain()` 供优雅关闭；所有提交路径（转换 / 文档操作 / OCR 流水线 / 续传）统一经 `executor.deferred`。批内并行使用守护线程（`ExecuteConversionUseCase._execute_parallel`），关闭超时后不阻塞解释器退出；同步 OCR/分析路由经 `asyncio.to_thread` 脱离 anyio 线程池，并对队列不满时返回 429。
- 单实例：`infrastructure/concurrency.py` 文件锁（`msvcrt` / `fcntl`），避免多进程同时写同一 `storage/`。
- 清理：`infrastructure/persistence/janitor.py` 守护线程按 TTL 清 blob 与过期任务元数据。

## 7. 可观测性与稳定性

- 结构化 JSON 日志（`infrastructure/observability.py`）+ `X-Request-ID`（客户端传入仅接受 `[A-Za-z0-9._-]{1,64}`，否则重新生成）；每次启动在 `storage/logs/` 新建 `app-<时间>-<pid>.log`（`CONVERT_LOG_LEVEL=DEBUG` 打开调试日志，`CONVERT_LOG_FILE=0` 只走 stderr，`CONVERT_LOG_KEEP` 控制保留份数）。
- Prometheus 指标（`observability_metrics.py`）：请求数 / 耗时直方图 / 活跃任务 / 状态迁移；label 使用路由模板避免无界基数。
- 外部 HTTP 公式模型后端内置轻量熔断（`infrastructure/resilience.py`）：连续 5 次失败短路 30 秒，失败时回退本地。
- 认证：默认回环无需 token；非回环绑定强制 `CONVERT_API_TOKEN`，401 保持原 envelope（不被 500 吞）。前端 token 通过 `?token=` 初始化到 sessionStorage，所有 API 请求与结果下载均走 `apiFetch`。
- 上传限额：ASGI `UploadBodyLimitMiddleware` 按实际接收字节计数（含 chunked），超限在解析 multipart 前返回 413；CSV/Excel 导出经 `csv_safety` 中和公式触发文本。

## 8. 测试策略

- 单元 / 契约：领域状态机、用例编排、适配器、错误 envelope。
- 三层接口验证：同步直调路由 → 孙进程 ASGI `TestClient` 全栈 → 孙进程 `uvicorn` + `httpx` 真实 TCP。
- 移植矩阵：用孙进程模拟 1/2/4/8/16/64 核、自定义存储路径与绑定地址，剔除宿主 `CONVERT_*` 变量。
- 静态检查：统一入口 `py -3.12 -m tools.dev`（`quick` 按改动选关联测试，`full` 等价 CI 全量门禁，`fix` 自动修复）；`ruff check` + `ruff format --check` + `mypy`（196 源文件）均通过，pre-commit 调用 `quick --staged`、CI 调用 `full`。
- 当前基线：**1949 passed, 2 skipped**（2026-12-22 `py -3.12 -m tools.dev full` 实测；数字会随用例增减变化）。
- 性能基线：`py -3.12 -m tools.bench_perf`（页数守护后 100 页 PDF→Word 本轮复测 25.32 s、此前 23.79 s；61/61/68 页公开样本折算 23.62/18.08/14.56 s；图册/矢量密集 `arxiv_cs_lg_02` 54 页本轮 **26.19–27.81 s**（密集长文档直走固定版式 + 固定版式/公式还原复用一次 PDF 文本提取；同机优化前 63.73 s→单次核验 57.22 s→本轮达标）；固定版式落版图片/SHA1/字体映射提速后历史 arxiv 端到端 42.93–44.05 s，详见 `docs/baselines/perf_20261217_page_guard.md`、`docs/baselines/perf_20261217_fixed_layout_fastpath.md`）。

## 9. 已知边界

- pix2tex 常驻约 1–2 GB 内存；低内存机器可不装 `formula` extra 或改用 `CONVERT_FORMULA_ENDPOINT` 外部服务。
- `pdf2docx` / LibreOffice 为可选 extra，未装时相应能力显示不可用，其余不受影响。
- Office → PDF 的三条路径（LibreOffice、WPS / Microsoft Office 的 COM 导出、内置排版）互不依赖：任一条可用即可输出，全缺时能力标不可用。COM 路径在加密文件上会等到超时，报错文案提示先解密。
- 非 Windows 系统无 Windows.Media.Ocr，需装 Tesseract 或 RapidOCR。
- 任务取消为协作式； converter 最后一次检查后到结果发布间存在极小窗口，结果可能被发布后再标记取消（旧产物由续传清理）。

## 10. 快速上手

按此顺序读，30 分钟可建立完整心智：

1. `domain/value_objects.py` — 认清 `FileFormat` / `ConversionKey` / `Quality`
2. `interfaces/http/container.py` — 装配全景，依赖怎么接起来
3. `infrastructure/converters/factory.py` — 177 条能力长什么样
4. `infrastructure/converters/engine.py` — 一条转换的完整生命周期（最短路径）
5. `infrastructure/operations/params.py` — 参数边界校验的范式
6. `web/core.js` — 浏览器页面共用的纯逻辑

### 10.1 新增能力的落点

| 要做的事 | 改哪里 |
|---|---|
| 新增格式转换 | 写 `infrastructure/converters/xxx.py` 实现 `convert(context)`，在 `converters/factory.py` 加 `register(...)` 并给 `prober` |
| 新增文档操作 | `params.py` 加参数值对象 → 写 handler → `operations/factory.py` 注册能力/处理器/探针 → 路由加 `Form` 参数 → `web/operation-fields.js` 加字段 |
| 新增 OCR 后端 | 实现 `OcrEngine`，在组合根插到回退链上 |

前端与接口层通常无需改动——能力会自动出现在 `/api/transformations` 与能力中心。

### 10.2 必读约束

- **单进程单实例**：启动时对 `storage/instance.lock` 加文件锁，重复启动直接退出。多实例必须各自配 `CONVERT_STORAGE_DIR`。
- **非回环绑定强制 token**：`CONVERT_HOST` 不是 `127.0.0.1` 时必须设 `CONVERT_API_TOKEN`，否则启动失败。
- **能力注册唯一入口**：`converters/factory.py::build_converter_registry` 与 `operations/factory.py::build_operation_registry`。
- **改前端静态资源必须递增 `index.html` 的 `?v=N`**，否则浏览器沿用缓存，表现为「功能像没上线」。
- **测试环境限制**：`test_asgi_e2e.py` / `test_tcp_e2e.py` 在工具启动的进程里自动 skip，不要为了让它们「通过」改成假断言；前端真实渲染测试 `tests/test_frontend_render.py` 找不到浏览器时同样 skip。

### 10.3 启动器与打包版运行时

`main.py` 是源码运行与打包版共用的唯一入口，启动顺序固定：

1. 冻结版先用 UDP 对替换 `socket.socketpair`（`_patch_frozen_socketpair`），避开 Windows 打包环境下 asyncio 自管道卡死。
2. 解析 settings → **按 storage 目录配置日志** → 端口从 `CONVERT_PORT` 顺延（最多 +9）→ 写 `storage/server.pid`。
3. **在 uvicorn 监听之前**申请防火墙入站放行（`infrastructure/firewall.py`，规则名 `Convert Tool Local Loopback`）。未放行的 exe 本机回环 SYN 会被丢弃：端口 LISTENING 但浏览器报 `ERR_CONNECTION_TIMED_OUT`。提权走 `ShellExecuteW(runas)`，在后台线程执行，主线程最多等 30 秒轮询规则落地；UAC 没人点或点「否」都不阻塞服务启动，只在控制台打印手动放行命令。规则判定在 PowerShell 内完成、只回 `yes`/`no`，不依赖中文路径回显。
4. 用禁用代理的 urllib 探测 `/api/health`，返回 200 才打开浏览器；健康检查失败时用 TCP 端口探测复核（超时视为端口在监听，仅明确拒绝才判定未启动）。打开页面走**系统默认浏览器**，默认浏览器没接住时才退回直启 Edge/Chrome（带 `--no-proxy-server` 绕开本机代理），不写死某个浏览器。

打包版额外约束：`storage/` 与 `web/` 固定在 exe 同级（可用 `CONVERT_STORAGE_DIR` / `CONVERT_WEB_DIR` 覆盖），日志随之落在 `storage/logs/`，显式设置 `CONVERT_LOG_DIR` 时以该配置优先。

PyInstaller 侧两条硬约束：① `rapidocr_onnxruntime` 的 `config.yaml` 与 `models/*.onnx` 是包内数据，静态分析收不到，`server.spec` 用 `collect_all` 显式收集，漏了会在扫描件 OCR 时报 `No such file ... config.yaml`；② `pillow-heif` 同理（原生库，`collect_all`）。上传限额（`CONVERT_MAX_UPLOAD_MB` / `CONVERT_MAX_BATCH_MB`）由 `Container` 统一实例化，同时交给路由层与用例落盘层（`store_uploads`），避免用例内兜底默认值 200 MB 把调大的配置压回去。


