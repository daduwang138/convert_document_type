# 文档格式转换器

本地运行的文档类格式转换工具：Python 后端 + 单页 Web 界面，文件不上传云端。架构按 DDD 分层，依赖方向由外向内。

## 环境与启动

**唯一支持 Python 3.12**（`pyproject.toml` 声明 `requires-python >=3.12,<3.13`）。模型依赖 `pix2tex` 在 Python 3.12 上有 cp312 预编译 wheel，项目不再支持多版本并存。

### 最低运行配置（本机部署）

| 资源 | 最低要求 | 说明 |
|---|---|---|
| OS | Windows 10 / 11（64 位）；Linux/macOS 可运行但 Windows OCR 不可用 | 当前仅在本机 Windows + Python 3.12 实测 |
| CPU | **2 逻辑核** | 转换/PDF 渲染为 CPU 密集；1 核会自动降为并发 1 |
| 内存 | **4 GB**（不含 pix2tex）；启用公式模型建议 **8 GB 以上** | pix2tex 常驻约 1–2 GB；torch 推理峰值更高 |
| 磁盘 | **2 GB 可用** + 文档空间 | 依赖约 1.5 GB（torch ≈ 800 MB），模型权重约 116 MB |
| Python | 3.12.x（已验证 3.12.10） | `py -3.12 --version` 确认 |
| 网络 | 仅安装依赖与首次下载模型权重时需要；运行期可离线 | 模型权重缓存在 `%APPDATA%\Python\Python312\site-packages\pix2tex\model\checkpoints` |

**容量参照示例**（仅说明"在哪台机器上测过"，不是硬性要求）：开发机 16 逻辑核 / 15.3 GB 内存 / 132 GB 可用磁盘 / Python 3.12.10。其他电脑只要满足上表最低配置即可运行，并发数会按各自 CPU 自动推导。

### 并发配置（自动）

并发批次上限由 CPU 核数自动推导，公式为 `min(5, max(1, CPU逻辑核数 // 2))`——转换、OCR 与公式推理都是 CPU 密集，留一半核给系统与前端响应：

| CPU 逻辑核 | 自动并发上限 |
|---|---|
| 2 | 1 |
| 4 | 2 |
| 8 | 4 |
| 16（本机） | **5** |

可用 `CONVERT_MAX_CONCURRENT_BATCHES=N` 覆盖，但**硬上限为 5、下限为 1**（超出自动 clamp），不会因误配打满 CPU。启动时无需手动设置；日志与 `/api/metrics` 不直接暴露该值，可用 `python -c "from convert_tool.config.settings import auto_concurrency; print(auto_concurrency())"` 查看当前推导结果。

```bash
# Windows：直接双击 run.bat，它会自动选择 py -3.12 或 PATH 中的 Python 3.12 并校验版本
run.bat

# 或手动指定解释器（按你的环境选一种）
py -3.12 -m pip install -e . && py -3.12 main.py     # Windows，有 py launcher
python3.12 -m pip install -e . && python3.12 main.py # Linux / macOS / 无 py launcher
```

全部依赖只在 `pyproject.toml` 声明，按需追加 extra：`pip install -e .[formula,ocr-windows,pdf2docx]`；开发测试用 `pip install -e .[dev]`。`requirements.lock` 是当前实测环境的完整版本快照，用于复现部署，不作为安装入口。

**安全**：默认绑定 `127.0.0.1`，无需认证。若设置 `CONVERT_HOST=0.0.0.0` 或其他非回环地址，**必须**同时设置 `CONVERT_API_TOKEN`，否则启动失败。只保护 `/api/*`，首页与 `/static/*` 免鉴权以便前端加载；带 token 时用 `http://host:8000/?token=xxx` 打开一次页面，前端会保存到 sessionStorage 并在后续请求自动携带 `Authorization: Bearer`。`GET /api/health` 与 `GET /api/metrics` 免鉴权。

**是否需要 API key**：本地部署、OCR、文档转换、公式识别默认全部本地运行，**都不需要任何 API key 或外部账号**。`CONVERT_API_TOKEN` 是给别人访问本机服务时设的访问口令（仅非回环绑定必填）；`CONVERT_UNDERSTANDING_API_KEY` / `CONVERT_FORMULA_API_KEY` 只在主动接入外部 AI / 公式 HTTP 服务时才需要。

**任务存储**：默认 `tasks.sqlite3`（写入 O(1)，CAS 由 SQL 保证，避免进度高频更新时全量重写文件）；设置 `CONVERT_TASK_STORE=json` 可切回 `tasks.json`（临时文件 + 原子替换）。首次启用 SQLite 会自动从存量 `tasks.json` 迁移。

浏览器会自动打开 `http://127.0.0.1:8000`。Windows 下也可直接双击 `run.bat`。设置 `CONVERT_HOST=0.0.0.0` 时，浏览器仍会打开 `http://127.0.0.1:<端口>/`。

### 桌面版（原生窗口）

保留浏览器访问方式的同时，可用原生窗口启动（Windows 用系统 WebView2，无需打包 Chromium）：

```powershell
py -3.12 -m pip install -e .[desktop]
py -3.12 desktop.py
```

桌面版访问 `/desktop`（左侧导航 + 一屏布局），浏览器版仍是 `/`（顶部 Tab 布局），两者共用同一套后端与能力注册表。

启动器行为：先探测端口，若已有服务在运行则直接开窗连接（不会触发实例锁冲突）；否则在本进程内启动 uvicorn，窗口关闭时优雅停止。

### 打包成 exe（Windows）

```powershell
py -3.12 -m pip install pyinstaller
py -3.12 build_desktop.py
```

产物在 `dist/文档格式转换器/`，约 330 MB。**分发整个目录**，双击其中的 `文档格式转换器.exe` 即可。

目录结构：

```
文档格式转换器/
  文档格式转换器.exe     ← 双击启动（无控制台窗口）
  _internal/             ← Python 运行时与依赖（不含 torch 模型）
  web/                   ← 前端资源，可单独替换更新
  storage/               ← 任务状态与文件，可备份/迁移
```

打包配置见 `desktop.spec`：排除了 torch / pix2tex / matplotlib 等可选重依赖（公式能力降级到启发式 + Windows OCR），收集了 winrt OCR 的原生模块。运行期 `CONVERT_WEB_DIR` / `CONVERT_STORAGE_DIR` 自动指向 exe 同级目录，可用环境变量覆盖。

可选依赖：

| 安装方式 | 作用 | 缺失时的表现 |
|---|---|---|
| `pip install -e .[pdf2docx]` | PDF → Word（`pdf2docx`） | 对应能力在界面上标记「不可用」，其余转换正常 |
| `pip install -e .[heic]` | HEIC/HEIF 图片解码（`pillow-heif`） | HEIC → 图片/PDF/Excel 能力标记「不可用」，其余转换正常 |
| `pip install -e .[ocr-windows]` | Windows 内置 OCR（cp312 原生 wheel） | OCR 能力标记「不可用」 |
| `pip install pix2tex matplotlib` 或 `pip install -e .[formula]` | 进程内模型级公式识别 | `pix2tex` 后端 `available=False`，自动回退到 Windows OCR / 启发式 |
| 系统安装 LibreOffice | Office / 文本 → PDF（Word 除外） | 对应能力在界面上标记「不可用」；`docx → pdf` 有内置渲染兜底，不装也能转（「尽力还原」） |

未安装 LibreOffice 时可通过 `LIBREOFFICE_PATH` 指定 `soffice` 可执行文件。其他环境变量：`CONVERT_HOST`、`CONVERT_PORT`、`CONVERT_LOG_LEVEL`（`INFO` 默认 / `DEBUG`）、`CONVERT_LOG_DIR`、`CONVERT_LOG_FILE=0`、`CONVERT_LOG_KEEP`、`CONVERT_STORAGE_DIR`、`CONVERT_WEB_DIR`、`CONVERT_MAX_UPLOAD_MB`、`CONVERT_MAX_BATCH_MB`、`CONVERT_RESULT_TTL_HOURS`、`CONVERT_TASK_RETENTION_HOURS`（默认 72 小时）、`CONVERT_MAX_PDF_PAGES`（默认 200）、`CONVERT_RENDER_ZOOM`（默认 1.6）、`CONVERT_MAX_CONCURRENT_BATCHES`（默认按 CPU 自动推导，1–5）、`CONVERT_OCR_MIN_CONFIDENCE`（默认 0.6）、`CONVERT_OCR_RENDER_ZOOM`（默认 2.0）、`CONVERT_OCR_LANGUAGES`（逗号分隔，如 `chi_sim,eng`）、`CONVERT_TESSERACT_PATH`（系统级 `tesseract.exe` 完整路径，未加入 PATH 时使用）、`CONVERT_UNDERSTANDING_ENDPOINT`（外部 AI 解析服务地址）、`CONVERT_UNDERSTANDING_API_KEY`（可选 Bearer Token）、`CONVERT_UNDERSTANDING_TIMEOUT`（默认 30 秒）、`CONVERT_UNDERSTANDING_ALLOW_PRIVATE=1`（显式允许解析端点指向本机 / 内网）、`CONVERT_FORMULA_ENDPOINT`（外部公式识别模型服务）、`CONVERT_FORMULA_API_KEY` / `CONVERT_FORMULA_TIMEOUT`（默认 10 秒）/ `CONVERT_FORMULA_ALLOW_PRIVATE=1`；`CONVERT_TASK_STORE`（`sqlite` 默认 / `json` 可选）、`CONVERT_API_TOKEN`（非回环绑定时必填）、`CONVERT_OPEN_BROWSER=0`。服务启动时会清理超过 `CONVERT_RESULT_TTL_HOURS`（默认 24 小时）的上传与结果文件。上传文件会校验文件头是否与扩展名一致，文本类格式不校验；PDF 转图片受页数与渲染倍率限制；后台批次受并发上限约束。

## 目录结构与依赖方向

```
interfaces/http  →  application  →  domain
infrastructure   →  domain（实现端口）
```

| 层 | 职责 |
|---|---|
| `convert_tool/domain` | 值对象、聚合根 `ConversionTask`（状态机）、端口协议、领域服务。**纯标准库，不 import 任何框架** |
| `convert_tool/application` | 用例编排与 DTO，只依赖领域端口，不知道文件路径与第三方库 |
| `convert_tool/infrastructure` | 转换适配器、注册表、本地存储、内存仓储、LibreOffice 进程封装 |
| `convert_tool/interfaces/http` | FastAPI 路由、请求响应模型、**唯一组合根** `container.py` |
| `web` | 原生 HTML/CSS/JS 单页界面 |

关键约束：领域层不依赖 FastAPI/Pydantic/任何转换库；第三方库在适配器的 `convert()` 内延迟导入，因此缺少某个可选依赖时服务仍能启动，只是把对应能力如实标为不可用。

## 命令行（无需启动服务）

安装后可直接使用 `convert-tool`（未安装时用 `py -3.12 -m convert_tool.cli`）：

```powershell
convert-tool info                                  # 列出当前环境可用的转换与操作
convert-tool convert a.pdf --to md -o out          # 格式转换（批量可传多个文件）
convert-tool ops add_page_numbers a.pdf -p start=1 # 文档操作，参数用 -p KEY=VALUE
convert-tool ops content_cleanup a.pdf -p mode=sensitive -p types=phone,email -o clean.pdf
convert-tool batch a.pdf b.pdf --template rules.json -o out   # 一套规则套用多个文件
```

批量模板是 JSON 数组（值里可含逗号等特殊字符，无分隔符歧义）：

```json
[
  {"operation": "add_page_numbers", "params": {"start": "1"}},
  {"operation": "add_watermark", "params": {"text": "内部资料", "opacity": "20"}},
  {"operation": "pdf_password", "params": {"action": "encrypt", "user_pw": "secret"}}
]
```

退出码：`0` 成功、`1` 执行失败（含能力不可用）、`2` 参数或操作名错误。CLI 与 Web 共用同一套能力注册表与运行时探测，因此可用性判断完全一致。

## 已支持的转换

图片 → PDF（原图位流直嵌，不重编码；多帧逐页，HEIC 先解码为 PNG）；PDF → PNG（单页得 PNG，多页自动打包 ZIP）、TIFF(全部页)、TXT、Markdown、DOCX、PPTX、Excel(表格)；PNG / JPG / BMP / TIFF / WebP 任意互转（20 个方向，PNG 透明底转 JPG 自动合成白底，手机照片按 EXIF 摆正，多帧输出 ZIP）；HEIC/HEIF → PNG/JPG/BMP/TIFF/WebP/XLSX/PDF（需 `pillow-heif`）；Office、文本 → PDF（LibreOffice；其中 Word → PDF 在未装 LibreOffice 时自动改用内置渲染，保留段落/标题/表格与中英文换行，图片与精确排版不还原）；Word → 纯文本 / Markdown / HTML（保留标题层级、列表、粗斜体、表格）；Excel / CSV / JSON 三向互通；Markdown → HTML/纯文本/Word/PDF（PDF 用 PyMuPDF Story 内置排版，中文与分页保留文本层，无需 pandoc/LibreOffice；表格尚未解析）；HTML → 纯文本；表格截图 → Excel（OCR 重建行列，每页一张表；需清晰正对，倾斜/反光会掉字）。扫描件 PDF 转 DOCX/PPTX 会自动走 OCR 重建为可编辑文本。每条能力都带保真度标签（高保真 / 尽力还原），「能力说明」页可查看可用状态与原因。

## 文档操作

「文档操作」页（或 `POST /api/operations`）提供 15 项页面级操作，按 5 类分组，同类能力合并为一个入口、用 `action` / `mode` 参数分流：**页面与版面** 页面管理（合并/删除/提取/重排）、拆分逐页、旋转、裁剪、添加页码、加水印、多图合成 PDF；**压缩与归档** 压缩与优化（基础压缩/强力压缩/转 PDF-A/扫描件增强）；**安全与表单** 加密与解锁、清除内容（去水印/删指定文字/自动脱敏）、填写表单；**比较与分析** 比较与评分（文本差异报告/转换质量评分）；**数据抽取** 字段抽取、批量发票台账、智能分类归档。

**字段抽取**内置发票 / 合同 / 简历三套模板，输出结构稳定的 JSON（`template` / `fields` / `missing` / `coverage`），未命中的字段进入 `missing` 而不是静默缺席，便于下游判断数据完整性；扫描件需先 OCR 生成文本层。

**批量发票台账**接收任意数量发票 PDF，输出一张 Excel：每行一张发票，金额列为数值并带 `SUM` 合计行；无法识别的文件（非发票、扫描件）不中断流程，统一记录到「未识别」sheet。单元格写入做公式注入防护。

**智能分类归档**同样接任意数量 PDF，按「发票 / 合同 / 简历」模板的字段命中数打分归档，输出按类目分目录的 ZIP，并附 `_分类清单.json`（含每个文件的类别、命中字段数与未归类原因）。判定阈值可用 `min_fields` 调整。需要参数的操作用表单提交（如页码位置、旋转角度、水印文字、PDF 密码、表单字段 JSON），前端按操作类型动态渲染输入控件——参数定义集中在 `web/operation-fields.js`，网页版与桌面版共用同一份，避免两个前端各自维护导致「网页能填、桌面没有输入框」。操作同步执行并直接下载结果，输入文件在完成后立即清理；可用操作与文件数要求由 `GET /api/transformations` 统一返回（`kind=operation`）。任务状态由 `storage/tasks.sqlite3`（默认，可选 `tasks.json`）持久化，服务重启后不丢失。

**去水印（`content_cleanup`，`mode=watermark`）无需告诉程序水印形态**：留空「水印文字」即自动识别，后台同时跑两条检测——① 图片型：尺寸远小于页面且跨页重复出现在相近位置的小图（扫描件 App 角标、logo），用白色色块覆盖并删除原图；② 文字型：跨页重复且带水印特征（旋转 / ≥24pt 大字号 / 满宽 / 浅灰色）的文本，按矩形底层删除。页脚页眉带内的常规小字排除在外，跨页重复的正文不会被误判。两条路径可在同一份文件里同时生效；都未命中时明确报错，不会静默输出未处理的文件。若填写了 `text` 但文本层里没有这段文字（扫描件的水印字在图片像素里，需 OCR 才有文本层），会自动回退到形态识别而不是直接失败。

## 可靠性

服务按**单进程单实例**运行：启动时对 `storage/instance.lock` 加进程级文件锁，重复启动会打印明确提示并以非零码退出，避免多个进程并发写同一份任务状态。任务状态写入 `storage/tasks.json` 采用「临时文件 + 原子替换」，写一半失败不会损坏已有数据。服务重启时会把残留的 `PENDING` / `RUNNING` 任务及其阶段、当前阶段与取消标记一并收敛为失败态，避免任务永久停在「转换中」。需要多实例时，为每个实例配置独立的 `CONVERT_STORAGE_DIR`。

所有耗时操作（格式转换、文档操作、同步/流水线 OCR、文档分析）都经统一的 `TaskExecutor` 受并发闸约束；关闭前会等待已提交的后台任务完成，**只有全部结束才释放实例锁**：若超时仍有任务在跑，保留锁并记录错误日志以避免并发写；若只剩未启动的后台任务，则安全撤销后释放。上传与结果 blob 由常驻清理循环按 TTL 回收，进行中任务引用的文件不会被清理；同步下载的结果在响应发出后立即回收。结果 blob 过期时，对应任务会同步收敛为失败态（错误码 `result_expired`），不会停留在「已完成」却指向已删文件。

## OCR 与文档分析（P1）

`POST /api/ocr/analyze` 对上传的 PDF 做**零依赖**分析：逐页文本层检测、按阅读顺序排序的版面块提取，返回 `page_count`、`text_pages`、`scanned_pages`、`needs_ocr` 与文本预览。该能力基于已安装的 PyMuPDF，始终可用。

OCR 引擎状态由 `GET /api/transformations` 的 `kind=ocr` 项返回；`POST /api/ocr` 把扫描件 PDF 转为可搜索 PDF（隐藏文本层）或 TXT。`OcrEngine` 是可插拔端口：项目统一 Python 3.12 后，`winrt-runtime` 与各 `winrt-Windows.*` 包可通过 `pip install -e .[ocr-windows]` 一条命令安装，Windows 内置 OCR 开箱可用；Tesseract / RapidOCR 仍是可选备选。引擎按运行时探测结果选择，能力矩阵显示实际可用状态与原因，不静默失败。

OCR 运行时按 `RapidOCR → Tesseract → 明确降级` 顺序探测：Tesseract 通过 PATH 自动发现并读取 `--list-langs` 选用 `chi_sim` / `eng`；任一就绪即自动启用，无需改代码。

`POST /api/ocr/pipeline` 是阶段化任务模型的第一个垂直切片：创建任务后按「文本层检测 → 页面渲染与文字识别 → 结果写出」三阶段推进，阶段状态、聚合进度、产物与任务状态随 `tasks.json` 持久化，可通过 `/api/tasks` 与前端任务卡片查看。可搜索 PDF 使用 PyMuPDF 内置简体中文字体写入隐藏文本层，中英文均可检索。

同步端点 `/api/ocr` 与流水线共用 `OcrRequestPolicy`（引擎可用性、单文件、PDF 输入、输出格式四项校验）和 `OcrRecognitionKernel`（检测 → 识别 → 写出的编排与低置信度统计）；差别只在于流水线额外把阶段事件写入任务状态，因此两条路径对空页数拒绝、置信度阈值与写出行为完全一致。

可搜索 PDF 优先按 OCR 返回的词框 bbox 写入隐藏文本层：Tesseract 用 TSV 输出、RapidOCR 用检测框，坐标按渲染倍率缩放回 PDF 点坐标，文本位置与原文对齐；引擎只返回纯文本时回退到占位文本层。

## 版面区域检测（P2 零依赖部分）

`POST /api/ocr/analyze` 除文本层统计外，还返回 `region_counts` 与 `formula_notes`：

| 区域 | 判定方式 |
|---|---|
| `text` / `image` | `get_text("blocks", sort=True)` 按块类型分类 |
| `table` | PyMuPDF `find_tables()` 检测到的表格框 |
| `formula` | 数学符号密度 + 结构符号的保守启发式，标注「疑似公式，需人工校对」并附带**零依赖 LaTeX 候选**（符号映射、上下标、简单分数），**不是公式识别模型** |
| `header_footer` | 位于页面顶部 / 底部 8% 区域的文本块 |

这一步不依赖任何模型，目的是把「哪里是表格、哪里可能有公式、哪里是页眉页脚」显式化，供后续按区域分流处理。疑似公式区域会附带 LaTeX 候选（如 `mc^2 ± 2 / x_i` → `mc^{2} \pm 2 / x_{i}`），并在 note 中标明产出的后端，供人工校对。

**公式识别可插拔链**：领域层 `FormulaRecognizer` 端口（`name` / `available` / `priority` / `recognize(text, image)`），组合根按优先级装配四个后端：外部 HTTP 模型（3，可选）→ 进程内 pix2tex（4，装了即用）→ 文本层启发式（10，始终可用）→ `WindowsOcrFormulaRecognizer`（20，复用 Windows 内置 OCR）。后者把版面中的**图片区域**裁剪渲染成 PNG 后做 OCR，用结构特征判定（等号 + 变量 + 数字 + 运算符，避免普通插图误报）、归一常见混淆（`mcA2` → `mc^2`），再转成 LaTeX 候选——填补了「公式只存在于图片、PDF 无文本层」的空白。只对宽高比 ≥ 1.5 的宽扁图片送 OCR（正方形/竖版插图跳过）、单页最多 8 个区域，避免无谓开销与误报；单个后端失败只记日志不影响主链路。

**明确边界**：Windows OCR 会把 `^` / `±` 等数学符号读错（实测 `E = mc^2 +/- 2` → `E = mcA2 + / · 2`），所以图片公式结果一律标注「需人工校对」，**不等于公式识别模型**。模型级识别由进程内 `pix2tex` 承担（依赖 cp312 wheel，已可用）；也可通过 `CONVERT_FORMULA_ENDPOINT` 接外部模型服务（契约 `POST {"text","image_base64"}` → `{"latex": str}`，同样走 SSRF 校验、失败静默回退）。

**Word 公式写回**：`txt / md → docx` 会用同一启发式识别疑似公式行，把 LaTeX 候选转成 Word 的 OMML 结构（`m:oMathPara` / `m:sSup` / `m:sSub` / `m:f` / `m:rad`），生成**可在 Word 中继续编辑的公式对象**而非纯文本；普通段落保持不变。这是结构化写回，不代表公式识别模型。

## 表格结构还原与 OCR 质量

`pdf→xlsx` 已作为独立转换器接入能力矩阵：先用 PyMuPDF `find_tables()` 的线框策略检测，无结果时回退到文本对齐策略（**无线框表格**）；相邻页且重复表头、列数一致的表格会**跨页合并**为一张 sheet 并去掉续页表头；全空行会被剔除。每张表写入一个 Excel sheet，单元格写入时做公式注入防护。线框策略的 `extract()` 会用 `None` 标记被合并覆盖的格子，据此推断横向 / 纵向**合并单元格**并写出 Excel `merge_cells`，跨页合并时合并区随行号偏移；文本对齐策略返回空串，不会产生误判的合并区。**嵌套表**通过同页 bbox 包含关系识别：PyMuPDF 会把内嵌表压成父表的一个字符串单元格，实现会把它替换成引用标记，并把内嵌表写到名为 `表N_内嵌` 的独立 sheet，避免数据重复。未检测到表格时返回明确错误（扫描件需先 OCR）。

OCR 流水线支持 `CONVERT_OCR_MIN_CONFIDENCE` 与 `CONVERT_OCR_LANGUAGES`。阈值**只用于标记、不丢弃文本**：识别阶段结束后统计低置信度行，把「N 行低于置信度阈值，建议人工校对」写入阶段 `message`，可通过 `/api/tasks` 的 `stages` 查看；配置语言后 Tesseract 不再自动探测语言包。

## 阶段化与统一能力

任务支持阶段计划、阶段进度、多产物与取消令牌：`/api/tasks` 返回 `stages`、`current_stage`、`artifact_names`、`cancel_requested`，供 OCR / 版面分析 / AI 解析等多阶段流水线使用；现有单阶段转换仍保持原有 4 态与进度语义，阶段状态随 `tasks.json` 持久化。

`POST /api/tasks/{task_id}/cancel` 是**协作式取消**：只标记 `cancel_requested`，不抢占正在执行的转换。批次转换与 OCR 流水线在每次状态提交前重取任务并检查该标记；`CancellationProbe` 还把取消标记下推到 `ConversionContext`，PDF 转文本、PDF 转图片与表格提取的**页级循环**每页检查一次。命中后收敛为失败态（`error_code=task_cancelled`）、把所有未完成阶段标为失败并回收结果句柄；对终态任务请求取消是幂等空操作。LibreOffice 等外部子进程调用无法中途打断，只能在任务边界生效。前端任务卡片对进行中任务显示「取消」按钮。进度轮询采用 800ms 正常间隔、失败时指数退避（上限 8 秒）、连续 8 次失败后调用 `stopPolling()` 停止并恢复「一键转换」按钮；每次只查询未终态任务 id，用轮询代次丢弃中止后的过期响应，并用 `AbortController` 在页面隐藏或离开时中止请求、重新可见时恢复。

`POST /api/tasks/{task_id}/resume` 提供**断点续传**：服务重启中断、取消或执行失败的任务，只要原始上传 blob 仍在（TTL 内），就会经 `ConversionTask.requeue()` 重置为 `PENDING`（清错误、结果、产物与阶段状态并递增 `version`），再由后台任务交回 `RunBatchUseCase` 重新执行；输入已过期则返回明确提示要求重新提交。`GET /api/tasks` 的 `resumable` 字段按 `status=FAILED` 且输入 blob 存在精确计算，前端只对可续传任务显示「继续」按钮，不会给出点了必然失败的入口。续传成功后会立即 `discard` 旧结果与中间产物 blob，避免反复续传堆积孤儿文件。

`GET /api/transformations` 是**唯一能力数据源**，把格式转换、文档操作与 OCR 合并为一张能力表（`kind` 区分 `conversion` / `operation` / `ocr`）。前端只请求这一个接口，`splitCapabilityView()` 从中派生目标格式下拉、操作区与 OCR 状态，能力矩阵按类别分组显示全部三类；加载失败时四个区域同步降级。应用层通过 `ArchiveWriter` 以及 `UploadStore` / `ResultStore` / `BlobCleaner` 窄端口使用存储能力，不再直接操作文件系统。

## 端口与契约治理

存储能力按角色拆为 `UploadStore` / `ResultStore` / `BlobCleaner` 三个窄端口，用例只依赖自己需要的那一个；组合协议 `FileStorage` 仅供同时需要多能力的用例使用。`OperationCapability` 自带保真度，统一能力表逐级传递而不再凭空赋值；分析快照的 `region_counts` 是只读映射，跨层由响应模型显式投影为普通字典。`CONVERT_OCR_LANGUAGES` 在 RapidOCR 分支会明确提示「内置模型，语言配置不生效」，不再静默忽略。

新增 `BlobRef` 不透明句柄后，**领域端口与整个应用层已完全不出现 `Path`**：`UploadStore` 不再暴露 `path_of`，`ResultStore` 用 `BlobRef` 分配/校验/释放结果；文档分析、OCR 引擎、可搜索写入与文档操作四类适配器改为接收 `Document` / `BlobRef`，在基础设施内部解析路径。接口层通过组合根的 `path_for` / `path_for_document` 把句柄解析为下载路径，`Path` 仅存在于基础设施与最外层适配代码中。

OCR 结果带**显式坐标契约**：`OcrGeometry(render_zoom, space)` 声明 bbox 是图像像素还是 PDF 点坐标，写入器按声明转换；渲染倍率由 `CONVERT_OCR_RENDER_ZOOM` 统一注入引擎，不再散落在适配器常量里。统一能力表改为可插拔来源：`TransformationSource` 端口 + 转换/操作/OCR 三个来源适配器，聚合用例只收集排序、不含任何能力定义；新增能力类型只需在组合根注册一个新来源。

所有能力（格式转换、文档操作、OCR）的可用性都改为**运行时探测**：探测原语统一放在 `infrastructure/probers.py`，`DependencyProber` / `LibreOfficeProber` 带 5 秒缓存，`ConverterRegistry`、`OperationRegistry` 与 `RuntimeOcrEngine` 在每次查询或执行时按当前环境刷新。运行期装好依赖、安装 LibreOffice / Tesseract 或修正 `LIBREOFFICE_PATH` 后无需重启即可生效。`LibreOfficeProber` 与 `LibreOfficeConverter` 共用同一个 `LibreOfficeRunner` 实例，避免探测与执行各自缓存路径；`OperationRegistry.run()` 执行前重检可用性；`RuntimeOcrEngine` 提供 `snapshot()` 让校验与识别在一次业务操作内固定同一引擎，探测过程在锁外**单飞**执行，TTL 到期不会串行阻塞并发请求；内部信号（`ConcurrentTaskUpdateError` / `TaskCancelledError`）不注册为客户端 HTTP 错误，逃逸时由 500 兜底处理。`build_ocr_engine()` 仍保留一次性探测语义，供测试与本地脚本使用。

接口层按**端点精确注入**依赖：`ApiDependencies` 只是组合根的装配契约，`endpoint(ViewType)` 按 typed dataclass 的字段为每个路由生成窄视图（`/api/health` 只拿 `query_tasks`，最宽的端点 5 个字段），`create_app` 启动时通过 `validate_endpoints` 校验全部视图字段**与装配类型**，拼错或装错依赖会立即失败而非等到首次请求。字段名与组合根一致，因此同步直调仍可传入完整组合根。上传限额由 `UploadPolicy` 提供，路由不再读取组合根的 `settings`。

任务状态治理：终态由 `TaskStatus.terminal()` 统一定义（`completed` / `failed` / `expired`），所有收敛都通过公开方法 `ConversionTask.fail()` / `expire_result()` / `interrupt()`（内部共用私有原语 `_converge()`），终态下的阶段/产物/取消写入会抛 `InvalidTaskStateError`。`expired` 专指「转换曾成功、结果文件已过期」，保留 `progress=100` 表示转换完成、**不刷新 `updated_at`**（避免 72h 保留窗口被续期），前端显示「结果已过期」并把被清理的记录标为 `task_purged`。聚合根每次变更递增 `version`，`TaskRepository.update(task, expected_version=...)` 用 CAS 拒绝旧快照覆写。CAS 冲突**不算业务失败**：执行用例重取最新态，取消优先，否则合并版本后重放终态结果；清理与启动恢复用例对单条冲突跳过并保证 `purge` 必达，不会中断整轮或让服务启动失败。清理循环除淘汰过期 blob 外，还会按 `CONVERT_TASK_RETENTION_HOURS` 删除超过保留窗口的终态任务元数据，避免 `tasks.json` 无界增长。

## 错误模型与可观测性

所有失败路径（领域异常、上传限额与 404 等 `HTTPException`、参数校验 422、未捕获异常、启动期实例冲突）共用同一个错误 envelope：响应体含 `detail` 与 `error.code` / `category` / `message` / `request_id`（校验失败另带 `context.fields`），响应头统一 `X-Request-ID`。`DomainError` 子类由 `create_app` 自动发现注册，新增异常类型无需改映射表；服务端故障与内部上下文只写日志、不回显。前端错误提示附带稳定错误码，任务卡片的 `error_code` 随 `tasks.json` 持久化。

每次请求生成或透传 `X-Request-ID`（请求头传入时复用），写入 contextvars 并出现在响应头与结构化日志中。`create_app()` 即启用 JSON 日志（所有入口一致，handler 动态绑定当前 stderr，同时写一份启动日志文件），日志字段走 `extra` 而非拼接进 message。未捕获异常由请求中间件直接生成统一 500 envelope 并记录 `request_completed`（方法 / 路径 / 状态 / 耗时）与异常堆栈，不再向上抛出导致完成日志缺失；`add_exception_handler(Exception, ...)` 保留为中间件自身崩溃时的最后防线，两者共用 `unexpected_error_response()` 生成同一 envelope。打包下载在端点内生成完整响应，异常可在推流前被 envelope 化；后端单次限制 50 个结果 / 总计 200 MB，前端对超过 50 个的已完成结果自动分批下载并给出提示。`GET /api/health` 返回任务总数与 `pending` / `running` 计数，可用于存活探测。

测试侧覆盖多线程并发写仓储、跨进程单实例锁与重启阶段收敛。`tests/test_asgi_e2e.py` 由测试进程启动 `tests/fixtures/asgi_e2e_child.py` 孙进程，在其中用真实 `TestClient` 驱动完整 ASGI 栈，覆盖健康检查、能力表、版面分析、文档解析、转换任务、结果下载与错误 envelope；请求中间件另保留同步的 `begin_request` / `finish_request` / `unexpected_error_response` 契约测试。本机沙箱对 Python 3.12 孙进程禁用事件循环（`uvicorn` 无法启动、孙进程超时），该端到端用例在此环境自动 `skip`，常规机器正常执行。

## 文档结构化解析（P3 可插拔端口）

`POST /api/understand` 对上传的 PDF 或 DOCX 返回结构化候选：标题、章节、键值对、段落、表格、公式与图像区域，附摘要、警告与解析后端名。领域层用 `DocumentUnderstandingProvider` 端口定义契约（`name` / `available` / `parse(Document)`），`ParseDocumentUseCase` **按注册顺序尝试可用后端**，某个后端失败自动回退到下一个并在 `warnings` 里记录，统一处理上传校验与 blob 回收。组合根默认注入零依赖的 `HeuristicUnderstandingProvider`；设置 `CONVERT_UNDERSTANDING_ENDPOINT` 后会把 `HttpUnderstandingProvider`（外部 AI 服务）放到链首，**领域层、用例与接口层均无需改动**。

HTTP 后端契约：`POST {"filename": str, "content_base64": str}`（可选 `Authorization: Bearer`），响应 `{"page_count", "provider", "summary", "insights": [{"kind","text","page","bbox","key","value","note"}], "warnings": [...]}`。未知 `kind` 降级为 `paragraph`，`insights` / `warnings` 非数组、非法 JSON、服务不可用或响应过大都抛 `ConversionError` 并触发回退；请求 >20 MB、响应 >8 MB、单条文本 >4000 字符、条目 >2000 均有上限，对外错误信息统一脱敏，原文只进日志。回退链只捕获后端故障类型，业务异常原样上抛。

**SSRF 防护**：`CONVERT_UNDERSTANDING_ENDPOINT` 在读取环境变量时经 `urlparse` 校验，必须是带主机名的 `http/https` URL，默认拒绝回环、私有、链路本地与云元数据地址（`file://` 等协议直接拒绝）；连接本机 AI 服务（如 Ollama）需显式设置 `CONVERT_UNDERSTANDING_ALLOW_PRIVATE=1`。`CONVERT_FORMULA_ENDPOINT` 共用同一校验（`validate_external_endpoint`）与 `CONVERT_FORMULA_ALLOW_PRIVATE` 开关。这两类配置是仅有的会把文档内容或 Bearer Token 发往外部的路径，故采用 fail-fast。

启发式会过滤页眉页脚区域、识别 `1. 章节` 与 `Author: Alice` 这类结构，并把疑似公式区域的 LaTeX 候选透传；`provider` 字段与摘要前缀标明结果来自哪个后端，避免把启发式输出误认为模型语义理解。能力表新增 `kind=understanding` 条目，前端「文档解析」区可解析首个已选 PDF 并展示前 12 条结果，支持填写**校对备注**并导出 `understanding.json`（含 `review_notes` 与 `reviewed_at`）；导出按钮在解析成功前禁用。

## P4 数据格式互通

新增 6 条零依赖转换能力，全部纳入统一的运行时探测契约（纯标准库能力使用 `AlwaysAvailableProber`）：`JSON → Excel/CSV`、`CSV → JSON`（首行为表头）、`Markdown → HTML/纯文本`、`HTML → 纯文本`。JSON 转换器支持对象数组、二维数组、标量数组与键值对象四种形状，写 Excel 时做公式注入防护；Markdown 渲染支持标题、有序/无序列表、代码块、引用、水平线、粗体/斜体、行内代码与链接；链接按协议白名单（`http/https/mailto` 与相对路径）渲染，`javascript:` / `data:` / `file:` 等降级为纯文本以防存储型 XSS；HTML 提取会过滤 `script` / `style` 并保留块级换行。所有新转换器都在逐行循环中检查协作式取消。

## 评测基线与合成样本

`tests/fixtures/eval_samples.py` 提供七个可复现的合成 PDF：3×3 线框表格、两页重复表头的跨页表格、无线框对齐文本表格、首行跨列合并单元格表格、右下单元格内嵌 2×2 子表的嵌套表、两页准真实报告（页眉页脚 / 标题章节 / 键值 / 公式 / 表格 / 图片 / 跨页表头），以及含页眉 / 正文 / 疑似公式 / 线框表 / 图片 / 页脚的混合版面。另有 `tests/fixtures/real_world/pdflatex-image.pdf`：取自公开测试集 py-pdf/sample-files 的 pdflatex 真实产物（74 KB、1 页含图片），用于验证「非本项目合成」的真实 PDF 不崩、图片不被误判为公式。所有样本离线可用，测试运行时不联网。`tests/test_eval_baseline.py` 与 `tests/test_formula_and_real_world.py` 把它们作为量化回归：

| 指标 | 当前基线 | 回归阈值 |
|---|---|---|
| `pdf→xlsx` 有序单元格准确率（行列位置一致，遍历全部 sheet） | 1.000（9/9，1 个 sheet） | ≥ 0.95 |
| 跨页表格合并准确率 | 1.000（表头 + 4 数据行，1 个 sheet） | ≥ 0.95 |
| 无线框表格准确率 | 1.000（9/9，无空行） | ≥ 0.95 |
| 合并单元格还原 | 1.000（`A1:B1` 合并区 + 9 格矩阵） | 精确断言 |
| 嵌套表还原 | 2 张 sheet（外层 + `内嵌`），父表占位替换 | 精确断言 |
| 两页准真实报告 | 5 类区域齐备、跨页表合并为 1 sheet / 5 行、关键文本片段全命中 | 精确断言 |
| 真实 pdflatex 样本 | 1 页 / 1 图片 / 有文本层，图片**不**误报公式 | 精确断言 |
| 图片公式识别 | 1 个 `windows-ocr` FORMULA 区域，`mcA2` → `mc^{2}` | 精确断言（需 Windows OCR） |
| 单元格值 precision（三类样本） | 1.000 | ≥ 0.95 |
| 版面区域类别召回率 | 1.000（5/5 类） | ≥ 0.95 |
| 版面区域总数 / 单类数量 | ≤ 20 / ≤ 10 | 上界 |

样本以 `tests.fixtures.eval_samples` 包内相对导入，不使用 `sys.path` hack。样本只覆盖合成表格与基础字体可编码的公式样式文本，不代表真实扫描件的识别率；接入版面/公式模型后应在此基线上扩充真实样本集并做量化验收。

## 模型级公式识别

项目统一 **Python 3.12**，`pix2tex 0.1.4` 及其依赖（`torch 2.15.0+cpu` / `transformers 5.23.0` / `tokenizers 0.23.3` 等）全部命中 cp312 预编译 wheel，**无需 MSVC、Rust 或独立虚拟环境**。在常规依赖之外再装：

```powershell
pip install pix2tex matplotlib
```

首次运行会从 HuggingFace 下载 `weights.pth`（97.4 MB）与 `image_resizer.pth`（18.5 MB）到 `%APPDATA%\Python\Python312\site-packages\pix2tex\model\checkpoints`，之后走本地缓存。

**不装也能用 / 如何卸载**：`pix2tex` 是可选 extra，不装时 `InProcessPix2TexRecognizer.available=False`，公式链自动回退到启发式 + Windows OCR（图片公式仍产出带「需人工校对」标记的 LaTeX 候选，只是精度低于模型）。低内存机器可不装，或直接 `pip uninstall pix2tex`；`matplotlib` 只用于评测脚本，卸载模型后可一并卸载。若要保留模型能力但不在本机加载，设置 `CONVERT_FORMULA_ENDPOINT` 指向外部服务即可。

**进程内识别链**：`InProcessPix2TexRecognizer` 延迟加载并复用一个 `LatexOCR` 实例（类级缓存 + 可重入锁），直接在本进程完成 PNG → LaTeX，不再需要子进程、跨版本解释器或固定前缀协议。组合根按优先级装配：外部 HTTP 模型（3，可选）→ 进程内 pix2tex（4，装了即用）→ 文本层启发式（10）→ Windows OCR（20）。`pix2tex` 未安装时该后端 `available=False`，链自动回退，其余能力不受影响。

**识别质量评测**：`tools/eval_pix2tex.py` 用 `matplotlib` mathtext 把 8 条公式按 LaTeX 语义真正排版（上标 / 分式 / 根号 / 求和 / 积分是结构化排版，不是纯文本 `^`），再送进进程内模型。本机基线（严格归一）：平均归一化相似度 **0.765**、精确匹配 1/8、≥0.8 共 4/8；`a^2+b^2=c^2` 完全命中，`\sum_{i=1}^n i=\frac{n(n+1)}{2}` 仅把 `i` 读成 `j`，而 `E=mc^2\pm2` 与含 `\frac+\sqrt` 的复合式误差较大。此前用 PyMuPDF 默认字体画的伪上标图（`mc^2` 中的 `^` 是普通字符）得出「结果不理想」的结论**不成立**——那是测试图问题，不是模型问题。

```powershell
python tools\eval_pix2tex.py --output eval.json
```

`matplotlib` 只用于生成评测图片，不进入项目运行时。

**常驻服务（可选）**：进程内模型已复用实例，单进程批量转换无需额外服务。若要让多个进程或机器共享同一份模型，可用 `tools/formula_service.py`：标准库 `ThreadingHTTPServer` 实现，`POST /parse` 收 `{"text","image_base64"}` + 可选 `Authorization: Bearer`，回 `{"latex"}`；`GET /health` 可探活；请求体与图片各 8 MB 上限。配置 `CONVERT_FORMULA_ENDPOINT` / `CONVERT_FORMULA_ALLOW_PRIVATE=1` 后它进入识别链首位（priority 3），共用 SSRF 校验。本工具链直接启动的进程无法建立回环 TCP，该服务的 HTTP 层未做本机端到端验证，解析逻辑由 `tests/test_formula_and_real_world.py` 覆盖；常规机器无此限制。

## OCR 运行时安装与自检

**Windows 10/11 推荐方案（Python 3.12 原生，无需系统级安装）**：用系统内置的 `Windows.Media.Ocr`，一条 pip 命令即可，不需要下载模型、不需要管理员权限、不需要系统级安装：

```powershell
pip install -e .[ocr-windows]
```

`winrt-runtime` 提供 `cp312-cp312-win_amd64` 原生 wheel，识别语言由系统用户语言配置决定（中文需安装简体中文语言包）。`WindowsMediaOcrEngine` 通过 `IAsyncOperation.get()` 同步等待，不依赖 asyncio 事件循环；输出词级 bbox 并按行聚合，走与 Tesseract 相同的 `OcrPage` / `OcrGeometry` 契约。引擎优先级为 `RapidOCR → Tesseract → Windows.Media.Ocr → 不可用`，能力为运行时探测，装好后**无需重启服务**。

自检与真实识别验收：

```powershell
python -m convert_tool.doctor
python -m convert_tool.doctor --smoke
```

`doctor` 打印 Python 版本、PATH / 显式路径、同名包误装、当前引擎状态与可用语言；`--smoke` 用合成 PDF 走完整识别链路并校验文本，退出码 0 / 1 / 2 表示通过 / 引擎不可用 / 未识别出预期文本。

**其他方案**（可选）：系统级 Tesseract（`winget install -e --id UB-Mannheim.TesseractOCR`，勾选 `Chinese (Simplified)`，把安装目录加入 PATH 或设置 `CONVERT_TESSERACT_PATH`）；或在具备 `onnxruntime` wheel 的 Python 上 `pip install rapidocr-onnxruntime`。注意 PyPI 的同名包 `tesseract` 是天文物理工具 *Tesselation based Recovery of Amorphous halo Concentrations*，与 OCR 无关，`pip install Tesseract` 无效——检测到该误装时不可用原因里会直接给出 `pip uninstall tesseract` 提示。

在没有任何 OCR 运行时的机器上，`tests/test_ocr_offline_pipeline.py` 仍用真实 TSV 样本把 Tesseract 解析 → 识别内核 → 可搜索 PDF 写出 → 同步 OCR 端点串成离线契约（中英文拼接、bbox 坐标契约、低置信度统计、输入 blob 回收）。

## 扩展一种新的转换

1. 在 `infrastructure/converters/` 新增适配器，实现 `Converter.convert(context)`；
2. 在 `factory.py` 里增加一行 `register(...)`，并按需标注 `quality` 与 `available`；
3. 完成。**领域层、应用层、接口层和前端均无需修改**，前端会自动从 `/api/transformations` 读到新能力；新增能力类型只需在组合根注册一个 `TransformationSource`。

## HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查与任务计数 |
| GET | `/api/metrics` | Prometheus 指标（免鉴权） |
| POST | `/api/conversions` | 多文件上传 + `target_format`，返回 `task_ids`，后台执行 |
| GET | `/api/tasks?ids=a,b` | 批量查询进度 |
| POST | `/api/tasks/{task_id}/cancel` | 协作式取消进行中的任务 |
| POST | `/api/tasks/{task_id}/resume` | 断点续传：失败任务重新入队执行 |
| GET | `/api/tasks/{task_id}/result` | 下载单个结果 |
| POST | `/api/tasks/archive` | 打包下载已完成结果，单次最多 50 个、总计 200 MB |
| DELETE | `/api/tasks/{task_id}` | 删除单个任务并回收其文件 |
| DELETE | `/api/tasks?ids=a,b` | 批量删除任务（含"清空已完成"） |
| POST | `/api/operations` | 执行文档操作，直接返回结果文件 |
| GET | `/api/transformations` | 三类能力的统一表，前端唯一数据源 |
| POST | `/api/ocr/analyze` | 分析 PDF 文本层与版面块 |
| POST | `/api/understand` | 结构化解析 PDF，返回标题/章节/键值/区域候选 |
| POST | `/api/understand/export` | 把已校对的解析条目导出为可编辑 Word（.docx） |
| POST | `/api/ocr` | 扫描件 → 可搜索 PDF 或 TXT（同步） |
| POST | `/api/ocr/pipeline` | 阶段化 OCR 流水线，返回 `task_id` 供轮询 |

交互式文档：`/api/docs`。

## 移植到其他电脑

项目不绑定任何本机路径或硬件参数，**通常什么都不用改**。复制整个项目目录（含 `.` 隐藏文件）到新电脑，装 Python 3.12，双击 `run.bat`（或按上面的命令手动启动）即可。

| 项目 | 是否需改 | 说明 |
|---|---|---|
| Python 解释器位置 | 否 | `run.bat` 自动探测 `py -3.12` / PATH 中的 `python` 并校验版本 |
| 并发数 | 否 | 按新电脑 CPU 核数自动推导（1–5）；可用 `CONVERT_MAX_CONCURRENT_BATCHES` 覆盖 |
| 存储目录 | 否 | 默认项目内 `storage/`，随项目复制；可用 `CONVERT_STORAGE_DIR` 外置 |
| 端口 / 绑定地址 | 否 | 默认 `127.0.0.1:8000`；改绑定地址时才需配 token，见"安全"段 |
| LibreOffice / Tesseract 路径 | 否 | 自动探测 PATH 与各平台常见安装位置；特殊位置用 `LIBREOFFICE_PATH` / `CONVERT_TESSERACT_PATH` |
| Windows OCR | 否（Windows） | 系统内置，无需模型；**非 Windows 自动不可用**，改用 Tesseract 或 RapidOCR |
| pix2tex 模型权重 | 否 | 首次运行联网下载并缓存在新电脑的用户目录；可离线复制 `%APPDATA%\Python\Python312\site-packages\pix2tex\model\checkpoints` |
| 依赖 | 否 | 从 `pyproject.toml` 安装；`requirements.lock` 仅作版本参照 |

**跨平台注意**：非 Windows 系统没有 Windows.Media.Ocr，需装 `tesseract-ocr`（含 `chi_sim`）或 `rapidocr-onnxruntime`；LibreOffice 与 Tesseract 均按 PATH 自动发现。首次安装依赖与下载模型权重需要网络，运行期不需要。

## 可观测性与稳定性

**日志**：每次启动在 `storage/logs/` 新建一份按启动时间命名的文件（`app-YYYYMMDD-HHMMSS-<pid>.log`），互不覆盖，同日多次启动也不会写进同一份；打包版写到 exe 同级 `storage/logs/`。stderr 与文件同为 JSON 行（`ts` / `level` / `logger` / `message` / `request_id`，请求日志另带 method / path / status / duration_ms）。启动记 `logging_ready` 与 `startup`（host、port、存储目录、任务存储、并发上限、日志路径）、就绪记 `service_ready`、退出记 `service_exit`；桌面版失败时除日志外另写 `storage/startup-error.log` 便于窗口模式直接查看。

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `CONVERT_LOG_LEVEL` | `INFO` | 设 `DEBUG` 打开细粒度日志（能力注册、转换器选择与耗时、操作参数名、任务阶段） |
| `CONVERT_LOG_DIR` | `storage/logs` | 日志目录；打包版默认 exe 同级 |
| `CONVERT_LOG_FILE` | `1` | 设 `0` 只输出 stderr、不落文件 |
| `CONVERT_LOG_KEEP` | `30` | 只保留最近 N 份启动日志，`0` 表示不清理 |

`GET /api/metrics` 暴露 Prometheus 指标：`convert_requests_total`、`convert_request_duration_seconds`（按 method/path/status）、`convert_active_tasks`、`convert_task_transitions_total`。指标用独立 Registry，不污染全局状态；端点免鉴权但只应在可信网络暴露。

外部 AI 解析与公式模型后端内置轻量熔断：连续 5 次故障后短路 30 秒，期间链自动回退到本地实现；成功一次即重置。熔断状态在进程内，重启清零。

## 测试

```bash
# 必须用 Python 3.12：本机默认 python 是 3.15，直接跑会 collection error
py -3.12 -m pip install -e .[dev]
py -3.12 -m pytest

# 静态检查（CI 每次都会跑）
py -3.12 -m ruff check convert_tool tests tools main.py
py -3.12 -m ruff format --check convert_tool tests tools main.py
py -3.12 -m mypy convert_tool
```

Linux / macOS 把 `py -3.12` 换成 `python3.12`。

测试覆盖领域状态机、用例编排、接口层契约、转换适配器与文档操作的真实冒烟测试，以及前三批缺陷修复、统一执行模型与资源生命周期的回归测试。接口层有三层验证：① 同步直调路由函数 + 异常处理器直测（状态码、413 限制、下载头与错误响应）；② 孙进程驱动的**真实 ASGI 端到端测试**（`TestClient` 全栈）；③ 孙进程驱动的**真实 TCP HTTP 端到端测试**（`tests/test_tcp_e2e.py`）：孙进程内用 `uvicorn` 监听回环随机端口、`httpx` 走真实 TCP socket，覆盖健康检查、能力表、版面分析、转换任务与后台执行、结果下载、zip 归档与错误 envelope。允许事件循环与回环连接的机器上 ②③ 正常执行；受限环境下会自动跳过（见下）。

本机工具环境限制网络与事件循环：由工具直接启动的进程无法运行 asyncio；孙进程在 3.12 下连自己的回环端口也 `TimeoutError`，`uvicorn` 无法启动。因此 ASGI / 真实 TCP 端到端用例在本环境自动跳过，不在本环境假装通过；常规机器不受此限制。外部 AI 解析后端另用**内存 socket** 替换最底层 `http.client.HTTPConnection`，让 `urllib.request` / `HTTPHandler` / `HTTPResponse` 完整协议栈真实运行，验证 POST 方法、URL、Host / Content-Type / Authorization / Content-Length 头、base64 请求体、200 / 503 状态行解析与非法 JSON 处理。所有文件写入 pytest 临时目录，不启动 LibreOffice、不联网。

## 已知边界

PDF → Word 属于「尽力还原」，扫描件与复杂表格公式无法保证排版一致；扫描件转纯文本会明确提示缺少文本层并建议 OCR 或图片导出。真实 OCR 已可通过 Windows 内置引擎（`pip install -e .[ocr-windows]`）在 Python 3.12 上开箱使用；结构化解析已提供可插拔端口、本地启发式实现与外部 AI 的 HTTP 后端，前端支持校对备注导出。疑似公式行可写成 Word 可编辑的 OMML 公式对象，图片公式可经 Windows OCR 产出带校对标记的 LaTeX 候选。任务取消、逐页阶段进度、断点续传、合并单元格与嵌套表还原、真实 PDF 样本评测均已提供。模型级公式识别由**进程内 pix2tex**承担（项目统一 Python 3.12，模型实例常驻复用），真实排版公式评测基线见上文。剩余限制：当前工具沙箱对 3.12 孙进程禁用事件循环与回环 TCP，ASGI / 真实 TCP 端到端测试在此环境自动跳过；常规机器不受此限制。

## 归档文档

能力审计、PDF 类型支持矩阵、公式等专项分析、P0–P4 演进路线，以及后续勘误与缺陷修复状态见 [CAPABILITY_AUDIT_2026-11-14.md](docs/archive/CAPABILITY_AUDIT_2026-11-14.md)。该文件为归档快照，第 1–9 节的原始审计数据不随代码改写，后续变化以文末修订记录为准。
