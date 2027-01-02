# 实现细节与评测笔记

> 本文件承载原 README 中的深层实现叙述、契约治理、评测基线与 OCR / 公式 internals，供需要细节的读者查阅。
> 概览与现行架构快照见 [ARCHITECTURE.md](ARCHITECTURE.md)，测试设计见 [TEST_DESIGN.md](TEST_DESIGN.md)，能力全景对照见 [CONVERSION_MATRIX.md](CONVERSION_MATRIX.md)。
> 口径提示：任务存储**默认 sqlite**（`storage/tasks.sqlite3`）；`CONVERT_TASK_STORE=json` 已弃用，仅为兼容旧配置保留（后续版本移除，切回 `sqlite` 首次启动自动迁移），下文出现的 `tasks.json` 指该兼容模式或历史表述。

## 可靠性

服务按**单进程单实例**运行：启动时对 `storage/instance.lock` 加进程级文件锁，重复启动会打印明确提示并以非零码退出，避免多个进程并发写同一份任务状态。任务状态写入采用「临时文件 + 原子替换」（json 模式）或 SQL CAS（sqlite 模式），写一半失败不会损坏已有数据；删除任务使用带 `id + version + 终态` 条件的原子删除（`purge_terminal_versions`），与续传的 CAS 重置互斥，避免删除期间任务被续传后误删输入 blob。服务重启时会把残留的 `PENDING` / `RUNNING` 任务及其阶段、当前阶段与取消标记一并收敛为失败态，避免任务永久停在「处理中」。需要多实例时，为每个实例配置独立的 `CONVERT_STORAGE_DIR`。

所有耗时操作（格式转换、文档操作、同步/流水线 OCR、文档分析）都经统一的 `TaskExecutor` 受并发闸约束；同步 OCR/分析端点通过 `asyncio.to_thread` 脱离 anyio 请求线程，避免等待闸门时占满轮询线程池。关闭前会等待已提交的后台任务完成，**只有全部结束才释放实例锁**：若超时仍有任务在跑，保留锁并记录错误日志以避免并发写；批内并行改用守护线程，因此关闭超时后不会阻塞解释器退出（残留任务下次启动按中断恢复）；若只剩未启动的后台任务，则安全撤销后释放。上传与结果 blob 由常驻清理循环按 TTL 回收，进行中任务引用的文件不会被清理；同步下载的一次性结果（`POST /api/ocr`）在响应发出后立即回收。结果 blob 过期时，对应任务会同步收敛为失败态（错误码 `result_expired`），不会停留在「已完成」却指向已删文件。上传请求体在 ASGI 层按实际接收字节边收边计数（`UploadBodyLimitMiddleware`），分块上传超过 `CONVERT_MAX_BATCH_MB` 容差也会在解析 multipart 前返回 413。

进程级共享资源（RapidOCR 实例、SLANet+ / TableFormer ONNX 会话、pix2tex 公式模型、Office 常驻宿主池、页数校验用 Office 引擎）归 `infrastructure/resources.py` 的 `ProcessResources` 统一持有：懒加载槽线程安全，模型缺失或加载失败记一次日志后记住不可用、不再重复尝试，宿主池首次使用时创建；`close()` 关闭宿主池并释放会话，进程退出由 `atexit` 兜底，测试用 `reset_process_resources()` 或各模块的 `reset_pool()` / `reset_model()` / `reset_rapidocr_engine()` / `reset_pix2tex_model()` 重新加载，不再各自维护模块级全局变量与锁。

## OCR 与文档分析（P1）

`POST /api/ocr/analyze` 对上传的 PDF 做**零依赖**分析：逐页文本层检测、按阅读顺序排序的版面块提取，返回 `page_count`、`text_pages`、`scanned_pages`、`needs_ocr` 与文本预览。该能力基于已安装的 PyMuPDF，始终可用。

OCR 引擎状态由 `GET /api/transformations` 的 `kind=ocr` 项返回；`POST /api/ocr` 把扫描件 PDF 转为可搜索 PDF（隐藏文本层）或 TXT。`OcrEngine` 是可插拔端口：项目统一 Python 3.12 后，`winrt-runtime` 与各 `winrt-Windows.*` 包可通过 `pip install -e .[ocr-windows]` 一条命令安装，Windows 内置 OCR 开箱可用；Tesseract / RapidOCR 仍是可选备选。引擎按运行时探测结果选择，能力矩阵显示实际可用状态与原因，不静默失败。

OCR 页面渲染统一走 `iter_render_pages` 生成器（文档只开一次、逐页产出 PNG，`render_pages` 是其列表包装）；Tesseract 与 Windows OCR 逐页消费并在页末清理派生临时图，长扫描件的位图内存与临时盘峰值约等于单页工作集。

OCR 运行时按 `RapidOCR → Tesseract → Windows OCR → 明确降级` 顺序探测：Tesseract 通过 PATH 自动发现并读取 `--list-langs`（同时解析 stdout/stderr）探测已安装语言包，默认选用 `chi_sim` / `eng`；请求语言未安装时回退到已安装语言并在 OCR 状态原因中明确提示；任一引擎就绪即自动启用，无需改代码。

`POST /api/ocr/pipeline` 是阶段化任务模型的第一个垂直切片：创建任务后按「文本层检测 → 页面渲染与文字识别 → 结果写出」三阶段推进，阶段状态、聚合进度、产物与任务状态随任务存储持久化，可通过 `/api/tasks` 与前端任务卡片查看。任务以 `TaskKind.OCR_PIPELINE` 标识，失败/取消时保留源 blob 供续传，成功后才回收源文件。可搜索 PDF 使用 PyMuPDF 内置简体中文字体写入隐藏文本层，中英文均可检索。

`POST /api/operations` 使用同一任务模型：提交时先经 `validate_operation_params` 在落盘前校验静态参数（非法返回 400 且不保存 blob；CLI/批量模板对应退出码 2），通过后立即返回 `task_ids`；任务记录 `operation` / `operation_params` / `inputs`（多文件操作的完整输入），由 `OperationTaskUseCase` 在后台按并发闸执行，结果名取能力的 `result_name`；进度、取消、续传与下载复用 `/api/tasks`，不再占住请求线程直到处理结束。`RunDocumentOperationUseCase` 保留为同步执行入口，供 CLI 与测试复用。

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

**Word 公式写回**：`txt / md → docx` 会用同一启发式识别疑似公式行，把 LaTeX 候选转成 Word 的 OMML 结构（`m:oMathPara` / `m:sSup` / `m:sSub` / `m:f` / `m:rad`，以及 `array/matrix/pmatrix/bmatrix/Bmatrix/vmatrix/Vmatrix` 矩阵 `m:m`、`\overset/\underset/\stackrel` 上下叠标 `m:limUpp/m:limLow`），生成**可在 Word 中继续编辑的公式对象**而非纯文本；普通段落保持不变。这是结构化写回，不代表公式识别模型。`omml.py` 在清洗 LaTeX 时会同步去掉矩阵内的 `\hline/\hdashline/\cline` 等纯装饰命令，不破坏矩阵行列解析。

## 表格结构还原与 OCR 质量

`pdf→xlsx` 已作为独立转换器接入能力矩阵：先用 PyMuPDF `find_tables()` 的线框策略检测，无结果时回退到文本对齐策略（**无线框表格**）；相邻页且重复表头、列数一致的表格会**跨页合并**为一张 sheet 并去掉续页表头；全空行会被剔除。每张表写入一个 Excel sheet，单元格写入时做公式注入防护。线框策略的 `extract()` 会用 `None` 标记被合并覆盖的格子，据此推断横向 / 纵向**合并单元格**并写出 Excel `merge_cells`，跨页合并时合并区随行号偏移；文本对齐策略返回空串，不会产生误判的合并区。**嵌套表**通过同页 bbox 包含关系识别：PyMuPDF 会把内嵌表压成父表的一个字符串单元格，实现会把它替换成引用标记，并把内嵌表写到名为 `表N_内嵌` 的独立 sheet，避免数据重复。无文本层的扫描页（线框/文本策略都为空）自动进入 **OCR 表格重建**：按 200 dpi 渲染页面，复用扫描件 Word 链路的 `build_table_with_image`（框线网格 / 投影聚类 / 结构模型）与 OCR 结果，把矩阵与合并区写入工作表；页内文本层为正的文字版 PDF 仍只走 PyMuPDF，不触发 OCR。仅当整份 PDF（含 OCR 重建）都没有表格时返回明确错误。

OCR 流水线支持 `CONVERT_OCR_MIN_CONFIDENCE` 与 `CONVERT_OCR_LANGUAGES`。阈值**只用于标记、不丢弃文本**：识别阶段结束后统计低置信度行，把「N 行低于置信度阈值，建议人工校对」写入阶段 `message`，可通过 `/api/tasks` 的 `stages` 查看；配置语言后 Tesseract 按探测到的已安装语言过滤，请求语言缺失时回退并在状态原因中提示。OCR 预处理在两遍识别前先做**几何矫正**：`ocr/perspective.py` 检测纸张四角（面积 ≥45%、角点偏移 ≥8 px、内角偏差 ≥2° 才生效，白底扫描件不动），把斜拍四边形透视变换为正矩形；随后 `ocr/curvature.py` 用 Otsu 墨迹二值化与 24 条竖向投影估计各行文字的纵向弯曲，去除线性倾斜后仅保留幅度 ≥0.3% 页高、平滑且相关性达标的非线性弯曲量，用 `cv2.remap` 逐列纵向拉直并保持原图尺寸（直页、线性倾斜、少文本、暗图或损坏输入原样返回）；任一矫正生效时与原图识别结果按综合分择优，矫正失败或未装 OpenCV 时原样继续，不产生回归。OCR 识别阶段消息除低置信度行数外，还汇总页级红章提示（已启用 R 通道去章，仍可能缺字）、疑似水印重复文字（按页统计关键词重复 ≥3 次或任意短语 ≥6 次）与疑似相机水印行（Shot on/机型/小米 AI 摄影等，短行才匹配），仅提示、不删除正文；透视矫正生效时追加「检测到拍摄透视，已做梯形矫正并择优」，弯曲/书脊卷曲矫正生效时追加「检测到页面弯曲/书脊卷曲，已做纵向矫正并择优；如边缘仍弯曲建议重新扫描」。

## 阶段化与统一能力

任务支持阶段计划、阶段进度、多产物与取消令牌：`/api/tasks` 返回 `stages`、`current_stage`、`artifact_names`、`cancel_requested`，供 OCR / 版面分析等多阶段流水线使用；现有单阶段转换仍保持原有 4 态与进度语义，阶段状态随任务存储持久化。

`POST /api/tasks/{task_id}/cancel` 是**协作式取消**：只标记 `cancel_requested`，不抢占正在执行的转换。批次转换与 OCR 流水线在每次状态提交前重取任务并检查该标记；`CancellationProbe` 还把取消标记下推到 `ConversionContext`，PDF 转文本、PDF 转图片、表格提取与扫描件 OCR 的**页级循环**每页检查一次；`context.progress` 在回调前后各检查一次取消，进度写库遇到并发取消会把 `TaskCancelledError` 原样抛回转换器（不再被进度异常兜底吞掉），RapidOCR 并发路径取消时撤销排队中的页；PDF 分块并行的 `ProcessPoolExecutor` 在取消时撤销排队切片并终止运行中的子进程，不再等待全部切片完成。命中后收敛为失败态（`error_code=task_cancelled`）、把所有未完成阶段标为失败并回收结果句柄；对终态任务请求取消是幂等空操作。LibreOffice 等外部子进程调用无法中途打断，只能在任务边界生效。前端任务卡片对进行中任务显示「取消」按钮。进度轮询采用 800ms 正常间隔、失败时指数退避（上限 8 秒）、连续 8 次失败后调用 `stopPolling()` 停止并恢复「一键转换」按钮；每次只查询未终态任务 id，用轮询代次丢弃中止后的过期响应，并用 `AbortController` 在页面隐藏或离开时中止请求、重新可见时恢复。

`POST /api/tasks/{task_id}/resume` 提供**断点续传**：服务重启中断、取消或执行失败的任务，只要原始上传 blob 仍在（TTL 内），就会经 `ConversionTask.requeue()` 重置为 `PENDING`（清错误、结果、产物与阶段状态并递增 `version`），再由后台任务按 `TaskSnapshot.kind`（`TaskKind`: conversion / operation / ocr_pipeline）分派回 `RunBatchUseCase`、`OperationTaskUseCase` 或 `OcrPipelineUseCase` 重新执行；输入已过期（多文件操作要求全部输入仍在）则返回明确提示要求重新提交。`GET /api/tasks` 的 `resumable` 字段按 `status=FAILED` 且输入 blob 存在精确计算，前端只对可续传任务显示「继续」按钮，不会给出点了必然失败的入口。续传成功后会立即 `discard` 旧结果与中间产物 blob，避免反复续传堆积孤儿文件。

`GET /api/transformations` 是**唯一能力数据源**，把格式转换、文档操作与 OCR 合并为一张能力表（`kind` 区分 `conversion` / `operation` / `ocr`）。前端只请求这一个接口，`splitCapabilityView()` 从中派生目标格式卡片、分类操作列表与 OCR 状态，能力中心按类别分组显示全部三类；加载失败时各区域同步降级。应用层通过 `ArchiveWriter` 以及 `UploadStore` / `ResultStore` / `BlobCleaner` 窄端口使用存储能力，不再直接操作文件系统。

## 图片导出与像素格式（P1 / P2 第一批）

图片导出选项统一收敛到领域值对象 `ImageExportOptions`（任务持久化 / API Form / 前端高级面板同源）：
颜色模式含 RGB/RGBA/灰度/索引色/1-bit 二值，索引色支持 `palette_colors` 与 `dither`（先构造目标颜色数的
调色板，再按 `dither` 量化，避免 Pillow `quantize(colors=...)` 忽略抖动参数）；TIFF 支持 none/LZW/ZIP/
CCITT G4 压缩（G4 自动二值化为 mode 1）。16-bit 仅 PNG/TIFF 生效：灰度保留真实 16-bit，RGB/RGBA 由
8-bit 提升（`v*257`），由 `image_pixel_codecs.py` 纯 Python 写 PNG IHDR 16-bit 与 TIFF（含 LZW 和
多页 IFD 链）；其他目标自动降级 8-bit。多帧策略 `frames=all/first` 控制多页 TIFF、GIF/WebP/AVIF/HEIC 动图；
`ico_multi_size` 写出 16–256 多尺寸 ICO，小于 16px 的合法图片按原尺寸写出避免强制放大失败。

ICC 色彩管理使用 `icc_profiles.py` 内嵌的 ICC v2 matrix-shaper profile（sRGB / Display P3 / Adobe RGB，
纯 Python 生成，绿色版不依赖系统 `.icc` 文件），策略 `icc=keep/strip/srgb/display_p3/adobe_rgb`；
转换采用相对比色并保留 alpha，仅对 JPG/PNG/WebP/TIFF/AVIF/HEIC 的 RGB/RGBA 输出生效，灰度/索引色/二值不嵌入
RGB profile。

P2 第一批（2026-12-16 第四十一轮）：AVIF 通过 Pillow >= 11.3 内置 libavif 编解码（当前环境 Pillow 13.0.0 / libavif 1.4.2，无新增依赖，
支持质量/目标体积/透明/ICC/EXIF/动图/色度采样）；HEIC 写出复用已打包的 `pillow-heif`（需内置 x265
编码器，缺失时该方向探测为不可用）；PSD 通过 Pillow 原生 PSD 读取合成图，只导出合并图不解析图层，
`embed_images_to_pdf` 同样把 PSD 当单帧合成图处理（不 iterate 图层）。P2 第二批（第四十二轮）：相机 RAW
只读解码（可选 `raw` extra，rawpy/LibRaw，全尺寸 sRGB 8-bit）已落地；JXL（GPL-3.0 阻塞）、CMYK 印刷链路
（无可再分发 ICC，拒绝假 CMYK）、HDR（浮点/EXR 与 tone mapping）已按所有者决定明确不做，无部分实现残留，
见 `docs/FORMAT_EXPANSION_PLAN.md` §8.4。

## 端口与契约治理

存储能力按角色拆为 `UploadStore` / `ResultStore` / `BlobCleaner` 三个窄端口，用例只依赖自己需要的那一个；组合协议 `FileStorage` 仅供同时需要多能力的用例使用。`OperationCapability` 自带保真度，统一能力表逐级传递而不再凭空赋值；分析快照的 `region_counts` 是只读映射，跨层由响应模型显式投影为普通字典。`CONVERT_OCR_LANGUAGES` 在 RapidOCR 分支会明确提示「内置模型，语言配置不生效」，不再静默忽略。

新增 `BlobRef` 不透明句柄后，**领域端口与整个应用层已完全不出现 `Path`**：`UploadStore` 不再暴露 `path_of`，`ResultStore` 用 `BlobRef` 分配/校验/释放结果；文档分析、OCR 引擎、可搜索写入与文档操作四类适配器改为接收 `Document` / `BlobRef`，在基础设施内部解析路径。接口层通过组合根的 `path_for` / `path_for_document` 把句柄解析为下载路径，`Path` 仅存在于基础设施与最外层适配代码中。

文档操作准入支持按输入槽位配置格式白名单（`OperationCapability.extra_accepted_formats`），例如 `pdf_edit_content` 第 1 个文件必须为 PDF、第 2 个文件必须为图片素材。操作执行期通过 `bind_source_names` 将上传原名绑定到存储路径上下文，批注清单、比较/质量报告、发票台账、分类归档、混合合并书签及错误提示统一显示用户上传文件名，不泄漏内部 blob 哈希名。

OCR 结果带**显式坐标契约**：`OcrGeometry(render_zoom, space)` 声明 bbox 是图像像素还是 PDF 点坐标，写入器按声明转换；渲染倍率由 `CONVERT_OCR_RENDER_ZOOM` 统一注入引擎，不再散落在适配器常量里。统一能力表改为可插拔来源：`TransformationSource` 端口 + 转换/操作/OCR 三个来源适配器，聚合用例只收集排序、不含任何能力定义；新增能力类型只需在组合根注册一个新来源。

所有能力（格式转换、文档操作、OCR）的可用性都改为**运行时探测**：探测原语统一放在 `infrastructure/probers.py`，`DependencyProber` / `LibreOfficeProber` 带 5 秒缓存，`ConverterRegistry`、`OperationRegistry` 与 `RuntimeOcrEngine` 在每次查询或执行时按当前环境刷新。运行期装好依赖、安装 LibreOffice / Tesseract 或修正 `LIBREOFFICE_PATH` 后无需重启即可生效。`LibreOfficeProber` 与 `LibreOfficeConverter` 共用同一个 `LibreOfficeRunner` 实例，避免探测与执行各自缓存路径；`OperationRegistry.run()` 执行前重检可用性；`RuntimeOcrEngine` 提供 `snapshot()` 让校验与识别在一次业务操作内固定同一引擎，探测过程在锁外**单飞**执行，TTL 到期不会串行阻塞并发请求；内部信号（`ConcurrentTaskUpdateError` / `TaskCancelledError`）不注册为客户端 HTTP 错误，逃逸时由 500 兜底处理。`build_ocr_engine()` 仍保留一次性探测语义，供测试与本地脚本使用。

接口层按**端点精确注入**依赖：`ApiDependencies` 只是组合根的装配契约，路由通过 `dependencies.py` 的 `ReadDep` / `WorkDep` / `TaskControlDep` / `ArchiveDep` 窄视图按需拿依赖（`/api/health` 只拿 `query_tasks`，最宽的端点不超过 5 个字段）；视图字段由 `_view()` 从 dataclass 字段生成，缺字段构造时报 `TypeError`，mypy 静态兜底（不再做运行期反射校验）。字段名与组合根一致，因此同步直调仍可传入完整组合根。上传限额由 `UploadPolicy` 提供，路由不再读取组合根的 `settings`。

任务状态治理：终态由 `TaskStatus.terminal()` 统一定义（`completed` / `failed` / `expired`），所有收敛都通过公开方法 `ConversionTask.fail()` / `expire_result()` / `interrupt()`（内部共用私有原语 `_converge()`），终态下的阶段/产物/取消写入会抛 `InvalidTaskStateError`。`expired` 专指「转换曾成功、结果文件已过期」，保留 `progress=100` 表示转换完成、**不刷新 `updated_at`**（避免 72h 保留窗口被续期），前端显示「结果已过期」并把被清理的记录标为 `task_purged`。聚合根每次变更递增 `version`，`TaskRepository.update(task, expected_version=...)` 用 CAS 拒绝旧快照覆写。CAS 冲突**不算业务失败**：执行用例重取最新态，取消优先，否则合并版本后重放终态结果；清理与启动恢复用例对单条冲突跳过并保证 `purge` 必达，不会中断整轮或让服务启动失败。健康检查与定时清理改走仓储轻量查询（`status_counts` / `list_active` / `terminal_versions_before` / `completed_since`），SQLite 通过 JSON 字段直接过滤/聚合，不反序列化全量任务 payload。清理循环除淘汰过期 blob 外，还会按 `CONVERT_TASK_RETENTION_HOURS` 删除超过保留窗口的终态任务元数据，避免任务元数据无界增长。

## 错误模型与可观测性

所有失败路径（领域异常、上传限额与 404 等 `HTTPException`、参数校验 422、未捕获异常、启动期实例冲突）共用同一个错误 envelope：响应体含 `detail` 与 `error.code` / `category` / `message` / `request_id`（校验失败另带 `context.fields`），响应头统一 `X-Request-ID`。`create_app` 注册 `DomainError` 基类处理器，Starlette 沿 MRO 覆盖全部子类，新增异常类型无需改映射表；服务端故障与内部上下文只写日志、不回显。前端错误提示附带稳定错误码，任务卡片的 `error_code` 随任务存储持久化。

每次请求生成或透传 `X-Request-ID`（仅当请求头满足 `[A-Za-z0-9._-]{1,64}` 时复用，否则重新生成以防日志/响应头注入），写入 contextvars 并出现在响应头与结构化日志中。`create_app()` 即启用 JSON 日志（所有入口一致，handler 动态绑定当前 stderr，同时写一份启动日志文件），日志字段走 `extra` 而非拼接进 message。未捕获异常由请求中间件直接生成统一 500 envelope 并记录 `request_completed`（方法 / 路径 / 状态 / 耗时）与异常堆栈，不再向上抛出导致完成日志缺失；`add_exception_handler(Exception, ...)` 保留为中间件自身崩溃时的最后防线，两者共用 `unexpected_error_response()` 生成同一 envelope。打包下载在端点内生成完整响应，异常可在推流前被 envelope 化；后端单次限制 50 个结果 / 总计 200 MB，前端对超过 50 个的已完成结果自动分批下载并给出提示。`GET /api/health` 返回任务总数与 `pending` / `running` 计数（仓储级 `status_counts` 聚合，不加载任务明细、不做磁盘探测），可用于存活探测。

测试侧覆盖多线程并发写仓储、跨进程单实例锁与重启阶段收敛。`tests/test_asgi_e2e.py` 由测试进程启动 `tests/fixtures/asgi_e2e_child.py` 孙进程，在其中用真实 `TestClient` 驱动完整 ASGI 栈，覆盖健康检查、能力表、版面分析、转换任务、结果下载与错误 envelope；请求中间件另保留同步的 `begin_request` / `finish_request` / `unexpected_error_response` 契约测试。本机沙箱对 Python 3.12 孙进程禁用事件循环（`uvicorn` 无法启动、孙进程超时），该端到端用例在此环境自动 `skip`，常规机器正常执行。

## 外部模型端点校验（公式识别）

`CONVERT_FORMULA_ENDPOINT` 在读取环境变量时经 `urlparse` 校验，必须是带主机名的 `http/https` URL，默认拒绝回环、私有、链路本地与云元数据地址（`file://` 等协议直接拒绝）；连接本机模型服务（如 pix2tex 常驻服务）需显式设置 `CONVERT_FORMULA_ALLOW_PRIVATE=1`。这是当前唯一会把文档内容或 Bearer Token 发往外部的路径，故采用 fail-fast。
## P4 数据格式互通

新增 6 条零依赖转换能力，全部纳入统一的运行时探测契约（纯标准库能力使用 `AlwaysAvailableProber`）：`JSON → Excel/CSV`、`CSV → JSON`（首行为表头）、`Markdown → HTML/纯文本`、`HTML → 纯文本`。JSON 转换器支持对象数组、二维数组、标量数组与键值对象四种形状，写 Excel 与 CSV/TSV 时统一通过 `infrastructure/csv_safety.py` 做公式注入防护（文本单元格中和、数值保持原样，发票台账复用同一实现）；Markdown 各目标（HTML/JSON/LaTeX）共用 `markdown_ast.parse_markdown` 单一解析源，HTML 渲染支持标题、有序/无序列表、代码块、引用、水平线、粗体/斜体、行内代码、链接与表格；链接按协议白名单（`http/https/mailto` 与相对路径）渲染，`javascript:` / `data:` / `file:` 等降级为纯文本以防存储型 XSS；HTML 提取会过滤 `script` / `style` 并保留块级换行。所有新转换器都在逐行循环中检查协作式取消。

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

### 转换三底线评测（`tools/eval_conversion.py`）

`py -3.12 -m tools.eval_conversion` 把 `docs/PROJECT_GOALS.md` 的三条底线量化为可重复指标：3-gram 文本召回（与 `QUALITY_REPORT` 同口径）、表格单元格保真、`DOCX` 真文本可编辑性（含 U+FFFD 检查）。5 个场景由合成样本生成并跑真实转换链路；扫描件场景用 `make_scanned_pdf()` 把电子版渲染成无文本层 PDF，以原电子版为精确真值，装配真实 OCR 引擎 + `OcrEditableDocxFallback` 评分，缺依赖时标记 unavailable。报告携带 OCR 引擎信息以便追溯基线环境。

当前基线（Windows OCR `zh-Hans-CN`，本机实测）：

| 场景 | 文本召回 | 表格保真 | 可编辑 |
|---|---|---|---|
| 线框表格 / 浮动图 / 混合版面 | 1.000 | 1.000 | ✅ |
| 双栏 | 0.988 | — | ✅ |
| 扫描件线框表格 | 0.393 | 0.000 | ✅ |

**扫描件精度瓶颈诊断**（对照实验：倍率 1.5–4.0、字号 9/14/20pt、三种排版）：

- 提高 `CONVERT_OCR_RENDER_ZOOM` 几乎无效（0.393 → 0.429），**瓶颈不是渲染分辨率**
- 字号 9/14/20pt 的横排文本召回均为 0.820，**瓶颈不是字号**
- Windows OCR 把小数点系统性读成「空格 + 全角点」（`3.5` → `3 ． 5`），三种字号全中
- 竖排单行文本召回仅 0.21–0.64，线框表格线干扰单元格识别（9pt 0.41，改用 `|` 分隔的 14pt 纯文本 0.85）

结论：扫描件精度攻坚应转向**小数点后处理归一化**与**表格线区域的版面切分**，而非调渲染倍率。

**已实施：小数点误读归一化**（`infrastructure/ocr/text_normalize.py`）：Windows OCR 行文本生成时，把「数字 + 空白 + 全角点/逗号 + 空白 + 数字」还原为半角小数点；半角 `.`、`,` 与中文句号 `。` 不动以避免误伤英文句点与千分位；公式识别链路（`recognize_image`）不经过该归一化。实测扫描件召回 0.393 → 0.429（`4 ． 2` → `4.2` 读对），全链路平均召回 0.876 → 0.883。

**已实施：表格线版面切分**（`infrastructure/converters/scanned_table.py`）：扫描件 → Word 的回退不再把整页 OCR 文本写成段落，而是逐页渲染后走区域级识别（`recognize_image_boxes`），由 `build_matrix` 做行聚类 + 列切分重建 Word 表格；单元格文本同样过小数点归一化。引擎不支持区域识别时回退到原 `OcrEditableDocxFallback`。组合根按引擎能力自动选择。

| 扫描件指标 | 整页 OCR | + 小数点归一化 | + 表格切分 |
|---|---|---|---|
| 文本召回 | 0.393 | 0.429 | **0.643** |
| 表格保真 | 0.000 | 0.000 | **0.778** |
| 全链路平均召回 | 0.876 | 0.883 | **0.926** |

剩余差距是引擎本身的漏识（`3.5`、`Qty` 在 2.0 倍渲染下未被识别），非切分或后处理问题——原始 OCR 框里就没有这些文本。

**引擎评估：RapidOCR**（`rapidocr_onnxruntime>=1.4`，`pyproject.toml` 的 `ocr-rapid` extra）：工厂在多引擎共存时优先级为 RapidOCR > Tesseract > Windows OCR，安装后自动切换，无需改配置。RapidOCR 与已有 `OcrEngine` 协议完全兼容（含 `recognize_image_boxes`），表格切分链路零改动即可复用。本机实测对比：

| 指标（扫描件表格） | Windows OCR | RapidOCR |
|---|---|---|
| 文本召回 | 0.643 | **1.000** |
| 表格保真 | 0.778 | **1.000** |
| 全链路平均召回 | 0.926 | **0.998** |
| 单元格重建 | `Qty`/`3.5` 漏识 | 9/9 全中 |

依赖成本：新增 `rapidocr_onnxruntime`（14.9 MB）+ `opencv-python`（48 MB）+ `Shapely` / `pyclipper` / `six`；`onnxruntime`、`numpy`、`opencv-python-headless` 通常已具备。跨平台可用（Windows / Linux / macOS），是精度首选默认引擎。剩余瓶颈不在规则层，若要进一步提升需换更强的识别模型。

### P0 其他格式探测与 Markdown 修复

用统一口径（对源文本做 3-gram 召回）探测 P0 其他转换格式，基线如下：

| 转换 | 召回 | 判定 |
|---|---|---|
| PDF→DOCX / PPTX / TXT | 1.000 | 达标 |
| DOCX→PDF / TXT | 1.000 | 达标 |
| PDF→MD | 0.937 | 达标 |
| DOCX→MD / HTML | 0.969 / 0.890 | 可接受 |
| MD→HTML | 0.984 | 达标 |
| **MD→DOCX** | 0.843 | **发现真实缺陷** |

`MD→DOCX` 的低分不是噪声：`TextToDocxConverter` 把 Markdown 当纯文本，`#`、`**`、`-` 等语法标记全部原样写进 Word，标题/列表/加粗样式丢失。修复：源格式为 `md` 时解析常用 Markdown 子集——标题映射 Word Heading 1–6、有序/无序列表映射 List Bullet/List Number、行内加粗/斜体/代码映射 run 样式；公式识别保持最高优先级不受影响；`txt` 源维持原行为。

`tools/eval_conversion.py` 扩展为 6 场景并把 Markdown 纳入基线，新增 `style_fidelity` 指标（标题/列表/加粗是否转成 Word 样式）——3-gram 召回不衡量样式，必须单独量化。修复后 MD→DOCX 文本召回 1.000、样式保真 1.000，平均召回 1.000。

### P0 剩余格式组合评测（`tools/eval_p0_formats.py`）

补齐 P0 中非「→DOCX」方向的量化，17 个场景按 100% 标准：

| 类别 | 场景与断言 |
|---|---|
| 图片无损互转 | PNG→BMP、BMP→TIFF：像素逐字节一致 |
| 图片有损/解码 | PNG→JPG 尺寸一致；JPG→PNG 解码像素一致 |
| 图片↔PDF | 单图→PDF 页数=1；2 页 PDF→PNG 返回 ZIP 含 2 文件；PDF→TIFF 帧数=2 |
| Office/文本互通 | DOCX→TXT/MD/HTML、PDF→TXT/MD/PPTX、DOCX→PDF、MD→PDF：内容词元不丢失 |
| 数据表格互通 | XLSX→CSV 值全等；CSV→JSON 首行表头转字典数组、值全等 |

文本类采用「内容词元不丢失」判定——结构差异（标题标记、表格管线）不算丢失，避免像早期 3-gram 口径那样制造假低分。**本批 17 项全部通过**，未发现新的转换缺陷（这些能力本已工作，本轮补的是量化基线与门禁）。`tests/test_eval_p0_formats.py` 为门禁。

评测口径修正记录：初次运行时 4 项失败均为**评测自身问题**而非转换缺陷——PDF 样本的中文未指定 `china-s` 字体被渲染成占位符（fixture bug），CSV→JSON 断言误用二维数组而实际输出是字典数组（口径错误）。

**减少 LibreOffice 依赖**：新增 `HtmlToPdfConverter` / `TextToPdfConverter`（`converters/markdown_pdf.py`），优先 LibreOffice，未安装时用 PyMuPDF `Story` 内置排版兜底（喂 Story 前先去掉 `<script>/<style>/<noscript>/<link>`，整站网页不再中途截断；`markup.html_to_text` 跳过 `hidden` 与内联 `display:none` 的重复块）。`html→pdf`、`txt→pdf` 因此不再依赖 LibreOffice（与既有 `docx→pdf`、`md→pdf` 的兜底模式一致）。`odt→pdf` 也脱离依赖：`converters/odt_pdf.py` 顺序为 LibreOffice → 仅真 Microsoft Word COM（`office_com.is_wps` 读 `CLSID\LocalServer32` 排除 WPS，WPS 打开 `.odt` 会挂起）→ 解析 `content.xml` 转 python-docx 后内置排版。剩余 `doc/rtf/xls/xlsx/ppt/pptx → pdf` 仍需 LibreOffice / WPS / Office 做高保真排版——Python 的 `python-docx`/`python-pptx`/`openpyxl` 只读写 OOXML 结构、不做排版渲染，没有成熟的开源纯 Python 替代。LibreOffice 缺失时，能力原因文案明确提示「可用 WPS / Microsoft Office 另存为 PDF」。评测中 `html_to_pdf`、`txt_to_pdf` 已纳入 P0 门禁（19 场景全过）；非 PDF 全能力矩阵见 `docs/baselines/README.md` §21。

**Office→PDF 的非阻断提示**：`Capability` / `ConversionRegistration` / `TransformationSnapshot` 新增 `hint` 字段，只对 `docx/pptx/xlsx/doc/ppt/xls/odt/rtf → pdf` 填充，分两档——LibreOffice 可用（高保真）时给轻提示「可用 WPS/Office 导出」，不可用（尽力还原）时给强提示「建议用 WPS/Office 另存为」。前端在选中目标格式时显示黄色提示条，**不拦阻转换**。理由：WPS/Office 对 Office 版式的还原确实更好，但不应剥夺用户用本工具的选择；提示只在「外部明显更优」的场景出现，避免过度劝退。

### 排版保真与 L2 版式还原（`tools/eval_layout_fidelity.py`）

「排版不跑」从主观标注变成 4 项精确指标（DOCX 无绝对坐标，故用可测代理）：

| 指标 | 断言 |
|---|---|
| 表格网格结构 | 输出表格行列数 + 单元格矩阵 == 源 PDF |
| 双栏阅读顺序 | DOCX 段序列 == `order_blocks` 给出的栏级顺序 |
| 图片相对位置 | 与图片垂直重叠的文字，在 DOCX 中紧邻图片（±1 段） |
| 行间公式定位 | 公式行转成可编辑 OMML 对象，普通文本不受影响 |

**初次实测评分仅 1/3**（表格通过、双栏与图片失败）——这是「排版跑」的真实量化证据。修复落在 `converters/docx_layout_fidelity.py`：
- `restore_reading_order`：仅对无表格/图片的纯文本双栏，按源 PDF 坐标拆分 pdf2docx 误合并的段落并重排
- `restore_image_position`：每页至多一个图片块且源 PDF 有图注时，把「图片 + 图注」配成整体放到与图片纵向重叠的环绕文字（按底行优先匹配）之后、图注下方正文之前；支持多页文档中图在任意页、多页各一张图分别保留自己的图注；图注识别 `图N` / `Figure N` / `Fig. N` 及图注在图上方的版式。无图注时单图沿用旧逻辑：把浮动图移到与其垂直重叠的文字之后；多图时**仅在单节（单页）文档**中把表格之后的图片移回表格之前，多节文档不跨节搬图（避免各页页眉页脚与插图被堆到第一页）。同页多张相邻图片（横纵间隙 ≤80pt 且只有一个共享图注候选）按组合图合并 bbox，支持一个 DOCX 段落含多张 drawing，按每页源图数量配对后与共享图注成组归位；多个独立图注或相距过远的多图仍保守跳过，避免误搬
- `restore_formulas`：用 `looks_like_formula` 保守判定，纯公式段落原地整段替换为 OMML。含英文叙述词的段落不再整段转公式：由 `_inline_math_spans` 以数学符号、上下标或运算符为锚点，保守定位行内数学片段并只把片段替换为行内 `m:oMath`，周围正文保留普通 run 与段落 `w:pPr`；遇到英文单词/句读即截断，`=` 两侧都需有操作数，含超链接/图片/换行的段落跳过重建，找不到安全片段则整段保持原样；中文叙述视为 prose（汉字/全角标点为分词边界），仅转换含字母/希腊字母的保守片段，中文整行不进公式分支
- `restore_repeated_table_headers`（`table_header` pass）：给高置信明细表首行及 2–5 层多级表头写 `w:tblHeader`（列名行向上逐层回溯短分组行，相邻层单元格数不增，必须回溯到首行且下有多行同构数据；分组行 ≤30 字、单段、无整句标点），Word/WPS 跨页时自动重复列名。对 pdf2docx 在分页处切出的独立续表：若上一页最后一张表有表头、与下一页开头表列数/列宽一致、两页之间只有空段/页码/分页分节段，且续页首行不是已有表头，则把上一表表头行复制到续表顶部并标记 `w:tblHeader`（不把续页原首行数据误标成表头）；源 PDF 自己重复了表头时不重复插入，续页前有正文/标题或列宽不同则不猜测，保证幂等
- `restore_formulas_ocr`：两阶段把启发式没处理的文本层公式行转 OMML。**阶段一（整段）**：段落 ASCII 字母数字签名与 PDF 公式行完全一致时整段替换；**阶段二（段内）**：pdf2docx 把「正文 + 公式」并成一段时，按「去空白后与 PDF 公式行文本完全一致」定位公式片段，只把片段插入为行内 `m:oMath`，周围正文仍是普通 `w:r`（保留段落属性和首个 run 字符格式）。两阶段都先按源 PDF 行框 3× 渲染裁剪图，交 `InProcessPix2TexRecognizer`（pix2tex）识别。**高精度门禁**：LaTeX 先经 `sanitize_latex` 清理 `\textstyle`/`\left`/`\mathrm`/`\sp`/`\sb` 等命令，再做三项校验——命令必须在解析器白名单内、OMML 可见文本对源签名 bigram 覆盖率 ≥ 0.6、字符数不超过源签名的 max(3×, +12)（防乱码循环）。任一不过就保留原文；同一行框只 OCR 一次；单文档最多 OCR 300 次；pix2tex 未安装时自动跳过。源文本含负号且无箭头时把 pix2tex 高频错读的 `\leftarrow` 纠正为 `-`
- 公式链顺序：`spaces / text_rescue → formula（启发式）→ formula_ocr（OCR 兜底）`，OCR 只接手启发式未转换的段落；命令白名单已覆盖矩阵环境与 `\overset/\underset/\stackrel/\begin/\end/\hline`，OCR 返回的矩阵/上下叠标可正常写回 `m:m` / `m:limUpp` / `m:limLow`

双栏样本曾因文本过长导致左右栏 bbox 重叠、栏检测失效——已修正样本使其适配栏宽（真实双栏文档本就不会重叠）。公式转 OMML 后不再计入普通文本召回（`eval_conversion` 口径同步修正），由 `formula_position` 单独门禁。

**样本局限**：4 项均用合成样本。真实复杂版面（浮动图环绕、跨页表格、行间公式混排）仍需外部样本验证；`L1 OFD`、`L2` 的真实样本启动条件保持不变。`tests/test_eval_layout_fidelity.py` 为门禁。

### 端到端与打包验证

`tests/test_tcp_e2e.py` / `test_asgi_e2e.py` 共 9 项在此环境**全部真跑通过**（之前 skip 是环境波动，手动带 `PYTHONPATH` 运行子进程确认链路完整）：健康检查、能力表（144 项）、OCR、转换、任务轮询、结果下载、归档、错误 envelope 全通。

打包规格现为 `server.spec`：exe 内置 Python/依赖，`web/` 与 `storage/` 外置到产物目录；双击 exe 启动服务并自动打开浏览器。早期 `desktop.spec` 打包曾发现 `web/` 未纳入 datas 导致桌面页缺失，GUI 入口已移除，该问题不再存在。

启动器 `main.py` 在冻结版承担四件事，顺序敏感：① 用 UDP 对替换 `socket.socketpair`，绕开 Windows 上回环 accept 卡死事件循环；② 端口从 `CONVERT_PORT` 起顺延到 +9，PID 写入 `storage/server.pid`；③ **在 uvicorn 开始监听前**申请防火墙入站放行，否则浏览器会比规则先到；④ 等 `/api/health` 真返回 200（显式禁用 urllib 代理）后才打开浏览器，健康检查失败时用 TCP 端口探测复核。

**Windows 防火墙放行**（`infrastructure/firewall.py`）：未被放行的 exe，其本机回环 SYN 会被丢弃，表现为浏览器 `ERR_CONNECTION_TIMED_OUT` 而端口其实在 LISTENING。首次运行用 `ShellExecuteW(runas)` 触发一次 UAC 加规则 `Convert Tool Local Loopback`，提权跑在后台线程、启动线程在 30 秒窗口内轮询规则是否落地，因此 UAC 没人点也不会把服务卡在启动阶段。规则是否存在由 PowerShell 内部判定并只回 `yes`/`no`——中文路径经控制台代码页转码后在 Python 侧比对不可靠。

### 真实样本验证（`tools/eval_real_samples.py`）

对 `tests/测试文件/` 的 5 份真实 PDF 跑核心链路（2 份文本层 + 3 份扫描件）。隐私约束：敏感样本只输出聚合指标，不打印正文/OCR 文本。

| 样本 | 页数 | 类型 | PDF→DOCX | PDF→MD | PDF→TXT |
|---|---|---|---|---|---|
| 无人机测图系统 | 5 | 文本层 | 10635 / 11361 字符 | ✅ 12113 | ✅ 11373 |
| 图片扫描 | 1 | 扫描件 | ✅ 141（OCR） | ❌ 无回退 | ❌ 无回退 |
| 职称评审表（带水印） | 18 | 扫描件 | ✅ 6169（OCR） | ❌ 无回退 | ❌ 无回退 |
| 资质证明 | 9 | 混合（文本目录+8图片页） | ✅ 79 / 源 93 有效字符 | ✅ 159 | ✅ 86 |
| 身份证反面扫描 | 1 | 扫描件 | ✅ 129（OCR） | ❌ 无回退 | ❌ 无回退 |

**发现的真实缺陷与修复**：
1. **扫描件单栏文本页整页丢失**（严重）：`OcrTableDocxFallback` 对 `build_matrix` 返回空的页（单栏文本不构成表格）直接跳过，输出空 DOCX。已修复为按文本框坐标顺序写段落，并补回归测试 `test_single_column_boxes_fall_back_to_paragraphs`。

**评测口径修正**：初版报告「资质证明 DOCX 79/1045 漏字」是口径错误——第 1 页 1010 字符中 955 个是目录点线填充符（`......`），`normalize_toc` 用 Word 制表位前导符渲染，不应计为正文。统一用 `effective_chars`（排除连续点线/空白）后，源 93、DOCX 79、MD 159、TXT 86，**无漏字**。MD/TXT 的原始 1122 字符只是保留了点线填充符。

**扫描件 → MD/TXT 已补 OCR 回退**：`OcrTextFallback`（`scanned_pdf.py`）把 OCR 文本按页写出，由组合根注入 `PdfToTextConverter` / `PdfToMarkdownConverter`（与 DOCX/PPTX 回退同一装配方式）。3 份真实扫描件现在全部可转 MD/TXT（图片扫描 148、职称表 6726、身份证 136 字符）。未注入回退时（如裸 `build_converter_registry()`）仍报错提示先 OCR，`tests/test_pdf_extras.py::test_pdf_to_markdown_rejects_scanned` 保留该边界。

**架构约束**：回退使用与 OCR 引擎同一个 `storage`（`recognize_lines` 登记 Document），**不把 Path 引入 domain 端口**——`tests/test_blob_ref_contract.py::test_domain_ports_have_no_path_semantics` 守住这条铁律。

### 双栏论文转 Word 的伪表格缺陷（真实样本暴露）

无人机论文（5 页双栏）转 DOCX 时，pdf2docx 把两栏正文误判成 **19 个表格**（PDF 侧 `find_tables` 检测为 0、整份文档无一条表格线）。修复：

- `reading_order.looks_multi_column`：用**行级左边缘 x 双峰**判断双栏。block 级失效（PyMuPDF 常把同一行左右栏合并成一个 block，x0 相同）；`detect_columns` 的 x 区间合并也会被跨栏标题/图表桥接。line 级双峰对真实双栏判别稳定。
- `PdfToDocxConverter`：双栏文档转 DOCX 时传 `parse_stream_table=False`，关闭无框「表格」解析；`parse_lattice_table`（线框表格）保留。

修复后：表格 19→0、段落 121→255、有效字符 10635→10650（文本不丢反更完整）。合成复现样本与回归测试 `test_double_column_pdf_avoids_fake_tables`、`test_looks_multi_column_*` 固化。

**隐私**：`tests/测试文件/` 已加入 `.gitignore`，含个人信息的真实样本永不入库；评测只输出页数/字符数/成功率等聚合指标，敏感样本连错误文案都不输出。

### 真实样本第二批（加密 / 发票 / 手写 / 超大文件）

对 24 份 PDF + 2 张图片跑全链路，发现并修复两个缺陷：

1. **加密 PDF 报错误导**：加密文件被 `_has_text_layer` 误判成「扫描件」，提示用户先 OCR，实际应先解密。三个转换器（docx/md/txt）现在都先 `_ensure_decryptable`，明确提示「该 PDF 已加密」。回归 `test_encrypted_pdf_conversion_reports_encryption`。
2. **电子发票字段抽取 0 命中**：电子发票的标签与值分属不同文本块，`get_text("text")` 按内容流输出导致「发票号码:」与号码分离，正则失配。`extract_fields` 改用 `_lines_by_position`（words 按 y 聚类、行内按 x 排序）重建行，7 份发票从 0 命中提升到 3–4/8，核心字段（发票号码/开票日期/价税合计）全部命中。回归 `test_invoice_label_and_value_on_same_line`。

**性能边界（实测）**：

| 样本 | →TXT | →MD | →DOCX |
|---|---|---|---|
| 911 页 / 111MB 文本层 | 2s | 68s | **403s / 峰值约 2.9 GB / 156.9 MB**（2026-12-19 页数守护保守档；历史无守护 110s、输出 180MB，flow 1642 页后回退固定 911 页） |
| 229 页 / 245MB 扫描 | — | — | OCR 单页 4.1s，全量约 16 分钟 |

PDF→图片/PPT/Word 的页数上限分别是 `max_image_pages` / `max_pptx_pages` / `max_docx_pages`；`max_pdf_pages` 当前不参与任何限流（装配层已不消费），PDF→txt/md/html/xml/rtf 没有页数上限。大文件转 DOCX 极慢但可完成（API 走后台任务 + 轮询）。扫描件（含手写、手机拍照）OCR 均成功，手写/拍照识别率需人工复核。

### OCR 质量门禁（置信度复核）

`ocr/quality.py` 把 OCR 的逐行置信度摊开：`assess(pages, threshold)` 汇总平均/最低/低分行，`format_report` 输出复核清单，`annotate_lines` 在低置信度行前加 `[需复核 NN%]`。`OcrTextFallback(annotate_low_confidence=True)` 可让扫描件→TXT/MD 自带复核标记（默认关闭，保持干净正文）。工具：`py -3.12 -m tools.ocr_quality_report 样本.pdf [--threshold 0.95] [--annotate out.txt] [--json r.json]`。

**实测有效性（重要）**：手写承诺书身份证号错误行 conf=0.869 被捕获；手机拍照红章区「单位…盖葚件学院」0.808、「[15日」0.875 被捕获。但**置信度不是正确性证明**——「职务：软件学党副书记」conf=0.999 却漏了「院」「委」未被标记，「联系方式」整行漏识也无 box 可评。故报告明确声明：证件号/金额/日期等高价值字段必须对照原件人工核对。字符级实测：手写件错误率 6.25%、手机拍照 17.81%，**达不到 0.001% 量级**，这是 OCR 引擎（手写数字、印章遮挡）的固有下限，门禁只保证「问题可见」，不保证「零错误」。

回归：`tests/test_ocr_quality.py`、`test_ocr_text_fallback_annotates_low_confidence`。

### 红章遮挡：R 通道抑制 + 双跑择优

`ocr/enhance.py`：红色在 R 通道是亮值、黑字仍是暗值，用 R 通道当灰度可把印章「提亮」掉而保留文字。只在检测到显著红色区域（≥0.2% 且 ≥400 像素）时尝试，且**原图与 R 通道各跑一遍 OCR，按「字符数×置信度」择优**——R 通道变差时自动退回原图，杜绝回归（身份证国徽页实测择优保留原图，无退化）。三个引擎（RapidOCR / Windows / Tesseract）均已接入；图像无法解码时安全跳过。

**实测**：手机拍照页字符级错误率 **17.81% → 2.74%**，红章区「职务：软件学院党委副书记」「联系方式：88430680」「单位：（盖章）」「2026年5月15日」全部恢复；唯一残留「软件学院」被章完全覆盖（物理丢失）。**手写数字仍 6.94%**——手写不是红色遮挡，R 通道无效（`370521…` 仍被识成 `310521…`）。

**结论**：R 通道解决「红章压字」，不解决「手写误识」与「完全覆盖丢字」。整体仍未到 0.001% 量级，高价值字段必须人工核对。

回归：`tests/test_ocr_quality.py`（红章检测/择优不回归）。

### 手写数字：身份证号校验位恢复

`ocr/digits.py`：身份证号（GB 11643）自带校验位，错误号码几乎必然校验失败。对校验失败的 18 位号码，把该行区域做「放大 ×2/×3/×4 + 二值化阈值 150/170/190」多版本重识别，**只采纳校验通过的候选**替换原值，宁可不改也不写错；合法号码不触发重识别。

实测：手写承诺书 `310521199009101216`（7→1）被纠正为 `370521199009101216`（校验通过）。该页内容字符 125/125 完全齐全，剩余差异仅剩标点全半角与签署行顺序（语义无错）。

**边界**：只对身份证号（有权威校验）恢复；金额、日期等无校验算法的字段不猜测，交由置信度门禁提示人工核对。

回归：`tests/test_ocr_digits.py`（含「不把对的改错」「无候选不改」）。

### OCR 文本后处理：标点 / 签署行 / 日期

`ocr/postprocess.py` 三条保守规则（只做有把握的还原，不猜内容）：
1. **中文标点还原**：含中文的行里把半角 `, ; : ? ! ( )` 还原为全角；数字间冒号（`12:30`）与纯英文行保持原样。
2. **签署行合并**：手写签名常被识成独立行且排在标签之前（"小老鼠" 在 "承诺人（签字）：" 之前），按「标签行以冒号结尾且其后无内容 + 前一行是短中文名」合并回去。
3. **日期横线清理**：仅在「年…月…日」日期行内删除被识成下划线的手写横线。

**实测总账**（字符级，对照人工转录真值）：

| 样本 | 改进前 | 改进后 | 残留 |
|---|---|---|---|
| 手写承诺书 | 6.25% | **0.00%**（相似度 1.0000） | 无 |
| 手机拍照（红章） | 17.81% | **2.74%** | 「软件学院」被章完全覆盖，物理丢失 |

改进链：R 通道去红章 → 身份证号校验恢复 → 标点/签署行/日期后处理。手写件内容字符 125/125 完整无误。

回归：`tests/test_ocr_postprocess.py`、`test_ocr_digits.py`。

### OCR 精度门禁（真实样本逐字比对）

`tools/eval_ocr_precision.py` + `tests/test_ocr_precision_gate.py`：真值为**人工逐字转录**，存在 `tests/测试文件/ground_truth.json`（含个人信息，该目录已 gitignore，真值不入库）；真值缺失时按约定 skip，不伪造通过。

**当前实测（5 份真实样本，字符级错误率）**：

| 样本 | 错误率 | 相似度 | 上限 |
|---|---|---|---|
| 手写-排版都有 | **0.0%** | 1.0000 | 1% |
| 手写-排版都有-带水印 | **0.0%** | 1.0000 | 1% |
| 手机拍照（红章遮挡） | **0.0%** | 1.0000 | 1% |
| 图片扫描（同一文档） | **0.0%** | 1.0000 | 1% |
| 身份证反面扫描 | **0.0%** | 1.0000 | 3% |

**门禁有效性已反向验证**：临时禁用标点规范化后立即失败（错误率 4.17% > 1%，并逐条列出差异），证明它不是永远绿的假门禁。

**真值修正记录**：先前报告手机拍照残留 2.74%，实为**真值转录错误**——「单位：（盖章）」后的红色字形是**印章章文**，不属于正文，正确真值不含「软件学院」。修正后为 0.0%。

**适用范围**：以上是这 5 份样本的结果，不是所有手写件/红章件的保证。新增样本只需在真值文件追加条目并设上限。

**两种断言模式**：
- `text` + `max_error_rate`：逐字真值比对（短文档，最严）
- `anchors` + `min_anchor_ratio`：长文档/长图不做逐字转录，改为验证关键字段是否被识别到（避免把 60 人成绩单这类数据塞进真值文件）

当前覆盖 **9 份**真实样本：逐字模式 5 份（手写×2、手机拍照、图片扫描、身份证）+ 锚点模式 4 份（试卷分析 2 页表、职称评审表 18 页、学历材料长图、承诺书长图）。

**已知局限：多栏扫描件的 OCR 行序会交错。** OCR 引擎返回的 box 是**检测顺序**（近似按 y），不是阅读顺序。承诺书长图是左右分栏（左栏长正文 + 右栏 3 行签名块，下方另有社保证明区），bbox 实测：右栏块 y=10~67、左栏正文 y=38 起，y 区间重叠 → 按 y 排序必然把右栏签名插进左栏正文中间。**字符识别本身正确**（该样本锚点 4/4 全中），错的是行序。

**多栏扫描件的 OCR 行序已接线。** `scanned_pdf.ordered_page_boxes` 复用 `reading_order.order_blocks`：当该页所有非空行都有 bbox 且行数 ≥4 时按左边缘双峰切栏并处理跨栏标题/页脚，再按栏内 y 排序；同时做自保护——排序结果若增加「行首 x 大幅左移」的回跳次数，则保留引擎顺序（4–5 栏报纸实测回跳 122→255，走保护）。`OcrTextFallback`、质量报告与 `test_ocr_reading_order.py` 均覆盖该链路。锚点模式仍只验证片段存在、不验证相对顺序，若要覆盖长文档行序需补「关键片段相对次序」断言（未做）。

### 超大文件性能（实测与对策）

| 样本 | →TXT | →MD | →DOCX |
|---|---|---|---|
| 911 页 / 111MB 文本层 | 2s | 68s | **403.21s**（2026-12-19 页数守护保守档，峰值约 2.9 GB / 156.9 MB；历史无守护 110s、输出 180MB） |
| 229 页 / 245MB 扫描 | — | — | OCR 约 4.1 秒/页 → 全量约 16 分钟 |

**pdf2docx 自带的多进程无效，分块多进程有效**：`multi_processing=True` 实测 819s vs
单进程 830s（仅 1.3%，它只并行页对象处理）；本项目改成**按页切片 + `ProcessPoolExecutor`
跨进程并行 + zip 级合并**，同一份 911 页文档 830s → 208s（3 进程）→ 151s（6 进程）→
**110s**（历史无页数守护）。加入页数一致性守护、可用内存推导并发与 ≥800 页提前固定路由后，同一份 911 页文档保守档实测 **403.21s / 峰值约 2.9 GB / 156.9 MB**，100 页文本层文档含守护实测 **25.32s**（目标 30s），图册/矢量密集 54 页 **26.19–27.81s**。数字与复现命令见 `docs/BENCHMARK.md`、`docs/baselines/README.md` 与 `tools/bench_perf.py`。

- `CONVERT_MAX_DOCX_PAGES`（默认 1500）/ `CONVERT_MAX_SCANNED_DOCX_PAGES`（默认 500）：超限时明确报出页数、按实测速率换算的预计分钟数，并建议改用 PDF→Markdown/纯文本（快 10 倍以上），而不是让用户对着无提示的长任务等待。
- 速率常量写在 `PdfToDocxConverter._guard_page_count`（文本层 0.9 秒/页、扫描件 4.1 秒/页，为单进程保守值，分块并行后会更快），实测校验过（911 页 → 提示约 14 分钟；历史无守护实际 110 秒，页数守护保守档约 403 秒）。

回归：`tests/test_p2_layout.py::test_docx_conversion_guards_huge_documents`、`test_scanned_docx_guard_uses_ocr_rate`。

### 真进度反馈（长任务可见）

此前任务进度只会从 5% 跳到 100%（`Task.advance` 有 API 但**无任何调用点**），911 页转 Word 的 14 分钟里前端进度条全程不动，用户会以为卡死。

现在改为真实上报：
- `ConversionContext.report_progress`：转换器在页级循环里上报 0–100 完成度。
- `ExecuteConversionUseCase._progress_sink`：映射到任务进度 **20–95**（5% 启动、100% 完成），按**变化 ≥2%** 节流写库（大文件页数多，每页写库会拖慢转换）；写库失败只记日志，不影响转换。
- `LocalConversionRunner.run(task, on_progress=...)` → 注入 `ConversionContext`。
- 端口向后兼容：执行器/OCR 引擎未实现进度回调时按**签名探测**（`domain/compat.py::accepts_keyword`）后降级调用，**进度不是硬性依赖**。该 helper 放在 domain 层（纯标准库），避免 application 反向依赖 infrastructure。

各路径的上报来源：
| 路径 | 进度来源 |
|---|---|
| PDF → Word | 捕获 pdf2docx 的 root logger 页级日志（`(%d/%d) Page %d`）；其「解析页 / 创建页」两轮分别映射到 0–50% 与 50–99% |
| PDF → TXT / Markdown | 页级循环逐页上报 |
| 扫描件 → Word / TXT / MD | OCR 引擎新增可选 `on_page(已完成页, 总页)` 回调，逐页上报 |

实测（200 页 PDF→Word）：转换期间仓储中的 progress 序列 `0 → 20 → 21 → … → 94 → 100`，47 个中间态、单调不减——这正是前端 `/api/tasks` 轮询读到的值。

回归：`tests/test_conversion_progress.py`（持久化、节流映射、旧执行器兼容、三种目标格式的单调性）。

### 真实样本转换保真门禁（含公式的真实论文）

`tools/eval_real_fidelity.py` + `tests/test_real_fidelity_gate.py`：对 `tests/测试文件/` 下的真实样本跑 PDF→Word，校验文字不丢、关键内容在、公式符号不丢。真值配置 `tests/测试文件/fidelity_truth.json`（含个人信息 → 已 gitignore），缺失时 skip。

**口径修正（重要）**：原「逐行 3-gram」在真实文档上**严重失真**——PDF 文本层的行边界（坐标碎片）与 DOCX 的段落边界天然不同，重排被误判成丢字。该样本上逐行 3-gram 显示召回 0.845（虚低 15%），实际字符级召回 **0.9995**。真实样本必须用：
- `char_recall`：字符多重集，顺序无关 → 衡量「文字不丢」
- `ordered_ngram_recall`：去空白后 3-gram，保序 → 衡量「顺序未乱」
（合成样本门禁 `tools/eval_conversion.py` 的逐行口径对合成样本仍有效，两者并存。）

**含公式真实样本的实测**（`利用正射影像立体像对的无人机测图系统.pdf`，5 页，双栏正文 + 跨栏浮动图 + 行内公式 + 带编号行间公式）：

| 指标 | 结果 |
|---|---|
| 字符级召回 | **0.9995** |
| 去空白 3-gram | 0.9488 |
| 关键锚点 | 6/6 |
| 公式符号 `∆` / `tan` / `ln` / `´` | **6→6 / 2→2 / 3→3 / 5→5，一字不差** |

**已知局限（历史记录，现已部分修复）**：pdf2docx 初版输出里公式只是普通文本（`oMath` 计数为 0）。流式路径由 `restore_formulas`（启发式）与 `restore_formulas_ocr`（pix2tex 识别 PDF 行框，命令白名单/覆盖率/长度三重校验）把公式行转为可编辑 OMML；页数守护回退固定版式后，`restore_formulas_fixed_layout` 先查 DOCX 内数学字体占比，再回查源 PDF 文本层的数学字体公式签名（解决固定版式把 LMMath/CMMI 映射成 Times New Roman 后读不到数学字体的问题），并读取 run 的 `w:position` 基线偏移重建 LaTeX `^{}/_{}` 上下标结构；整行只对“纯公式、无连接词/叙述词、长度 ≤80、ASCII 签名 ≥4 位”的安全行转 OMML。固定版式正文里的行内数学片段由同一函数的 inline 分支处理：`_pdf_formula_line_evidence()` 产出逐字符数学字体掩码与局部遮挡掩码，同页上下标拆成同排重叠行时默认整组跳过（仅当较窄行宽 ≤120 pt 且横向重叠 ≥15% 才判为碎片，避免正常行尾轻擦误跳过）；若长正文行（>140 pt）只被碎片极小范围擦到，则只把实际重叠的 span 记为 blocked，其余行内片段仍可转换，极窄碎片行（≤24 pt）仍整行跳过。`_inline_math_spans` 允许纯文本项与后续数学锚点之间用逗号衔接，并允许逗号分隔的前导变量链（如 `h, Q ≥1`）并入后续数学锚点，使 `min{1, (R/n + 1/(nδ2))1/2}` 这类带外层花括号的片段合并完整后再转 OMML；固定版式行内分支另可放行 `sRFr(UL)` 这类含括号的混合大小写数学标识符并合并为平衡片段（流式叙述保持关闭以拦截 `(GitHub)` 等正文括号词）。正文段落只把源数学字体占比 ≥0.35、括号平衡、无英文叙述/粘连连接词的片段替换为行内 `m:oMath`，保留周围 run、`rPr` 与 `pPr`。保留文本框定位并二次核验页数。当前默认转换 5 份 arXiv 数学论文 2534 条公式行保留率 **1.0**，同分母保守可编辑率 **0.9057**、可评估公式对象 **0.9858**（独立公式行 **100.00%**、混排行内公式 **93.08%**；分样本可评估率 `math_na` **0.9975**、`math_ap` **0.9877**、`math_ph` 1.0、`math_pr` **0.9909**、`math_st` **0.9372**）；全量 18 份含公式样本 3189 行保留率 **1.0**、保守可编辑率 **0.8812**、可评估可编辑率 **0.9687**（2026-12-19 起评测把英文叙述中的行内 OMML 与整行单 OMML 分开计，并保留原分母保守指标；历史旧口径见 `docs/baselines/formula_retention.md`、`20261219_formula_inline_metric_split.md` 与 `docs/baselines/20261218_fixed_layout_*`）。`omml.py` 已支持 `array/matrix/pmatrix/bmatrix/Bmatrix/vmatrix/Vmatrix` 矩阵（`m:m`/`m:d`）与 `\overset/\underset/\stackrel`（`m:limUpp`/`m:limLow`）；剩余未转 OMML 的主要是被拆成同排重叠行的公式碎片、源数学字体不足/含粘连连接词的片段、超长混排行与多行公式碎片。

**另一局限：pdf2docx 的 `line_overlap_threshold` 调参无效**（0.9→1.0 召回 0.8451→0.8452），说明公式丢失并非 overlap 删除所致——实测内容并未丢失。

回归：`tests/test_real_fidelity_gate.py`。

### 电子发票转 Word：矢量碎片 + 合并单元格展开（真实用户反馈）

用户反馈「发票转 docx 有一大堆乱码」。排查后确认**两个独立缺陷**，都不是乱码而是结构问题：

**缺陷一：矢量碎片。** 电子发票是**矢量绘制**的（二维码的每个模块、章文「安徽省税」的每个笔画都是独立小图形）。pdf2docx 用 OpenCV 轮廓检测圈出页面上的「图形区域」，区域内路径若全为横平竖直的线就当表格，否则整块渲染成图片——发票的表格线交错区里混进了小图形，于是被切成 **25 块**并逐块插入 Word，红色碎片散落（用户看到的「乱码」）。

修复：`min_svg_w/h` 从 2.0 提到 10.0（`pdf.py::SVG_FILTER`），让这些区域被判回表格线。**7 份真实样本字符级召回全部零变化**，图片数：发票6 25→2、发票1 8→3、论文 17→11。
（验证过的无效手段：`min_svg_gap_dx/dy` 调参完全无效——gap 只影响相邻轮廓合并，与此无关。）

**缺陷二：合并单元格被展开。** pdf2docx 不写 `gridSpan`：原 PDF 里横向合并的单元格（发票的「名称：南京中兴新软件…」「价税合计（大写）」「项目名称 规格型号…」行）被展开成多个并列格，并**把同一份内容复制到每一列**——整行内容重复。

修复：`docx_layout_fidelity.restore_merged_columns` 还原合并结构（保留首格 + 删除其余 `tc` + 写 `gridSpan`），而非简单删列（删列会丢掉真实的多列结构）。**必须按物理 `w:tc` 列表操作**：python-docx 的 `row.cells` 是逻辑视图，会按 `gridSpan` 把同一个 tc 展开成多个引用，据此删除会误删相邻单元格（实测会吃掉整行内容）。

**配套**：`docx_pdf.py` 的内置 docx→pdf 渲染器原本也用逻辑视图逐格绘制，会把合并格画成重复格；改为读 `gridSpan` 跨列绘制。

**缺陷三：椭圆监制章被切成碎片（上一版修复引入的副作用）。** 提高 `min_svg_w/h` 虽消除了碎片，却把章**整个忽略掉了**——章不是矢量，而是用**剪切路径（clip path）+ 图形组**绘制的：`get_drawings(extended=False)` 只有 17 个矢量（全是表格线），`extended=True` 才有 51 个（多出 30 个 clip + 4 个 group），章是其中的 group（rect `255.12, 22.68, 340.16, 79.37`）。其内容**不进入文本层**（`get_text()` 提取不到，属电子发票防伪设计），但页面上可见。

pdf2docx 用 OpenCV 对**页面位图**做轮廓检测找「SVG 区域」，于是把章切成几十个笔画碎片逐块渲染成图片——这就是用户看到的红色乱码。

正确修法（`convert_tool/infrastructure/converters/vector_raster.py`）：转换前把**局部矢量图形组整体渲染成一张位图**再放回原位。位图是连续像素，轮廓检测面对它只会得到一个外轮廓 → 输出 **1 张完整图**，章完整保留、无碎片，文字召回不变（0.9858）。

两个必须做对的细节（都踩过）：
1. **章图必须只含矢量、不含文字**——否则章压住的标题（「电子发票（普通发票）」）会被烘焙进图片、与文字层重复。做法：先做一份删掉全部文字的副本，在副本上渲染。
2. **原 PDF 里移除矢量必须用 redaction 且 `text=PDF_REDACT_TEXT_NONE`**（只删矢量、保留文字）。早期实现用白色矩形覆盖，会把压在章下的标题一并遮掉——pdf2docx 会丢弃被图形遮挡的文字行，标题因此被拆成「子发票（普通发票）」、「电」字飘到右上角。（`apply_redactions` 是 **Page 级**方法，不是 Document 级。）

结果对比：图片数 25（碎片）→ 5（二维码 + ⊗ + 3 张完整图形组），椭圆章完整可见「全国统一发票监制章 / 国家税务总局 / 安徽省税务局」，标题为完整单 run。

**已知局限**：发票页边竖排的「下载次数：1」会丢失——它正压在右侧骑缝章区域上，而 pdf2docx 对 SVG 区域**一律隐藏该区域文字**。此为基线既有行为，非本次引入。

**与 PDF 原件的逐项差异**（电子发票 6，Word 打开 DOCX vs 原件）：

| 项目 | 原件 | DOCX 输出 | 归属 |
|---|---|---|---|
| 椭圆监制章 | 完整，压在标题上 | 完整保留为一张位图 | 已修 |
| 标题「电子发票（普通发票）」 | 居中完整 | 完整单 run | 已修（曾被白色覆盖拆散） |
| 表格合并结构 | 跨列合并 | `gridSpan` 还原，无重复列 | 已修 |
| 矢量碎片 | — | 25 张碎片 → 5 张（无碎片） | 已修 |
| 标题下红色双线 | 有 | **丢失** | pdf2docx 既有行为（DOCX 内 `pBdr`/`tblBorders` 均为 0） |
| 页边竖排「下载次数：1」 | 有 | **丢失** | pdf2docx 既有行为（文字被 SVG 区域隐藏） |

后两项是装饰性/下载标记信息，不影响数据与可编辑性，但属已知差距，如实记录在此。

回归：`tests/test_docx_merged_cells.py`（碎片数量、相邻重复单元格、gridSpan 写入、渲染器跨列）。

### 票据按坐标重建：WPS / 数科 Suwell 的做法（`pdf_form_layout.py`）

上面的修复都是在 pdf2docx 的**文本流重排**上打补丁：能消除碎片与重复列，但明细表的列宽、行高、字体、边框颜色、图片位置仍是「重排后的近似」。WPS 的发票转 Word 之所以接近无损，不是重排算法更强，而是**放弃重排、按坐标重建**。

本地有一份同源参考件 `tests/测试文件/电子发票 (6).docx`（生成引擎 `Suwell`，即数科 OFD/PDF 阅读器）。拆解它的 XML 可以清楚看到做法：

1. **页面几何照抄**：`pgSz` 直接等于 PDF 的 595.3×396.9 磅，页边距压到 12.4/1/20/0，页眉用三栏（标题 420.9 + 标签 48.1 + 数值 112.9），靠分栏符把「发票号码/开票日期」放到右侧——不是用空格或右对齐硬凑。
2. **一张细网格表**：网格列不是「肉眼看到的列」，而是**所有矢量竖线 + 明细表文本槽位**的并集（参考件 10 列，本项目 11–13 列）；跨列靠 `gridSpan`，跨行靠 `vMerge`。这样「购买方信息」这种竖排窄列与 8 列明细表能共存于同一张表。
3. **列宽 / 行高 / 边框全部来自坐标**：`gridCol w` = PDF 竖线间距（twip），`trHeight` = 横线间距，`tcBorders` 只写 PDF 里真实存在的边，颜色 `800000`、粗细 `sz=4/6` 取自描边。
4. **文字用「缩进 + 段前距 + 制表位」定位**：每个单元格的段落写 `w:ind left = 文本 x0 - 单元格 x0`、`w:spacing before = 文本 y0 - 单元格 y0`，行内大间距用 `w:tabs`。因此字体可以保持楷体/宋体、字号 9/8.5/12、颜色深红/黑，位置仍与 PDF 对齐。
5. **图片绝对锚定**：二维码、监制章、标题下双横线、⊗ 全部渲染成 PNG，用 `wp:anchor` + `positionH/V relativeFrom="page"` 放到原坐标；压在标题上的章设 `behindDoc=1`。竖排的「下载次数」用旋转 90° 的 `wps:wsp` 文本框。
6. **竖排标签**：`购买方信息 / 销售方信息 / 备注` 在 PDF 里是**逐字横排、纵向堆叠**（`dir` 仍是 (1,0)），必须结合「有竖线的窄单元格 + 全是单个汉字 + 纵向连续」识别，写 `w:textDirection val="tbRlV"`；明细表里同列的两个「打」是两行数据，不能合并。

实现落在 `convert_tool/infrastructure/converters/` 下四个模块（2026-12-11 拆分）：`pdf_form_layout.py` 只做识别与编排，`form_layout_types.py` 存数据与常量，`form_layout_geometry.py` 做框线/文本/单元格提取，`form_layout_docx.py` 负责 OOXML 写出：

- 触发条件很窄：页面文本含发票/票据/增值税/行程单等关键词，且能用长横线 + 长竖线围出表格区域，全部页面都满足才启用；否则仍走 pdf2docx。
- 处理顺序：`_collect_rules` 合并共线框线 → `_table_region` 圈表格 → 按横线切「带」→ 带内有竖线按竖线切列、无竖线按文本槽位切列 → `_group_lines` 切行 → 生成 `w:tbl`。
- 实测 7 份发票样本：字符召回全部 1.000，表格 6–11 行 × 12–13 列，行高合计与表格区域高度误差 < 1 磅，文字 x 坐标与 PDF 误差 ≤ 0.3 磅。
- 图片数量 4（二维码、监制章、双横线、⊗），监制章从「删掉文字层的副本」渲染，标题不会被烘焙进图片。

回归：`tests/test_pdf_form_layout.py`（真实样本：网格闭合、竖排标签、边框颜色、文字坐标、字符召回、非票据不误判）；`tests/test_pdf_form_layout_synthetic.py` 用合成票据 PDF 兜住「识别 → 坐标重建 → DOCX 出表」主链路，不依赖被忽略的真实样本。

### 统一保真架构：页面画像 → 引擎选择 → 元素级保真链

上面「票据走坐标重建、其余走 pdf2docx」仍是**两条互不相干的路径**：判定靠整份文档的关键词，字体保真只在票据路径上有，通用路径缺字体修复。现在改为三层结构，实现在 `convert_tool/infrastructure/converters/fidelity/`：

1. **页面画像（`profiler.py`）**：逐页量出表格区域面积占比、区域内文字占比、文本左边缘列数、页面方向，票据关键词只作弱信号。分数 ≥0.70 判表单型、≤0.35 判正文型、中间为混合型。长文档只取前 12 页画像（`DocumentIR.sampled` 标记），避免整本探测拖慢转换。
2. **引擎选择（`engine.py`）**：全表单页 → 坐标重建；其余（含混合）→ pdf2docx。混合文档不交给坐标引擎，因为那会把正文按票据排版吞掉。选择结果带 `reason`，可在日志里追溯。
3. **统一保真链（`chain.py`）**：目录、版面、双栏阅读顺序、图片位置、表格/合并单元格/无框表格/重复表头（含续页无重复表头自动回填）、标题、英文空格恢复（`spaces.py`，从源 PDF 文本流恢复 pdf2docx 丢弃的单词间空格）、文字兜底、公式、公式 OCR、页眉页脚、竖排文字、字体、流式源行锁定（`flow_lines.py`，封面型文档沿用严格路径；其余单栏页含英文/数学论文走通用路径：按节边距计算相对缩进并允许负缩进、中文语境下存在真实字号差且水平相邻的同行基线片段保守合并（英文公式碎片不借该规则合并）、中文密排行使用更大的负右缩进余量避免源行被 Word 自动折行、允许重排 pdf2docx 已写普通换行的段落、页首首段用 1pt 占位空段对齐源基线、居中多行标题按中心对齐拆段、多栏判定用合并前的原始行块跨页中线比例而非右半页起笔比例；忽略页边旋转/竖排水印行，避免其按基线插入正文顶开整页；脚注式超大孤立基线跳变不写入段前距，避免下页整体下移；通用路径跳过多列 `w:tab` 表格行，防止 tab 停靠位丢失引发折行，但多个 `[0001]<Tab>正文`（含段号后空格、连续 Tab）专利段被合并且移除段号 Tab 组后无剩余分列 Tab 时按正文源行处理；页首基线对齐仅用于无自动行高内联图片/表格的纯文本页首，把图片下方题注排除在外；按源 PDF 行强制断行、字距补偿、重算段前距/缩进，在封面表格顶满页面时小幅压缩末表行高，并对能单行精确匹配源行的内嵌图形文本段只修正段前距/exact 行高、保留原 run 与缩进）源行匹配最多向前看 160 行且跨页 ≤2 页，防止参考文献中的重复 DOI/标题把 cursor 甩到文末；含 OMML 公式的段落不改写 run，但按 `w:t+m:t` 可见文本匹配源行后重算段前距与精确行距（近似匹配需冻结命中行快照，单行公式若沿用 pdf2docx 定位用超大精确行高则回落为字号派生行高，避免把后续表格/页脚带入行距并顶开整页；前段因带图/复杂结构跳过时，后段按源行序列紧邻同页前一行重锚段前距，防止绝对 `before` 把首页 TOC 顶出孤立页）；源页底部连续且固定偏移的纯数字页码在紧跟分节符/文末/重复页眉时从正文移除并迁入 Word 页脚 `PAGE` 域。`table_rules.py` pass（`table_rules`，仅在 pdf2docx 流式引擎启用）把 DOCX 表格行文字逐一匹配回源 PDF 文本行，按源矢量框线还原四边显隐与 `single`/`dotted`/`dashed` 线型、线宽、颜色，并把同一单栏区域里源 PDF 之间没有横线的连续整行合成一个逻辑单元格（保留段前距）；表单/坐标引擎在 `form_layout_geometry.py` 的 `Rule` 上直接携带源线型，写 `tcBorders` 时使用 `rule.style`，并把单栏带内无框线的多行合并为一行多段，避免 Word 显示表格网格线。共 17 个 pass，每个显式声明适用的引擎与页面画像。两引擎共用同一条链，坐标引擎已做好的项目由 pass 判为空操作或显式跳过。**字体 pass（`font.py`）对两引擎都适用**，按「整段文字匹配 PDF 文本行 + 单 run 文字唯一匹配 PDF span」的保守策略写入字体/字号/颜色，并兜底把残留的 PDF 内部字体名（如 `CMR10`）重映射为 Word 通用字体，补上了通用路径此前的空白；`_KEEP_FONTS` 保护已落成 Word 字体的名字不被二次映射。

三个契约由 `tests/test_fidelity_architecture.py` 锁住：有关键词但无框线不能判表单；混合文档不能走坐标引擎；字体 pass 必须声明对两引擎都适用；单个 pass 抛异常只记 `skipped`，不影响后续 pass。

`pdf.py::convert` 现在是三段式入口：`_collect_facts`（事实采集，含单页密度/多栏探测）→ `fidelity/decision.py::decide`（**纯函数**决策，不做任何 IO）→ `_run_plan` 按计划执行 → 页数守护/`FidelityChain().run(...)`。决策层把「扫描件 / 显式保留原版式 / 坐标重建 / 保守直落固定版式 / 单页多栏直落 / pdf2docx」六条路线收敛成一张可枚举的表，阈值集中在 `DocxThresholds`（图册密集：≥20 页 + ≥20 MB + ≥1/4 含图页；超长：≥800 页），`tests/test_pdf_docx_plan.py` 逐条锁边界；坐标重建失败仍回退 pdf2docx，并让保真链按回退后的引擎执行。

**流式源行锁定（`fidelity/flow_lines.py` 门面 + `flow_*.py`）**：2026-12-21 按职责拆分实现（`flow_source.py` 源行抽取与页码迁页脚、`flow_match.py` 源行匹配、`flow_paragraph.py` 段落改写、`flow_body.py` 页面与 body 级校正、`flow_tables.py` 表格校正），`flow_lines.py` 保留 `restore_flow_lines` 编排并作为旧导入路径门面 re-export 全部符号；`docx_layout_fidelity.py` 的公式/表格/图片/标题 pass 同理拆到 `docx_formula_text.py` / `docx_formula_fixed.py` / `docx_formula_ocr.py` / `docx_tables.py` / `docx_figures.py` / `docx_titles.py`，原模块保留阅读顺序修复与门面。源行抽取使用 PyMuPDF `rawdict` 字符坐标，区分 PDF 真实空格/明显词间距与逐字形定位产生的合成空格；重写 Word 行时过滤 `RANCLI`、`queryCellpower` 等代码标识符内部的伪空格并折叠连续空格，避免 Word 在这些位置提前折出 `pow/er` 孤儿行。对同时含中文与长 ASCII 代码 token 的正补偿行，字符间距只施加于非 ASCII 片段，不把 CJK 两端对齐余量压进不可断行的代码标识符内部；负补偿、纯西文行和无长 token 的普通中文行保持原规则。在目录正常化之后锁行时，先跳过 `normalize_toc` 生成的点前导目录条目（`pPr/w:tabs/w:tab` 带 `w:leader=dot/middleDot`）——目录重排后文本变成「标题+页码」，若继续参与源行匹配可能前缀命中后文同名图注并让 cursor 跳到几十页之后，导致中间正文全部失锁、页数膨胀。目录仍由 `normalize_toc` 负责。

**页数一致性守护（`page_guard.py`，2026-12-17）**：`PDF→Word` 的默认 flow 模式现在先保证输出页数与源 PDF 一致，再谈排版精度。转换后核验 DOCX 页数：本机有 WPS / Microsoft Office 时优先直接读取 Word 排版页数（COM `ComputeStatistics`，`office_com.count_docx_pages`，避免每次整份导出 PDF）；当 DOCX 是 ≥200 个 `nextPage` 分节的固定版式/整页原图产物时，先由 `docx_sections.split_docx_sections` 按每 150 节切成小 DOCX 逐块统计再求和（OPC 级只保留各块引用图片、块尾 sectPr 移到 body 级）；流式 `continuous/nextColumn` 文档或切分失败自动回退整份统计；失败或无 COM 时回退把 DOCX 渲染为 PDF 数页；页数一致才保留流式可编辑产物；初稿页数不一致时，先运行除公式识别外的全部保真 pass 再核验一次（修复分页的行距与源行锁定本身就在保真链里，只看初稿会把修复后能达标的可编辑稿一并换掉），仍不一致时自动兜底优先改用 `document_ir` 可重排/混合渲染（`page_guard._try_mixed_fallback`，正文/标题/列表/表格可重排，页数一致降为优化目标；>200 页或渲染失败才退回固定版式定位式文本框，仍失败则整页原图落版）；固定版式仍不一致或构建失败则整页原图落版（每页一张按页面尺寸锚定的图片，页数严格 1:1，最保守保留原格式）。初稿不一致的路线在修复后先过页数与版面质量门，达标才运行公式识别（`FidelityChain.run(include_deferred=False)` 之后再 `run_deferred`）；公式识别改变了分页时退回识别前的可编辑稿，不让它把已达标的稿子变成文本框。≥800 页的超长文档在默认自动模式下更提前走固定版式（`fidelity/decision.py` 的 `Route.FIXED_GUARD`），避免先分块生成超大 flow 并启动 Office 计页后再全量重建；显式 `LayoutMode.FLOW` 不拦截。显式 `LayoutMode.FLOW` 也不做页数回退：页数可能多于源文件，以可编辑优先。保真链改写后若页数变化还会再核验一次。默认自动模式在最终保真链后额外执行 `layout_quality` 行级质量门：DOCX 回导 PDF 后按同名行基线/横向位置/行宽匹配，前 40 页至少 100 个匹配行且位置分 <0.80、严格对齐 <0.60 时，即使页数一致也自动兜底（优先可重排/混合渲染，失败才固定版式）；显式 `LayoutMode.FLOW` 尊重用户选择，不做该质量回退。开启质量门且使用默认核验器时，`page_guard` 只回导一次 PDF，页数读取与版面评分共用这份渲染产物（有 Word/WPS 时由「COM 统计 + 一次渲染」变为「一次渲染」，纯 LibreOffice 环境由两次完整回导变为一次；无办公引擎时保持 unverified 跳过）。首次计页前先做分节区整理（`section_marks.normalize_pdf2docx_sections`）：把 pdf2docx 承载 `nextPage` 分节符的空段落压到 1pt 固定行距/零段距，并仅删除紧邻分节符、经像素校验为近白不透明的衬底图段落，避免满页后的分节溢出空白页；真实附图与非页末空白图不动。本机没有上述任一办公套件时无法渲染核验，跳过核验并记录日志/提示安装。`pdf_fixed_layout` 的逐页解析失败兜底（单页固定版式）仍是第一层容错，页数守护是文档级第二层/第三层兜底；票据坐标重建的表格行高改为 exact 以严格贴合源页行高，竖排/斜排文字裁图补隐藏文本节点保证可检索。固定版式文本框段落关闭 `w:autoSpaceDE` / `w:autoSpaceDN`，避免 Word/LibreOffice 在数字与汉字边界自动补空隙撑宽行；统计公报常用 `NEU-B3-Regular` / `NEU-HZ-Regular` 西文字体映射到 Times New Roman 以匹配源约 0.49em 数字宽度；中文行凯体/宋体 run 内的 ASCII 括号、数字按真实字体文件度量补负字距，且自然宽按 DOCX 实际写入的半磅取整字号计算（8.82pt 源字号落成 9pt 后不再多补正字距）；版面评测行位置/行宽按可见字形墨迹计算（行首/行尾填充空格不计入）；固定版式提取时用 `rawdict` 字符坐标裁掉首尾填充空白并收缩文本框到可见字形范围，行宽补偿只看可见文字；公开双基线 flow **0.9782 / 0.9717**、fixed **0.9773 / 0.9669**，见 `docs/baselines/20261219_fixed_layout_trim_padding_spaces.md`、`docs/baselines/20261219_visible_ink_line_metric.md` 与 `docs/baselines/20261219_fixed_layout_halfpoint_render_size.md`。测试见 `tests/test_page_count_guard.py` 与 `tests/test_layout_quality_gate.py`。

### 100% 评测标准与口径修正

项目所有者要求「所有指标按 100% 标准执行」——每个评测场景的召回、表格保真、样式保真、可编辑性**必须等于 1.000**，不设「可接受」档。达标线（`good` / `fair`）均设为 1.0，任何低于满分显示 `fail`；`tests/test_eval_conversion.py::test_all_evaluated_scenarios_meet_100_percent_gate` 是硬性门禁，新增场景低于满分直接让测试失败。

为达成 100% 修正了两处**评测口径错误**（非转换器缺陷）：

1. **跨行伪 3-gram**：`trigrams()` 原来把整个文本去空白后切分，换行也一并去掉，导致段落边界产生假组合（双栏场景的 `d.L` / `n.R`），使召回虚低至 0.988。改为**按行独立切分**，行内去空白——保留真实漏字检出能力，消除跨段假象。
2. **真值与输出结构对齐**：表格真值原先用 `" ".join(row)` 拼成单行，但转换器按单元格分行输出，逐行口径下结构不一致导致虚低至 0.542。改为逐单元格拼接真值，与 DOCX 表格结构一致。

另外探查曾发现 `DOCX→HTML` 0.890 / `PDF→MD` 0.937 的低分同样是口径错误：前者把 HTML 标签/CSS 当文本比较（转回纯文本后 1.000），后者把 `|` / `---` 表格标记当文本（去标记后 0.984）。这两项尚未纳入 6 场景评测集，后续扩展时应使用「内容文本」而非「源码文本」作为真值口径。

### P1 页面操作评测（`tools/eval_pages.py`）

`py -3.12 -m tools.eval_pages` 对页面操作做精确断言（不是模糊相似度）：生成每页带唯一标记 `PAGE_1…PAGE_5` 的 PDF，操作后校验页序、页数、旋转角、裁剪框、书签目标页。8 个场景按 100% 标准必须全部精确匹配：

| 场景 | 校验方式 |
|---|---|
| 合并 | 10 页页序为 A1–A5 + B1–B5 |
| 合并书签 | 两份各 2 条书签，层级保留、目标页偏移 +3 / +3 |
| 拆分 | ZIP 内 5 个单页 PDF，页序与文件名一致 |
| 旋转 | 每页 rotation == 90（另验证 90+90 → 180 的累积语义） |
| 裁剪 | 四边各 10%，cropbox 四坐标精确匹配 |
| 删除 / 提取 / 重排 | 页码表达式结果页序精确匹配 |

**发现并修复的真实缺陷**：`merge_pdfs` 原先只调 `insert_pdf`，不迁移书签——两份各带 2 条书签的 PDF 合并后 `get_toc()` 为空。修复：逐份读取 `source.get_toc()`，把目标页按已合并页数偏移后写入 `merged.set_toc()`；兼容 4 元组条目（含命名目标）。修复后书签完整保留且页码偏移正确。`tests/test_eval_pages.py` 是 100% 门禁，`tests/test_p0_operations.py` 补了书签合并回归。

### P2 审计（OCR / 版面分析 / 公式）

对 P2 现状做覆盖与精度审计，结论：

**已充分覆盖**：
- OCR 三引擎回退链（RapidOCR > Tesseract > Windows OCR）、阶段化流水线、共享内核、环境探测，约 2230 行测试；
- 字段抽取、分类归档；
- 表格重建（线框 / 无线框 / 跨页 / 合并单元格 / 嵌套表）、栏级阅读顺序、版面区域分类。

**测试性质缺口**：P2 测试大多断言「结构存在、字段正确、置信度标记」（如 `assert regions`、`confidence < 1.0`、`"校对" in note`），**没有对解析精度设 100% 硬门禁**——与 P0（6 场景召回全 1.0）、P1（8 场景精确匹配）不同。唯一量化评测是 `tools/eval_pix2tex.py`，但基线未纳入门禁。

**唯一明确的未达标项：公式识别精度**（本机实测 pix2tex 0.1.4）：

| 指标 | 数值 |
|---|---|
| 8 条公式平均归一化相似度 | **0.770** |
| 精确匹配（归一后） | 1 / 8 |
| 相似度 ≥ 0.8 | 4 / 8 |

低分样例：`E = mc^2 ± 2` → 相似度 0.198（识别成完全无关的复杂式）；`\frac{a}{b}+\sqrt{c}=d` → 0.613（分母/系数误读）；`α+β=γ` → 0.788（γ 读成 y）。高分项（求和 0.967、积分 0.962、`a²+b²=c²` 1.0）说明模型能处理规整排版，但对±、复合分式根号与小字符不稳。

**性质判断**：这是**模型能力上限**，不是代码 bug——与 P0/P1 的「口径修好就满分」不同。经所有者决策，不接外部模型，采取**修评测口径 + 明确边界**：

- `tools/eval_pix2tex.py` 新增 `semantic_normalise` / `semantic_equal`，在排版归一之上保守折叠 OCR 常见的等价误读：变量大小写、等价号 `\\equiv`、`\\mathcal{V}` 等命令花括号、`\\+` 转义、外层包裹花括号。**不动** `\\frac{a}{b}` 的分组花括号，防止假阳性（`\\frac{a}{b}` 与 `\\frac{ab}` 必须判不同）。9 条测试覆盖等价判定与假阳性防护。
- 报告每条公式带 `verdict`：`equivalent`（语义等价）/ `near`（≥0.8 近似）/ `mismatch`（真错误，附「需人工校对」标注）；summary 区分 `semantic_equivalent` 与 `mismatch`。
- 修正口径后本机基线：严格相似度仍 0.770，但**语义等价 4 条**（此前被严格口径冤枉：`E=mc^2`、`x_i+y_j=z_ij`、积分式、`a²+b²=c²`）、near 1 条（求和式 `i`→`j`）、**真错误 3 条**（`E=mc^2±2`、`\\frac{a}{b}`、`γ`→`y`）。

**明确边界**：真错误 3 条是 pix2tex 0.1.4 的能力上限，产物一律标「需人工校对」，不冒充可用公式；这是主动风险披露，不是评测放水。

### P3 编辑审计与文本替换方案

目标文档 P3 要求「像 Word 那样直接改 PDF 文字/图片」。遗留项 L3 已评估：完整 WYSIWYG 编辑器需自研排版引擎，>16 周，不建议立项。本轮审计可行性，判断存在一条**低成本、高价值的近似路径：文本替换（查找→替换）**，覆盖改错别字、换公司名 / 日期 / 金额等高频需求。

**技术验证**（PyMuPDF，本机实测）：
- `page.search_for(text)` 能精确定位目标文本的 bbox；
- `add_redact_annot` + `apply_redactions()` 能底层删除原内容；
- 在原 bbox 位置 `insert_text` 写回新文本，物理位置正确（`dict` 坐标核对无误）；
- 可从原 span 继承 `size` / `font` / `color`，替换后样式一致；
- 中文需 `fontname="china-s"`，英文用内置字体即可。

**固有局限**（PDF 是绝对定位绘制流，无回流）：替换文本长度变化时不会自动重排——
- 变长会溢出到相邻元素（实测长文本压到右侧内容）；
- 变短会留白。
这是定位式编辑与 Word 流式排版的本质差异，**无法用规则消除**，只能在产品层明确：替换适合「等长或近似等长」的修改，长度变化大时建议走「转 Word 编辑再转回」。

**结论**：文本替换作为 P3 的低成本落地形态已实施（明确标注「近似等长替换」边界），完整原地改版仍不立项。

**已实施 `pdf_edit_text`**：参数 `replacements` 为 JSON 数组 `[{"old":"张三","new":"李四"}]`（`EditTextParams` 在边界一次性解析校验，`old` 必填、`new` 允许空串表示删除）。实现 `infrastructure/operations/security.py::edit_pdf_text`：逐页 `search_for` 定位 → `add_redact_annot` 删除 → 从命中的 span 继承 `size`/`color`、用 `origin` 基线坐标 `insert_text` 写回；中文走 `china-s` 字体、英文走 `helv`；未命中任何文本则报错而非静默成功。注册为 `OperationType.PDF_EDIT_TEXT`，归入「内容编辑」分类，路由与 `web/operation-fields.js` 已接入。

**评测**：`tools/eval_edit_text.py` 7 场景按 100% 标准精确校验——中文/英文等长替换、同一原文多处替换计数、一次多组替换、颜色继承、空串删除、未命中报错。`tests/test_eval_edit_text.py` 为门禁；`tests/test_edit_text.py` 覆盖参数校验与字号继承。

**已实施 `pdf_edit_content`（块级编辑，5/5）**：一个操作按 `action` 分流五件事，参数对象 `EditContentParams`（`params.py`）在边界解析校验，实现在 `infrastructure/operations/edit_content.py`：

| 动作 | 关键实现 | 为什么这样定 |
|---|---|---|
| `update_text` / `delete_text` | 逐页定位 → 取命中 span 的 `size`/`color`/`origin` → `add_redact_annot` → 回写 | 长文本按 `fit` 处理：`shrink` 用 `pymupdf.Font(...).text_length` 等比缩字号（下限 `_MIN_FONT_PT=4`）塞进原框；`keep`/`overflow` 保留原字号。PDF 无回流，不做「重排后文」 |
| `replace_image` | `rect` 内 `apply_redactions(images=PDF_REDACT_IMAGE_REMOVE)` 后 `insert_image` | 图片对象级替换，周边文字与线稿不动 |
| `insert_image` | `rect`，或 `x`/`y`/`width` × 真实宽高比按 `anchor` 计算；越界报错 | 不静默出界；不按默认比例拉伸变形 |
| `annotate` | `rect` 或按 `text` 定位；高亮/下划线/删除线/便签/文本框五种原生注释 | 产物可被 Acrobat/WPS 继续编辑，不是画上去的图形 |

两处精度护栏（都是真样本暴露的）：

- **擦除保留矢量线稿**：统一走 `_apply_redactions(page, images=...)`，显式传 `graphics=PDF_REDACT_LINE_ART_NONE`。默认值 `REMOVE_IF_TOUCHED` 会把与目标框相交的表格框线、底纹一起删掉——改一个单元格就打穿表框。真样本（1 页表格）改字前后 `get_drawings()` 均 22 条，整页变化像素 0.0245%。
- **字形级定位退路**：`_find_rects()` 先 `search_for`，失配再用 `rawdict` 的字形序列去空白后匹配，命中取字形联合外框。Office/OCR 导出的中文常是「张 三」这种带定位空格的碎片，`search_for("张三")` 直接返空。跨行命中不处理（回写会错行），未命中时报错点名具体文字与检索页数。

注册为 `OperationType.PDF_EDIT_CONTENT`，归入「内容编辑」分类，路由 `Form` 字段与 `web/operation-fields.js` 同步（`tests/test_operation_fields_shared.py` 断言两侧一致），门禁 `tests/test_edit_content.py` 13 条。

### 文字兜底 pass（`text_rescue`，保真链第 12 个 pass）

`pdf2docx` 会把图注、图内标签、跨界段落判成「图形的一部分」而只留一张图——英文 arXiv 论文
实测字符召回 0.903，中文报告 0.99+，差的就是这一类**整段丢失**。丢字却无人报错，是保真工具
最不可接受的失败方式，所以在保真链末尾补一遍兜底（`fidelity/text_rescue.py`）：

| 环节 | 规则 |
|---|---|
| 判定 | 源页每行取实义字符，按 12-gram 在产物里算命中率；**≥0.7 判已有、≤0.3 判缺失**，中间区间（改写/符号折损）一律跳过 |
| 合并 | 连续缺失行合成一段；段内实义字符 <40 不补（页码、零碎图注符号） |
| 落位 | 用上下文锚定：前一行所在段落之后，否则后一行所在段落之前；找不到锚点就放弃，不追加到文末 |
| 样式 | 复制锚点段落的 `pPr` 与首个 run 的 `rPr`；**不复制**分页符、书签（避免复制出额外分页） |
| 引擎 | 只在 pdf2docx 正文引擎跑；固定版式/表单引擎是文本框绝对定位，补段落会破坏坐标 |
| 索引范围 | 产物侧索引必须覆盖**表格单元格段落**（`document.paragraphs` 不含表格）；否则表格里的摘要、抬头会被误判为缺失并重复补到别处 |

保守口径的理由：**多补一段比少补更伤用户信任**（重复段落会让用户怀疑整份文档）。代价是
有一小部分「改写过的行」不会被补，这是刻意接受的漏，而不是 bug。效果与代价的数字见
`docs/baselines/README.md` §19（英文论文 0.9032 → 0.9959，100 页耗时 +2.8 s）。

**第二相：补齐重复句（`_restore_copies`）**。命中率判定有个盲点——只要别处有一份同样的
文字，12-gram 命中率就是 1.0，于是「同一句话源里出现两次、产物只剩一次」永远发现不了
（题库题干＋选项块各抄一遍、两段流程各写一遍「禁止迟到考生入场」）。所以同一次 pass 末尾
再加一相：源页 16–60 字符的整行按**子串**统计源侧次数与产物侧次数，少几份补几份，插入位置
取该行最后一次出现的上下文，同句最多补 3 份。页眉页脚键由下一个 pass 负责，不参与。
**注意**：重复计数必须和正文一样把表格内段落算进去，否则「表格一份 + 正文一份」会被当成少一份而多补一段。

### 页眉页脚 pass（`page_header`，保真链第 13 个 pass）

PDF 的页眉页脚是**每页各画一遍**的正文文本，pdf2docx 要么每页留一份（正文里堆一长串
「本资料仅供内部交流使用」），要么去重成一份（这句话只在文档中间突兀出现一次）。业界做法
（WPS / Acrobat）是识别重复带 → 写成真正的 `w:hdr` / `w:ftr`。规则：

| 环节 | 规则 |
|---|---|
| 候选 | 每页的**首行与末行**（不按「顶部 15% 带区」切——正文首行常在距页顶 70–100 pt，按比例切会把正文第一行当页眉搬走） |
| 阈值 | 同一文本（数字归一成 `#`）出现在 ≥60% 页面的首行/末行，且 ≥3 页 |
| 排除 | 纯页码不搬（Word 页码该用域，照文本搬过去重排后会印死一页页码） |
| 护栏 | 正文里同文段落数必须 2 ≤ n ≤ 页数+1，否则视为「正文本来就有这句」，跳过 |
| 落位 | 写进 `w:hdr` / `w:ftr` 第一段，字号沿用正文那份；只处理单分节文档 |

顺序上必须排在 `text_rescue` 之后：兜底靠正文里的副本判断「此行已在产物中」，先搬走会让
兜底把页眉又补回正文。效果见 `docs/baselines/README.md` §20。

### 竖排中文 pass（`vertical_text`，保真链第 14 个 pass）

表格里竖着排的表头（「组织考生入场」「检查条形码粘贴情况」）在 PDF 文本层里是**逐字成行**的，
每行一个汉字、方向 `dir=(0,1)`；pdf2docx 只处理横排行，这类文字整块不进产物。四/六级监考
规程两份样本的召回卡在 0.985，缺的 20 来个字全是这种竖排表头。

| 环节 | 规则 |
|---|---|
| 归组 | 同一条竖列（x 相差 <4 pt）上相邻的单字按纵坐标拼成一个词，字间空隙 >4 pt 断开 |
| 过滤 | 只处理 **4–30 字、纯中文**的竖排块；英文论文里 `dir` 非水平的行是公式字形，按竖排补进去只会制造错位噪声 |
| 判定 | 整块文本若已出现在产物正文里（含被并进别的句子）就不补 |
| 落位 | 锚点取该页竖排块上方最近的一行，在这行所在段落之后插一个 1×1 表格 |
| 呈现 | 单元格设 `w:textDirection=tbRlV`，Word 里渲染成**竖排条**，观感接近原件而不是横塞一行 |
| 护栏 | 产物没有正文段落（固定版式，文字都在文本框/图形里）直接跳过；每份最多补 60 块 |

效果：四/六级监考规程 0.9852 / 0.9859 → **0.9979 / 0.9986**。

### P4 优化与安全评测（`tools/eval_p4.py`）

`py -3.12 -m tools.eval_p4` 对优化与安全做 100% 精确断言，9 个场景必须全过：

| 场景 | 断言 |
|---|---|
| 加密不可读 | `is_encrypted`=True、`needs_pass`=1、错误密码读不到正文 |
| 加密可读 | 正确密码认证后正文完整 |
| 解密往返 | `needs_pass`=0 且文本与原文一致 |
| 基础压缩 | 体积不增且正文不丢 |
| 强力压缩 | 图片 PDF 体积下降且页数不变 |
| 去水印 | 指定水印消失、正文保留 |
| 自动脱敏 | 手机号/邮箱消失、正文保留 |
| 扫描增强 | 输出页数一致 |
| PDF/A 依赖边界 | 缺 Ghostscript 时明确报错而非静默失败 |

`tests/test_eval_p4.py` 是门禁。**已知边界**：`enhance_scan` 把页面渲染为图片后输出，对文本型 PDF 会丢失文本层——它定位为「扫描件」增强，不应用于需要保持可搜索的文本 PDF。

### P5 智能处理审计

审计 P5 六类能力（摘要 / 翻译 / 问答 / 对比 / 大纲 / 脱敏）的现状：

| 能力 | 状态 | 说明 |
|---|---|---|
| 文档对比 | ✅ 已有 | `pdf_compare`：逐页文本 diff + 质量评分 |
| 敏感信息脱敏 | ✅ 已有 | `smart_redact`：身份证/手机/银行卡/邮箱，带校验位防误报 |
| 自动目录/大纲 | ✅ 已有 | `pdf_outline`：逐页按字号提取标题层级，输出 Markdown 大纲 |
| AI 摘要 | ❌ 需外部模型 | 无内置摘要模型 |
| 内容问答 | ❌ 需外部模型 | 无内置 LLM |
| 翻译 | ❌ 不实施 | 语义精度无法保证（见 L4） |

**代码中没有内置 LLM**（无 openai/ollama 等依赖）；AI 摘要、问答、翻译需接外部模型，不纳入本地默认链路。

**审计发现的真实缺陷（已修复）**：页眉页脚检测原先纯按位置（页顶 8%），把**页顶大字号文档标题也判为页眉并丢弃**，导致版面分析丢标题、自动大纲缺根。修复 `analysis/pdf_analysis.py`：页眉带内若文本字号 ≥ 正文中位字号 × 1.2，判为标题（TEXT）而非页眉；取不到字号信息时回退原位置判定。补两条测试：大字号标题不再丢弃、小字号页眉仍正确识别。

**结论**：自动目录/大纲已由 `pdf_outline` 实现；AI 摘要、问答、翻译必须接外部模型，不纳入本地默认链路。

**已实施 `pdf_outline`**：`generate_outline` 逐页取 `get_text("dict")` 的行文本与字号，以全文中位字号为正文基准；候选标题 = 字号 ≥ 正文 × 1.05、长度 ≤ 80、不以句末标点结尾，并排除页眉页脚带内的小字号行。层级按字号降序映射（越大级别越高，最多三级），输出 Markdown `# 标题（第 N 页）`。无文本层或无标题差异时明确报错。

**评测**：`tools/eval_outline.py` 4 场景按 100% 标准精确比对——结构化文档的（层级, 标题, 页码）三元组全等、页眉不误判、无标题报错、无文本层报错。`tests/test_eval_outline.py` 为门禁，`tests/test_outline.py` 覆盖层级与边界。

### P6 专业格式（`tools/eval_p6_formats.py`）

按新目标做**零依赖**的三类专业格式（旧「不做」基于旧定位，已重新评估）：

| 格式 | 能力 | 实现 |
|---|---|---|
| **EML** 邮件 | → 文本 / Markdown / HTML | 标准库 `email`：主题、收发件、日期、正文（含 HTML 正文提取）、附件名清单 |
| **EPUB** 电子书（无 DRM） | → 文本 / Markdown / HTML | `zipfile` + `ElementTree`：container.xml → OPF manifest/spine → 按序读 XHTML；DRM 拒绝 |
| **CBZ** 漫画 | → PDF | `zipfile` 按文件名顺序取图 → 复用 `embed_images_to_pdf` |

`py -3.12 -m tools.eval_p6_formats` 10 场景 100% 门禁：EML 三种输出含主题与正文、HTML 正文可提取、EPUB 三章顺序正确、DRM 拒绝、CBZ 页数正确、空包拒绝。`tests/test_eval_p6_formats.py` 为门禁，`tests/test_p6_formats.py` 覆盖转换与边界。

**明确不做**（仍保留）：DWG/CAD（需私有引擎）、音视频（需 ffmpeg）、PST（Outlook 私有复合格式）、MOBI/AZW3（Kindle 私有 + DRM）、CAJ/XMind（私有）、LaTeX→PDF（需完整 TeX 发行版）、带 DRM 电子书（法律风险）。这些做「业界第一」也不现实，引入重依赖会拖累维护。

### PDF → Word 产物形态上报与任务展示（P1-01）

- **口径**：产物形态分四种：`reflow`（可编辑，正文无文本框）、`mixed`（部分定位）、`fixed`（保留原版式：正文段为 0，或文本框段落占全部文字段落 ≥95%；旧口径只要存在 1 个正文段就误报 `mixed`）、`raster`（整页图片）。同时记录 `textbox_ratio`（文本框内有文字段落 ÷ 全部有文字段落，无文字段落时为 `None`）、`table_count`、`page_count_match`、`source_pages`、`output_pages`。
- **统计实现**：`infrastructure/converters/docx_structure.py` 流式解析 `word/document.xml`，`tools/eval_docx_structure.py` 直接复用同一 `inspect_docx`，生产口径与基线口径不会分叉。
- **上报链路**：`PdfToDocxConverter.convert` 在 `_run_plan` / `_finish` 全部结束、产物定稿后统计一次，通过 `ConversionContext.report_artifact` → `LocalConversionRunner.run(..., on_artifact=...)` 回调上报；`ExecuteConversionUseCase` 在 `task.complete(..., artifact=info)` 时随结果一次性写入任务记录（CAS 提交，不产生额外版本竞争）。转换器不存任务级成员状态，并发任务互不污染。
- **页数核验成本**：`output_pages` 优先复用页数守护 / 页数计数器已经测出的页数（守护测到回退稿页数时通过 `on_rendered` 回调同步更新最终值），**绝不**为上报字段额外调用 `docx_page_counter` 或启动 Office。显式 `layout=flow` 不触发页数守护，`output_pages` / `page_count_match` 为 `None`（前端显示「页数未核验」）。非 PDF→Word 任务字段为 `None`。
- **接口与前端**：`GET /api/tasks` 的 `TaskSnapshot` 新增 `artifact_kind`、`textbox_ratio`、`table_count`、`page_count_match`、`source_pages`、`output_pages`、`layout`；未新增路由。`core.js` 纯函数 `artifactView` 计算标签、摘要与回退提示，`app-tasks.js` 在「备注」列渲染徽标、摘要与提示。`layout !== 'fixed'` 而产物为 `fixed` / `raster` 时给出提示（覆盖自动模式页数回退和单页高密度多栏保护落版）。

### 统一字符单元 CharBox（P1-03，供 P1-04 使用）

- **定义**：`CharBox`（`document_ir/model.py`）包含文字 `text`、外框 `box`、基线起点 `origin`、来源 `source`、字体 `font`、字号 `size`、颜色 `color`、置信度 `confidence` 与 `size_is_estimated` 标志。坐标统一为 PDF 点（左上角原点）。
- **文本层入口**：`document_ir/chars.py` 的 `chars_from_rawdict` 直接读取 PyMuPDF `rawdict` 的逐字 `bbox` / `origin` 与 span 的字体、字号、颜色；`SourceTextCache.page_chars(index)` 提供缓存友好的逐页访问（保留空格字符，基线精确，`size_is_estimated=False`，`confidence=1.0`）。
- **OCR 入口**：`chars_from_ocr_line` / `chars_from_ocr_lines` / `chars_from_ocr_page` 与 `ocr/engines.py` 的 `recognize_chars(engine, document, on_page=None)` 返回逐页 `CharBox` 元组。现有 OCR 引擎产出的是**行级** `OcrLine`（行框 + 置信度），没有逐字框、字体、字号：实现按字宽权重（全角 1.0、半角 0.55、空格 0.35、表意空格 1.0）在行框内横向切分字符框；坐标先经 `OcrGeometry.to_pdf_point` 归一；基线取行框下沿近似（`origin.y = box.y1`），字号取字符框（行框）在 PDF 点下的高度估算并标 `size_is_estimated=True`，`font` / `color` 置 `None`，置信度沿用行置信度。
- **边界与诚实标注**：OCR 引擎可能省略或合并空格、个别字可能识别错（例如中英混排窄字距样本曾出现漏空格），转换器如实保留 `OcrLine.text`，不回填原文伪造识别结果；因此「同源 PDF 与其 200 dpi 扫描件一致」验收使用无内部空格的干净中文/数字行做精确文本与坐标比对，空格保留行为由独立单元测试覆盖。需要阅读顺序时由调用方（P1-04）传入排序后的行序列，P1-03 不重复实现阅读顺序排序。
- **隔离性**：不改动 `scanned_pdf.py`、OCR 路由与任何现有转换流程；新接口仅新增方法与模块导出，打包由 `convert_tool` 静态导入自动收集，无新增依赖。
- **实测**：`tests/test_document_ir.py::test_text_layer_and_200dpi_scan_produce_consistent_characters` 用本机 RapidOCR 对原 PDF 与 200 dpi 纯图像扫描版实测：4/4 行文字 100% 匹配，字符左边界最大偏差 **1.12 pt**（阈值 ≤4.0 pt）、基线近似最大偏差 **2.99 pt**（阈值 ≤5.0 pt）、估算字号最大偏差 **1.28 pt**（阈值 ≤3.5 pt）。

### 几何版面区域与多栏阅读顺序（P1-04）

- **入口**：`document_ir/regions.py` 的 `segment_page`（纯数据，不依赖 PyMuPDF 对象）、`extract_page_layout`（单页 PyMuPDF `Page`，支持文本层与传入 OCR 行）、`build_document_layout`（整份 PDF → `DocumentModel`）；`model.py` 的 `Region` 新增 `reasons: tuple[str, ...]` 与 `lines: tuple[Line, ...]`，`Page` 新增 `columns: int = 1`。
- **区域类型与规则**：覆盖 `title / body / table / figure / caption / header / footer / formula / list / seal / handwriting / undetermined` 12 类（源数据模型共 12 种 `RegionType`）。依据矢量框线表格（PyMuPDF `find_tables`，结合单元格行占比过滤稀疏排版假表）、图像块与矢量图形聚类、印章光栅/矢量证据、字号/字体/粗体/居中几何关系、跨页重复页眉页脚带与正则特征分类；每个区域通过 `reasons` 写明具体判定依据。几何信息不足的窄竖条、孤立小碎片等按约定标 `undetermined`，不强猜语义，留给后续 P3-01 版面模型处理。
- **阅读顺序**：`document_ir/reading_order.py` 的 `order_boxes` 采用递归 XY-cut：先按显著水平空白带与通栏跨栏元素切分横带，再在横带内按垂直空白列递归切分为任意栏数（支持 2/3/4/5 栏及非对称栏宽），栏内用 `visual_line_groups` 归并同一视觉行（容忍行内短分式/基线微差）后从左到右、从上到下输出 `indices`；`kendall_tau` 计算无并列名次序列的 Kendall τ。
- **隔离性与依赖**：纯内部 `document_ir` 库能力，供后续 P1-05+ 调用，**未接入现有转换路由，未改变现有转换输出**；能力计数（202 = 177+24+1）与前端 `?v=` 不变。印章光栅/图像聚类辅助使用的 `cv2`、`numpy` 均在函数内延迟导入，缺失时自动降级跳过；循环依赖模块（`source_cache`、`profiler` 等）亦延迟导入。无新增安装依赖、打包范围或前端入口变更。
- **评测基线与诚实状态**（详见 `docs/baselines/20261229_p104_region_layout.md` 及随附 JSON）：
  - 阅读顺序 Kendall τ 11 个用例均值 **0.9989**、最低 **0.9875**（≥0.985 达标；旧 `order_blocks` 对照均值 0.7806、最低 0.4420）。真实用例参考序基于人工核对设定的栏带与剔除框构造，非完全独立逐行人工序列，口径边界已在基线报告中写明。
  - 14 份切片 + 审计样本共 68 页（文本层 52 / OCR 16）抽样 300 个区域，经两轮通用根因修复后由 **AI 逐张看图核对（非用户亲核）**：第 1 轮类型/位置/双达标为 0.75/0.7233/0.6367，第 2 轮为 **0.8567/0.8533/0.79（未达 90%）**。遵循「不反复微调主链路」原则冻结启发式，63 条未达标项已按真实产品缺陷（51）、UND 兜底口径边界（10）、源 PDF 隐藏文字层异常（2）归档入 `20261229_p104_failure_ledger.json`。
- **评测工具与测试**：`py -3.12 -m tools.eval_regions`（`--summary` / `--sample-in` / `--score` / `--render-dir` / `--tau-out` / `--ocr-cache`）支持抽样、叠加图渲染、核对计分与 Kendall τ 评测；`tests/test_regions_layout.py` 覆盖纯几何区域规则、阅读顺序、序列化往返与 OCR 行抽取链路。
- **图簇合并缺陷修复（P1-05 期间发现并单独提交）**：`_consolidate_figures_by_caption` 原先跨多个 caption 组按初始下标反复 `result.pop(i)`，导致下标漂移（`IndexError` 或误删不相干图框）；已改为固定快照计算分组、`removed_ids`（对象 `id`）一次性重建列表，回归测试 `test_consolidate_figures_by_caption_multi_group_index_shift`。

### 段落合并与伪真值验收（P1-05）

- **入口与模型映射**：`document_ir/paragraphs.py` 提供 5 个公共接口（`group_line_indices` / `group_lines_into_paragraphs` / `lines_to_paragraph` / `merge_page_paragraphs` / `merge_document_paragraphs`），均从 `document_ir/__init__.py` 导出。由于 `Region` 只有一个 `block` 字段，多段正文拆为多个 `Region(type=原类型, block=Paragraph, lines=本段行)`；`Paragraph` 含 `runs` 与 `provenance`，非标题 `level=0`，`HEADING` 在 `paragraphs.py` 内暂置 `level=1`（P1-06 已提供独立标题层级细化接口，但 `paragraphs.py` 不自动调用它，两者为独立纯库函数）；`FORMULA` 区域用 `Formula(..., display=True)` 保留原行，非文字区域原样保留。段落正文不输出 `\n`/`\r`，合并时处理英文行尾断词连字符与中西文空格，跳过空白行。主规则看字号（含 OCR `size_is_estimated` 容差）/行距基线/左边缘与首行缩进/上行满宽与短行收尾/悬挂列表回左/项目符号与节标题起点（节号后须跟空白，防 `25.0%` 误切），并含保守跨正文区域续接。
- **隔离性与依赖**：与 P1-03/P1-04 同为纯内部 `document_ir` 库能力，**未接入现有转换路由、未改变现有转换输出**；能力计数（202）与前端 `?v=` 不变；无新增第三方依赖，不涉及打包或安装说明变化。`paragraph_f1(pred_breaks, gt_breaks, valid=None)` 是通用边界 F1 函数，供 P1-07 `eval_structure.py` 复用。
- **伪真值方案（用户确认替代完整 P1-07）**：未安装 Docling/MinerU，改用本机 Acrobat 导出 Word（69 份）交叉筛选 + AI 看图抽检子集。输入为 P1-04 `Region.lines`（`BODY`/`LIST`）而非 rawdict `raw_line`（raw_line 是字体碎片，试算 F1 仅 0.588）或纯文本流（Acrobat 导出 2698 个 `<w:br>` 全是 `column` 分栏符、无 `page` 换行，双栏纯文本对齐率 0.1–0.2）。全局单调游标对齐后：表格内或内部含 `column` 分栏符的 `<w:p>` 标 `excluded` 只推进游标不投票；C1 合并非句末标点结尾且版式紧邻连续的句中劈段碎片（`tight_cont` / `wide_cont`）；C2 对句末后接 `[n]` 的编号冲突与纯数字刻度标签边界**不评分**；内部边界要求连续字符级覆盖且**必须属于 `gt_breaks` 或 `non_breaks` 明确投票之一**才进 `valid`。最终 103 页 / 30 份文件（切片 7 页 / 5 份），按文件名 md5 `%3==0` 做文件级 dev/heldout 隔离（dev 69 / heldout 34）。
- **评测结果与诚实边界**（详见 `docs/baselines/20261229_p105_paragraph_merge.md` 及同目录 `20261229_p105_*` JSON）：
  - `ours_region` 全池 F1 **0.9217**（P 0.9224 / R 0.9210）、heldout **0.9494**、dev **0.9117**、slice **0.9268**（均 ≥0.90 达标）；对照生产 `flow_match._group_lines`（`legacy_region`）全池 F1 仅 0.3747、`line_per_para` 0.2652。写出真实 `.docx` 共 2140 个正文段落，强制换行 `<w:br>` 占比 **0.0%**（<10% 达标），段内换行符 0 个。
  - **24 页 AI 看图抽检（非用户亲核，占 GT 23.3%）**：评分边界标签准确率 **98.84%**（1024/1036）、评分切点 B 精确率 **94.87%**（148/156），按统一判据（边界准确率 ≥90% 且 B 精确率 ≥80%）`page_ok` **21/24（87.5%）**；3 个未达标页均为参考文献作者/期刊卷期内部假切或正文首行孤立假切。但彩色 `<w:p>` 匹配跨度外框与完整视觉段落严格一致 `full_span_clean` 仅 **2/24（8.33%）**——大量标题、条目、跨表/图注边界因交叉筛选要求双方一致才投票而未进 `valid`，不计入 F1 分母。加上 103 页本身是高一致筛选子集（存在选择偏差），**0.9217 只代表子集内区域相邻边界的切分质量，不能外推为标题切分、图表剔除或全部 PDF 无条件段落精度**。
  - **评测口径修正与长尾冻结**：v6 同 GT/同预测仅剔除 89 个无投票边界当负样本的错误算法，F1 即由 0.8301 变为 0.8842，证明早期低分主要是口径误差而非模型问题；其余 GT 版本演进（0.757→0.7849→0.8218→0.8301→0.9217）因 GT 与模型同变不做单变量消融归因。v7 达标后冻结主链路，52 FP/53 FN 与 GT 残余噪声（11 条）已按真实产品缺陷/评测口径误差/关闭保留项三分类记入 `20261229_p105_failure_ledger.json`。
- **评测工具与测试**：`py -3.12 -m tools.eval_paragraphs`（`--build-gt` / `--gt-in` / `--eval` / `--audit-labels` / `--render-dir` / `--docx-out`）构建伪真值、重算指标、渲染叠加图与验收 docx；`tests/test_paragraphs.py` 16 项覆盖段落合并、跨区续接、run 样式合并、docx 强换行验收与伪真值交叉筛选规则。

### 标题层级与列表识别（P1-06）

- **入口与模型映射**：`document_ir/headings_lists.py` 提供 `build_structure_context` / `classify_page_headings_lists` / `classify_document_headings_lists` / `list_blocks_on_page` / `is_toc_page` / `extract_toc_entries` / `outline_items_from_toc` 接口及 `OutlineItem`/`StructureContext`/`TocEntry` 数据类型，均从 `document_ir/__init__.py` 导出。标题写入 `Region.block = Paragraph(role=HEADING, level=k)`（1 起），列表项写入 `Paragraph(role=LIST_ITEM, list_level=k)`（0 起），`Region.type` 对应改为 `TITLE`/`LIST`/`BODY` 并在 `reasons` 记录 `p106_heading`/`p106_list_item`/`p106_body`；非 `_TEXT_REGION_TYPES`（如 `TABLE`/`FIGURE`）的原区域原样保留不改写。因 `Region` 只有一个 `block` 字段，`list_blocks_on_page` 提供不修改原模型的只读相邻列表聚合视图（同有序/无序连续段聚成一个 `ListBlock`，嵌套层级读各 `Paragraph.list_level`）。
- **判定机制**：基于文档级 `StructureContext`（正文中位字号、字号阶梯、跨页重复页眉页脚文本、PDF 书签大纲匹配、页眉页脚带位置）与行级编号形态（中文 `一、`/`（一）`、数字多级 `1.1.1`、裸数字空格/NBSP、项目符号等）与几何/字体特征（粗体比例、相对字号差、上下留白、行宽与折行跨度）打分。文本链（`_build_text_chains`）把相邻同构行组合成块后统一判定；列表续行吸收支持同左边界、悬挂缩进与冒号收尾续行。负向守卫防止多栏水平行（`multi_cell_table_row`，但豁免 `cn_dunhao`）、破折号无句末副标题、记者署名、刊头刊尾连续出版物号与邮发代号、物理单位 `mm/cm` 数值行、日期起始 `11 月` 行、`0.` 句子与 `Core contributors11` 脚注标签、全大写英文报头、数值/日期贴片以及独立 `Appendix` 标签误判；`title_dense_figure_page` 守卫拦截无大纲且 `TITLE` 区域 ≥30 个的纯图表页密集标签；跨 Region/chain 几何折行尾降级避免把紧贴上方的折行尾巴当独立标题。目录页（`is_toc_page`）整页抑制标题/列表输出，保护目录条目精度。
- **隔离性与依赖**：纯内部 `document_ir` 库能力，**未接入现有转换路由、未改变现有转换输出**；`paragraphs.py` 不自动调用本模块。能力计数（202 = 177+24+1）与前端 `?v=` 不变，无新增第三方依赖，不涉及打包或安装说明变更。
- **验收基线与诚实边界**（详见 `docs/baselines/20261230_p106_heading_list_recognition.md` 及同目录 `20261230_p106_*` JSON）：
  - 主口径 `combined_text`（130 页文本域，GT 标题 242 ≥200、GT 列表 219 ≥200）：标题严格 P=**0.9109**（TP=225/FP=22，严格 R=0.9298、F1=0.9202）、层级准确率 `lvl(all GT)`=**0.9050**（`lvl(TP)`=0.9733）；列表严格 F1=**0.9116**（P=0.9054/R=0.9178），均达 90%/0.90 门槛。角色对照口径：标题 P=0.9150，列表 F1=0.9478。主 90 页冻结 GT 单独比率也全部达标（H P=0.9035、`lvl(all GT)`=0.9434，L F1=0.9143），但其 H 只有 106 个不满足样本数要求。
  - 含 `TABLE` 域 GT 项的 `combined_all` 列表严格 F1=0.8933（未达 0.90），因多出的 9 个漏召全部来自 `pos 38` 被 P1-04 划入 `TABLE` 区域的编号规则条文（`gt_items_table_scope`），按隔离约定不修改表域 `Region.block`。
  - 同一份冻结 GT（H=242/L=219）与同一评分脚本下，初版代码公平基线为 H 严格 P=0.7298、`lvl(all GT)`=0.8430、L 严格 F1=0.8761；收敛提升来自通用规则迭代，且批次 1 后 GT 完全冻结。
  - **AI 看图核对（非用户亲核）**、**分层抽样 + 40 页书签/粗体特征富集的非无偏样本**（含报纸与纯图表页，`pos 1035/1036` 内容重复）不可外推为全语料无偏指标；补充 40 页在批次 1 做过一次报刊页层级自洽修订（纳入文章主标题与卡片标题，v1 备份保留在本地），此后 GT 零改动。三项口径已尝试交互确认超时后按默认推进并在报告显著披露。
  - 主口径全部残余（22 H FP、17 H FN、6 层级错、21 L 严格 FP、18 L 严格 FN）已 100% 覆盖归档进 `20261230_p106_failure_ledger.json`（`product_defect` 38 / `eval_calibration` 19 / `residual_closed` 27 个误差引用），达标后冻结模型主链路。
- **评测工具与测试**：`py -3.12 -m tools.eval_headings_lists --line-set-gt docs/baselines/20261230_p106_combined_gt.json --out <out.json>` 在脱敏入库 GT 上实时重算预测并输出严格/角色双口径指标；原 `--select-audit` / `--render-dir` / `--score` 保留用于重新抽样人工核对。`tests/test_headings_lists.py` 与 `tests/test_eval_headings_lists.py` 共 26 项测试覆盖规则守卫、跨区折行尾降级、图形页守卫、只读 `list_blocks`、序列化与行集评分/台账完整性。

### 结构评测与伪真值（P1-07）

- **入口**：`tools/eval_structure.py`（切片 `clips` → 三方采集 `--collect --stage acrobat|docling|mineru|status` → `--build-gt` → `--eval` → `--write-baseline` → `--check` 门禁 → `--render-audit` 抽检渲染）与 `tools/structure_sources.py`（三方适配器 `parse_acrobat_docx` / `_docling_convert`+`docling_source_payload` / `_mineru_convert`+`parse_mineru_markdown`、行池 `pool_from_pages`、本工程预测 `predict_clip`、分片采集 worker CLI）。预测侧只用仓库代码 + PyMuPDF：`_open_layout`（`extract_page_layout` + `_repeated_band_map`/`PageKind`/`_extract_lines`）→ `build_structure_context(pages, outline=切片内大纲)` → `classify_page_headings_lists` 按 `id(line)` 映射回行池（分类后区域数与原页不同，不能用区域下标）→ `group_line_indices` 给断段 → `page.find_tables()` 线框单元格。
- **伪真值投票口径**：每份 PDF 均匀抽至多 8 页（含首末页）拼切片；行池 = P1-04 `BODY/LIST/TITLE` 区域源行（紧凑文本）；三方条目按文本单调匹配到行池（`match_source_lines`，复用 `tools.eval_paragraphs._match_paragraph`，窗口 12000，行覆盖 ≥50% 才归属）；角色/标题层级/段落 break-nobreak/跨区域行对先后/表格单元格多重集都需**至少两方一致**才入 GT；GT 写入前把 ≥15 位连续数字替换为 `<REDACTED_NUM>`（23 行 + 2 格），评测对齐与单元格匹配两侧**对称**脱敏，指标不变。
- **六项指标**：标题 P/R/F1 + `level_acc`/`level_acc_on_hit`；列表 P/R/F1；段落切分边界 F1（仅 GT `valid` 边界，复用 `paragraph_f1`）；阅读顺序 Kendall τ（GT `order_valid` 对方向；与行池反向记 `discordant`）；表格单元格 F1/CER（`cell_cer` 一对一贪心）；可编辑块占比（沿用 `docs/baselines/docx_structure.json`，不现场重跑 Word）。
- **验收基线与诚实边界**（详见 `docs/baselines/20261230_p107_structure_eval.md` 及同目录 `20261230_p107_*` JSON）：三方 179/179 采集成功；GT 覆盖 168 份 / 1107 页 / 54,705 行（标题 1372 / 列表 3190 / 正文 24806 / none 25337）、段落 valid 22485 / break 3122、顺序对 560395（discordant 0）、表格单元格 11062；12 份无 GT 页（1 加密封 + 11 扫描/图片件无行池）。总体：标题 P/R/F1 **0.8793/0.6370/0.7388**（层级分母仅 565 行，`level_acc` 0.3982 / on_hit 0.5844）、列表 F1 **0.3453**、正文 F1 0.9329、段落 F1 **0.9198**、阅读顺序 τ **1.0**（`discordant=0` ⇒ 近乎恒等，只能说明「无两源一致反对 P1-04 顺序」，不是独立精度）、表格单元格 F1 **0.2904** / CER 0.8747、可编辑块占比 0.0742/0.0727；行对齐率 1.0。**这是防回退基线，不是达标声明**；低分（标题召回/列表/表格）与口径边界（τ 恒等、层级分母、扫描件无 GT、valid=0 页）全部登记 `20261230_p107_failure_ledger.json`（真实产品缺口开放冻结、口径项披露、脱敏/共识项关闭）。
- **10% 抽检**：`--render-audit --seed 20261230 --fraction 0.1` 从 1013 个候选页抽 101 页渲染叠加图（红框 H 层级 / 蓝框 L / 红刻 break / 灰刻 valid nobreak），**AI 看图核对 8 页（非用户亲核）**，未见与视觉明显矛盾的标签，问题集中在口径/覆盖；详见 `20261230_p107_gt_audit_labels.json`（PNG 留在本机不入库）。
- **门禁与耗时**：`docs/baselines/structure_baseline.json`（schema `structure_baseline/v1`）记录 11 项阈值 = max(0, 当前值 − 0.002) 与 `min_gt_files=168`/`min_gt_pages=1107`、GT SHA-256；`tools/dev.py::_static_steps` 新增 `Step("structure gate", [python, "-m", "tools.eval_structure", "--check"])`（实时重算 6 workers 实测 190.7s；阈值回退、GT 变化未更新基线、评测 errors 均 exit 1）。`tests/test_eval_structure.py` 11 项覆盖适配器解析、条目匹配、`score_clip`、聚合/阈值/门禁与脱敏对称性。
- **依赖与隔离**：Docling 2.159.2（`do_ocr=False, do_table_structure=True`）、MinerU 4.5.7（`--tier flash`，需 `mineru server start`）与 Acrobat 桌面版 COM 只为开发机采集用，不入 `convert_tool` 依赖/发行包/能力计数（202）/前端 `?v=`；采集不可用时只影响重建 GT，`--check` 只需仓库代码 + PyMuPDF + 入库 GT。

### 语义文档模型渲染 Markdown / HTML（P1-08）

- **入口与装配**：`document_ir/assemble.py::assemble_document_model(pdf_path, *, ocr_pages=None, raw_toc=None, include_images=True)` 在 P1-04 版面 + P1-06 标题/列表之上补齐 `Table` / `Figure` / `Formula` 块，并把 `CAPTION` 区域就近挂成图表题注（挂不上的保留 `Paragraph(role=CAPTION)`）：表格先与 `page.find_tables()` 结果按 IoU ≥ 0.5 一一配对（`_table_from_raw` 还原 `row_span/col_span` 合并跨度与表头行数），漏检的无框线表格（三线表）用 `table_from_region_lines` 按区域内源行几何重建网格（纵向重叠聚行、逐行在线匹配列、超半宽整行按跨列单元格；≥2 行且 ≥2 列才有效）；图片取 `page_image_elements` 的 data URI（落在图区域内的位图各成一块）。`document_ir/render/_items.py` 把每页区域转成渲染项（跳过 HEADER/FOOTER/SEAL；列表项按有序/无序连续分组并去掉行首标记；`table_grid` 统一规整网格：忽略落在别的单元格跨度里的重复碎片、裁掉全空列）。`render/markdown.py::render_markdown` 输出 GFM（`#` 1–6 级标题、嵌套缩进列表、管道表格、`![图注](data:...)`、空页保留 `---` 占位），`render/html.py::render_html` 输出 `<section class="page" data-page="N">` + `h1–h6` / 嵌套 `ul/ol` / `<table>`（`thead/th/rowspan/colspan/caption`）/ `<figure>/<figcaption>`。
- **转换器接入与开关**：`PdfToMarkdownConverter(scanned_fallback, engine="model|classic")` 与 `PdfToHtmlConverter(mode="semantic|fixed", engine="model|classic", scanned_fallback=None)`；`Settings.pdf_markup_engine` / `ConverterOptions.pdf_markup_engine` / 环境变量 `CONVERT_PDF_MARKUP_ENGINE`（**默认 `model`**；设 `classic` 时两条链路同步回退旧实现，fixed 绝对定位模式不受影响）。`assemble_document_model` 对文本行 ≤20 的稀疏短页启用 relaxed 栏沟/跨栏判定（`reading_order.order_boxes(..., relaxed=True)` 经 `regions.segment_page/build_document_layout` 透传：允许宽栏沟、3 行级纵向重叠、居中短标题跨过栏沟中心）与稀疏短页大字号主标题守卫（`classify_document_headings_lists(..., relaxed_sparse_title=True)`：字号 ≥ 正文 1.6 倍的无编号短行含全大写按标题处理）；常规页与 P1-04/P1-06 冻结口径及 `structure gate` 不变。无文本层时 model 路径与 classic 同口径：Markdown 走 OCR `OcrTextFallback(markdown=True)`；语义 HTML 统一先过 `has_usable_text_layer`，不可用（扫描件/稀薄文本层/乱码文本层）时走新增 `OcrHtmlFallback`（`<section class="page"><p>…</p></section>`，与语义 HTML 同骨架/CSS，由 `container.py` 注入 `scanned_html_fallback`），未注入兜底则明确报「没有文本层」——不再像旧语义 HTML 那样对稀薄/乱码文本层静默输出水印字或乱码。
- **111 份公开语料四路对比**（`tools/eval_render.py`：真实写 `.md/.html` 再解析成页单元与表格单元格，GT 行池按 `difflib` 字符对齐 ≥50% 命中的行复用 P1-07 `_finalize` 指标，另加「字符召回 = 命中 GT 字符 / GT 字符」；实测 718.9 s / 6 进程，产物 `docs/baselines/20261231_p108_render_compare.{json,md}`）：

| 链路 | 字符召回 | 标题 F1 | 层级 acc* | 列表 F1 | 段落 F1 | 表格 F1 | 表格 CER | 成功 |
|---|---|---|---|---|---|---|---|---|
| 旧 Markdown（classic_md） | 86.96% | 0.3860 | 0.5305 | 0.1393 | 0.1877 | 0.2139 | 0.9149 | 111/111 |
| 旧 HTML 语义（classic_html） | 86.18% | 0.3567 | 0.5280 | 0.0663 | 0.3476 | 0.0000 | 1.0000 | 111/111 |
| 新 Markdown（model_md） | 99.56% | 0.7921 | 0.6246 | 0.3094 | 0.9096 | 0.5918 | 0.6309 | 111/111 |
| 新 HTML（model_html） | 99.55% | 0.7921 | 0.6246 | 0.3074 | 0.9093 | 0.5918 | 0.6309 | 111/111 |

  `*` 层级准确率 = 命中标题行里层级完全一致的比例；四条链路阅读顺序 τ 均为 1.0000（口径近恒等，见 P1-07 说明）。验收：model_md vs classic_md、model_html vs classic_html 均 **4/4 项达标**（字符召回不低于旧链路，标题/列表/表格 F1 均高于旧链路），四路 0 失败。
- **默认切换结论（已切默认 `model`，2026-12-30）**：新链路指标全面高于旧链路，已设为默认（`Settings`/`ConverterOptions`/两转换器构造器默认 `model`，`CONVERT_PDF_MARKUP_ENGINE=classic` 回退旧实现）。切默认前复现的两类回退已修复且不改 P1-04/P1-06 冻结口径：① 稀疏双栏/宽栏沟页面（如两端对齐短标签双栏），模型路径对文本行 ≤20 的稀疏短页启用 relaxed 栏沟/跨栏判定，`tests/test_reading_order.py::test_pdf_to_markdown_uses_column_order`、`tests/test_pdf_html.py::test_semantic_mode_builds_paragraphs_not_character_soup` 恢复正确分栏与标题层级；② 仅 1 行大字号 + 少量正文行的稀疏短页，模型路径的稀疏短页大字号主标题守卫输出 `<h1>`。代价是单份耗时合计约旧链路 2.7–3.7 倍（6 进程并行），按精度优先接受。
- **隔离性与依赖**：`document_ir/render/` 与 `assemble.py` 只读模型或源 PDF，无新增第三方依赖（复用 PyMuPDF），能力计数（202）与前端 `?v=` 不变；`OcrHtmlFallback` 只挂在既有 PDF → HTML 语义模式的扫描件兜底上，`build_converter_registry` 新增可选参数 `scanned_html_fallback`。测试：`tests/test_p108_render.py` 20 项（渲染结构/转义、md 与 html 解析一致性、`table_grid`、无框表重建、`_table_from_raw` 合并跨度与 PyMuPDF 表头/续格、`_fill_tables` IoU 配对与回退、题注归属、model 引擎端到端、无文本层兜底/报错、`OcrHtmlFallback`、settings 校验与 from_env、工厂装配），`tests/test_settings_validation.py` 增加 `pdf_markup_engine` 非法值拦截。

### 可重排 Word 渲染（P2-01，进行中）

- **模块与入口**：`document_ir/render/docx_reflow.py`（纯库，不解析 PDF、不改产物 XML）：`render_docx(model) -> bytes`、`write_docx(model, path)`。只读 `DocumentModel`，把结构写成 Word 原生对象：
  - 标题：`Paragraph.role=HEADING` / `RegionType.TITLE` → 内置 `Heading 1–3` 样式（`level` 截到 1–3），python-docx 默认模板自带 outlineLvl，导航窗格与自动目录可用；
  - 列表：`LIST_ITEM` / `RegionType.LIST` / `ListBlock` → `w:numbering` 多级编号（6 级），有序/无序各建一个 `abstractNum`（decimal `%1.`/`%1.%2.`…；bullet `•○▪`），每个有序/无序连续组新建 `w:num` 并 `startOverride=1` 重新编号，正文由 `_items.split_list_marker` 去标记；
  - 表格：复用 `_items.table_grid` 规整网格 → `Table Grid` 样式，逐主单元格按跨度 `merge`（`gridSpan`/`vMerge`），`header_rows` 写 `w:tblHeader`，`column_widths` 写 `tblGrid/gridCol` 与单元格宽度（固定布局 `tblLayout=fixed`），`row_heights` 写 `trHeight`（`atLeast`）；模型列宽/行高由 `assemble._table_from_raw`（PyMuPDF 表首行单元格 bbox / 行 bbox）与 `table_from_region_lines`（列区间中点切分 + 行包围盒高度）填充，新增 `Table.column_widths`/`Table.row_heights`（默认空元组，旧 JSON 缺字段可还原）；缺失时渲染器按内容长度/表框宽度估算；表题用 `Caption` 样式放表前；
  - 页眉页脚：渲染前对 `RegionType.HEADER/FOOTER` 做跨页频次复核（≥3 页且 ≥60% 页命中，排除“第1页/S5”等逐页变化数字文本），通过复核的写入 `section.header/footer`，并从正文跳过；首页缺页眉页脚时开启 `titlePg` 写 `first_page_header/footer`；未通过复核的孤立页顶/页底行按普通段落保留，纯页码丢弃。
  - 脚注（P2-04）：`document_ir/footnotes.py` 把页底 `FOOTER` 标记行（`[n]`/`①`/`*`/`†`/Unicode 上标）与同页正文上标 run 匹配，命中后转 `RegionType.FOOTNOTE` 并把 `Footnote` 锚定到正文段落的 `footnotes`（记录 `reference_run`）；渲染器在锚点 run 处写 `w:footnoteReference`，重建 `word/footnotes.xml`（含 separator/continuationSeparator 与 `w:footnoteRef`），删除正文重复脚注文本；未命中正文的页底行保持页脚。全量 168 份切片 9 份 15 条脚注写出。
  - 图表公式：题注配对 `_attach_captions` 按“图/Figure”“表/Table”前缀限定只配 `Figure` 或 `Table`，无对应类型时保持独立题注；`Figure` 支持 data URI 或本地路径图片嵌入（宽度取图框宽并受版心宽约束）、`Caption` 样式图注按 `caption.above` 放上下；`Formula` 有 `latex` 时用 `converters/omml.py::latex_to_omml` 写可编辑 OMML（居中），否则保留原文可编辑文本；
  - 文字与版面：run 字体经 `converters/pdf_font_map.map_font` 映射（同时设 `w:eastAsia`）、字号/粗体/斜体/颜色（0xRRGGBB）、段落对齐/首行缩进/段前距/固定行距（模型 `line_spacing` 为基线间距，写成固定磅值）；页面宽高、页边距按首页尺寸与内容包围盒估算；Normal 样式取首个文字 run 的字体字号。
- 自动兜底与按区域降级（P2-05，已完成）：`page_guard._fallback_fixed` 在自动页数/版面质量兜底时先调用 `_try_mixed_fallback`，用 `assemble_document_model` + `write_docx` 生成可重排/混合 Word（页数一致为优化目标，≤200 页尝试），失败或 >200 页才落固定版式；`pdf.py` 的 `FIXED_LAYOUT` 路线同步优先可重排/混合；显式 `LayoutMode.FIXED` 仍直接固定版式并严格对齐页数。`docx_structure.classify` 将文本框段落占全部文字段落 ≥95%（或正文段为 0）判为 `fixed`，修复旧版近全文本框产物（正文仅 1–36 段、文本框数万段）被误报 `mixed`。混合渲染按区域降级：`docx_reflow` 新增 `mixed=True`/`needs_mixed_layout`，按源页分节并保持页面尺寸/边距，图片、展示公式、UNDETERMINED 文字用 `wp:anchor` 相对页面坐标浮动定位（图片锚定、公式 OMML/文本局部文本框、背景图 `behindDoc=1`），无表页装饰矢量复用 `pdf_fixed_layout.render_vector_graphics` 整页背景、有表页按 SEAL/FIGURE 裁剪矢量，纯图形未定区域/无块 FIGURE/缺失位图用 `render_page_region` 裁剪原图浮动兜底；纯文本或仅水平分隔线页面仍走单栏连续流。`tests/test_p205_mixed_render.py` 4 项通过。审计工具 `tools/audit_p205_mixed.py`：69 份样本记录上报形态并独立核对最终 DOCX 结构，67/69 成功（`加密的pdf.pdf` 需解密；`超大pdf-229页.pdf` 扫描 OCR 超 35 分钟未在窗口完成），成功项形态一致 67/67，整份文本框 1 份（≥800 页固定版式，1/69=1.4%），形态分布 reflow 40 / mixed 26 / fixed 1（自动兜底受影响 26 份已逐份复测），详见 `docs/baselines/20270101_p205_audit.{json,md}`。
- **测试、切片与全量结构评测**：`tests/test_p201_docx_reflow.py` 15 项（标题样式与 run 格式、多级编号/列表组重编号、`ListBlock`、表格样式/合并/表头/列宽/行高/题注、页眉页脚不混入正文、图片与题注、OMML 与回退、`Table` 几何字段往返与旧 JSON 兼容、重叠跨度收缩为合法矩形、XML 非法控制字符清洗、docx 评测器解析与连续流打分）；`tests/test_p108_render.py` 24 项（PyMuPDF `header.external` 表头、`None` 续格跨行/跨列、三线表压行表体按等行数换行拆回多行、OCR 页表格文字取自 OCR 行而非乱码文本层）。按 3.2 节 8 份切片验收（`docs/baselines/20261231_p201_reflow_slices.{md,json}`）：8/8 成功生成并可被 python-docx 重开，约 11.2 s；#7 入院记录 4 张表已有 2 张写 `tblHeader`、1 个跨 6 行合并格写出 6 个 `vMerge`（`assemble._table_from_raw` 读取 PyMuPDF `table.header.external=False` 判首行表头，`None` 续格计入跨度），另 2 张为框外独立表头不标 `tblHeader`；文本层乱码的 #7 传入 `RapidOcrEngine` 3 页 `ocr_pages` 后可生成 2 个 Heading 2 与 4 张文字可读表格（`Source.OCR` 页跳过 `_raw_tables`，表格由 OCR 行重建，无框线聚类网格偏大）。全量结构评测 `tools/eval_docx_reflow.py`（168 份有 GT 页切片，真实 docx 解析 + `compact` 归一 + 连续流字符对齐 + 同套 `_finalize`）：**168/168 生成成功、0 失败**（修复 11 份失败：`table_grid` 对 PyMuPDF 重叠合并矩形按锚点收缩至最大无冲突矩形，渲染器剔除 XML 非法控制字符），指标见 `docs/baselines/20261231_p201_reflow_eval.{json,md}`：字符召回 95.81%、标题 F1 0.7771、层级命中准确率 0.6269、列表 F1 0.3528、段落 F1 0.9182、阅读顺序 τ 1.0、表格单元格 F1 0.7990（精确率 0.6927 / 召回率 0.9437）、表格检出率 100%（83/83 GT 含表切片；评测报告新增该指标）、表格 CER 0.2584、可编辑块占比 1.0；对照 P1-07 基线 **7/8 项达标**（段落边界 F1 0.9182 略低于基线 0.9198；`headings_lists._parse_marker` 不把参考文献作者续行当字母编号列表；`paragraphs._body_break` 同左缘/标记行字体切换不拆段、等宽字体代码/JSON 块硬换行保留同段）。**P2-03 页面级表格发现（进行中）**：`document_ir/page_tables.py` 对非 OCR 页按 `get_text("words")` 行内间距切词块、聚类表格行带，以短文本中位长度/单块长度上限/长句占比/行×列填充率/至少 3 行过滤正文与公式碎片后，整页渲染 200 dpi 交给 `learned_table.structure_from_image_bytes(..., band_box=...)`（跳过内部 `table_band` 的 160 格上限，复用 SLANet+ 权重），把完全落入表带的 BODY/FOOTER/标题区域替换为 TABLE 区域并保留表题；与已有 PyMuPDF 表格区域及版面 FIGURE 区域按较小面积重叠 ≥0.3 排除，避免重复输出与图内标签误检；候选表带内按纵向空白分侧，若某侧长句占比过半则判定为双栏正文栏并整侧剔除后重新聚类行，避免左栏正文与右栏表格同行合并；`is_chart_like_table` 统计与包围盒相交、`fill` 和 `color` 均非空且宽 < 框宽 15% 的矩形，要求形状 ≥8、形状数/文字单元数 ≥0.45、填充色 ≥4，并同时接入 `detect_page_tables` 与 `assemble._raw_tables`（>80 文字单元的大矩阵默认放行，仅填充色 ≥64 的连续色阶热力图拒绝；跨页宽 >75% 的混合带不整带丢弃），过滤矢量柱状图/条形图；`tests/test_p203_page_tables.py` 39 项通过；连续色阶热力图过滤（填充色 ≥64）全量表格单元格 F1 0.7990→0.8057（精确率 0.7029、召回率 0.9436、CER 0.2531，tp 10438、pred 14849），#ai_01 0.4864→0.8435；紧排双栏页正文碎片栏兜底剔除后 F1 0.8057→0.8065（精确率 0.7033、召回率 0.9451、CER 0.2511，tp 10455、pred 14866），仅 #ro_08 0.7361→0.8696；三列人名/标签 + 短数值文本表（`_is_textual_numeric_band`）放宽行判定并保护姓名列不被正文剔除后 F1 0.8065→**0.8066**（精确率 0.7028、召回率 0.9465、CER 0.2475，tp 10470、pred 14898），#stat_me_06 0.814→0.847、#cs_lg_05 0.8898→0.8907，其余 166 份不变；参考文献逐词拆块伪表过滤（`_looks_like_bibliography_tokens`：`X.,` 缩写 + 逗号尾词 + URL 组合）后 F1 0.8066→**0.8070**（精确率 0.7034、召回率 0.9464、CER 0.2475，tp 10469、pred 14884），仅 #eess_sp_07 0.6479→0.7719，其余 167 份不变；严格双栏分栏重试（`_strict_two_column_bands`，通贯栏缝 + 两侧正文特征 + 整页已有候选带才启用）后 F1 0.8070→**0.8083**（精确率 0.7040、召回率 0.9487、CER 0.2514，tp 10495、pred 14907），#dc_05 0.2439→0.6333、#cr_07 0.8964→0.9294、#ir_06 0.8213→0.8465，其余 165 份不变；正文栏旁窄边栏小表兜底（`_margin_table_bands`，窄侧 4 行以上/宽 8%–35% 页宽/另一侧 ≥3 条同纵向长正文行，最小带宽 12% 页宽）后 F1 0.8083→**0.8089**（精确率 0.7032、召回率 0.9520、CER 0.2487，tp 10531、pred 14975），`arxiv_mistral7b_01` 0.5714→0.7414、`cl_07` 0.5873→0.6667、`hc_05` 0.9451→0.9494，`cs_lg_01` 0.6572→0.6333（tp 未降，v1 GT 未覆盖新检出真实附录表），其余 164 份不变；流程图/协议图标签伪表过滤（`is_diagram_like_table`，超长合并标签收纳 ≥4 个短标签子串）后 F1 0.8089→**0.8111**（精确率 0.7069、召回率 0.9515、CER 0.2518，tp 10525、pred 14889），`arxiv_cs_dc_05` 0.6333→1.0（pred 41→19），4 份电子病历标准样本微升，其余 163 份不变；`tests/test_p203_page_tables.py` 44 项通过。`assemble._expand_packed_rows` 在 `_table_from_raw` 中把 PyMuPDF 压成单行的等行数换行表体（统计公报三线表）按换行拆回多行，不等行数保持原样；单份 #39/#176 tp 18→225，全量表格单元格 F1 0.7208→0.7512；排除 FIGURE 区域使 doc117 的 56 个图内标签误检归零、doc43 正文表带 80→73；剔除双栏同高正文栏后全量表格单元格 F1 0.7468→0.7512（精确率 0.6635 / 召回率 0.8657），doc43 三张真表脱离正文/公式后正确成表；大表（≥12 行、≥4 列、填充率 ≥60%）仅在确有整列长标签（单格 >32 字或长格 ≥25%）时放宽到单格 ≤48 字、长格 ≤35%，#ir_06 0.3774→0.8182，全量 F1 0.7706→0.7734、召回率 0.9050→0.9120、CER 0.3236→0.2952，仅该切片变化；大表放宽档再允许表头紧排合并长块到 64 字（字母/汉字权重仍 ≤48），修复 #ro_06 表 7 因 51 字合并表头被拒，0.6602→0.9326，全量 F1 0.7734→0.7750、召回率 0.9120→0.9171、CER 0.2952→0.2877；图表过滤支持只填充不描边的多色柱体并接入版面表格框与横向框线带（`regions._table_boxes_for_page`），10 份切片提升（#ro_06 0.9326→1.0、#cl_01 0.7755→0.9063、#ai_02 0.734→0.8313 等），全量 F1 0.7750→0.7824、精确率 0.6711→0.6827、CER 0.2877→0.2890；结构模型/线框表列数偏少时由 `refine_with_geometry` 按表带内几何投影细化列结构（仅接受行数完全一致、列数至少 +2、填充率 ≥75%），#ai_08 0.6914→0.9392、#math_na_05 0.8125→1.0、#cr_07 0.8444→0.8964、#cv_08 0.9315→0.9681，全量 F1 0.7824→0.7888、精确率 0.6827→0.6858、召回率 0.9161→0.9282、CER 0.2890→0.2760；严格行数门槛避免 #ai_02 行数+1 被拆列回落；跨栏表带跳过水平不相交的单行长正文并保持连续，`_is_prose_column` 对 3 块侧栏要求全为长句，表带几何矩阵在原表 ≥4 列且恰多 1 列时也补列，#cv_05 0.8167→0.8869（p3 右栏 Table 3 恢复 5×5），全量 F1 0.7888→0.7897、精确率 0.6858→0.6860、召回率 0.9282→0.9302、CER 0.2760→0.2749；仅 #stat_me_06 轻微回落 0.8235→0.8140（GT 偏好合并格）；双栏页全局无表带时按竖直空白分侧做并排表重试（仅当左右两侧各有 ≥4 行且纵向重叠的表带才启用，避免图表刻度/局部表碎片误检），#cv_05 p5 并排 Table 7/8 恢复，#cv_05 0.8869→0.9026，全量 F1 0.7897→0.7901、精确率 0.6860→0.6853、召回率 0.9302→0.9327、CER 0.2749→0.2728（tp 10,290→10,317、pred 15,000→15,054）；公式碎片假表过滤（页面级表带按公式符号/希腊字母/数学排版括号判重，已建表发现公式为主时回退为公式段落），剔除公式方程假表，#math-ph_07、#econ_em_07 由 0→1.0，#ai_01 0.9362→0.9635，全量 F1 0.7901→0.7929、精确率 0.6853→0.6897、召回率 0.9327→0.9325、CER 0.2728→0.2729（tp 10,317→10,315、pred 15,054→14,956）；几何投影列缝紧阈值重试与全跨行膨胀合并（数值基线抬升导致 24×8 双行错位表恢复为 13×7 单行网格，覆盖 raw 与区域行两条重建路径），#math_st_08 0.1509→0.4889、CER 0.9207→0.0285，全量 F1 0.7929→0.7934、精确率 0.6897→0.6887、召回率 0.9325→0.9357、CER 0.2729→0.2677（tp 10,315→10,351、pred 14,956→15,030）；几何投影紧列缝阈值收紧至 0.45，并允许“结构模型漏表尾 1 行 + 宽表多 1 列”场景采用完整几何网格（#129 表8 恢复 18×7/12×7），#econ_em_08 0.8752→0.9261，全量 F1 0.7934→0.7946、精确率 0.6887→0.6891、召回率 0.9357→0.9383、CER 0.2677→0.2584（tp 10,351→10,380、pred 15,030→15,064）；检测并回退多栏正文宽假表（≥5 列、≥12 字且含中文句号/分号格跨 ≥3 列且占比 ≥50%，保留原区域行转回 BODY），#176/#39 统计公报正文假表 10×8/24 格清零、0.8946→0.9395，全量 F1 0.7946→0.7961、精确率 0.6891→0.6913、召回率 0.9383、CER 0.2584（tp 10,380、pred 15,064→15,040）；双色堆叠/分组条形图仅 2 种高饱和填充且柱体长边不一，对双色填充图同样过滤，灰度斑马纹/隔行底纹不误判（颜色饱和度 <0.15 或长边一致放行），#ai_07 0.3077→0.4444；收紧 `headings_lists._parse_marker` 裸数字英文候选（首词后须空白/行尾，避免“4 Argon)…”正文行触发列表），列表 F1 0.3517→0.3527、段落 F1 0.9179→0.9184，全量 F1 0.7961→0.7966、精确率 0.6913→0.6920、召回率 0.9383、CER 0.2584（tp 10,380、pred 15,000）；过滤极端稀疏布局假表（≥12 列且非空格 ≤8/填充率 ≤10% 回退正文）、图内整数刻度标签带（长宽比 ≥6、行 ≤5、整数刻度占比 ≥0.55 且邻域 ≥40 条绘图段，小数表格值明确不判刻度以保护 #dc_06 Table VII）并扩展希腊字母公式片段判定，#4/#104/#137 零 GT 假表清零、#math_st_08 0.4889→0.5057，全量 F1 0.7966→**0.7972**（精确率 **0.6929**、召回率 0.9383、CER 0.2584，tp 10,380、pred 14,980）；稀疏表格碎片整表重发现（仅对被排除的填充率 ≤0.85 薄表头/碎片盒，候选带同栏宽 ≤1.5 倍、完全包含且面积 ≥2 倍时才允许替换），#12 `local/公开-arxiv_cs_cv_01` p1 恢复 Table3/Table4 全表，0.9489→**0.9719**（tp 650→709 / pred 654→743），全量 F1 0.7972→**0.7990**（精确率 0.6927、召回率 0.9437、CER 0.2533，tp 10,439、pred 15,069），其余 167 份不变，`tests/test_p203_page_tables.py` 35 项通过；失败台账见 `docs/baselines/20261231_p203_table_ledger.md`。**仍未完成**：#7 不传 OCR 时仍 0 标题、自动 OCR 兜底未接入， #5 仅“目录”标题、#6 仅 1 个 Heading 2（P1-06 标题识别不足），P2-03 表格单元格 F1 0.7966 距 0.95 验收仍有差距（残余为部分真表过切/GT 漏表/紧列距表带漏行）；本模块已接入自动兜底 PDF → Word 链路（P2-05，见下），显式 `fixed` 仍走固定版式，能力计数（202）与前端 `?v=` 不变。 P2-04 页眉页脚/图注/脚注：`tests/test_p201_docx_reflow.py` 新增不同首页、逐页页码不提升为静态页脚、孤立页底行保留正文、题注前缀类型限制等用例（共 15 项）；`tests/test_p204_notes.py` 7 项；`tools/audit_p204_notes.py` 自动核对 p204d：页眉页脚 35 条/233 页次 231 命中（99.1%），相邻题注 201 对 195 正确（97.0%），台账 `docs/baselines/20270101_p204_audit.{json,md}`（规则化自动核对，非人工逐条看图签核）；全量 p204d 168/168 成功、列表 F1 0.3528、段落 F1 0.9182、字符召回 95.79%、表格 F1 0.7990 不变。

**P2-03 两列分节参数表与评测口径修正（2027-01-02）**：另新增两列分节标题 label/value 参数表发现（2027-01-02）：`_is_section_label` 严格识别表内小节标题并排除表题/图题/折行续词，`_sectioned_label_value_row` 仅在已有小节标题的表带内接受模型名/路径/含数字或符号的值行，`_band_is_table` 仅对带小节标题的两列表压列数并豁免长格占比；`replace_with_page_tables` 重写为密集旧表覆盖需候选面积 ≥1.5 倍、宽 ≤1.35 倍且旧表文本覆盖 ≥90%，否则保留旧表并拒绝重叠候选，旧表内候选仅满足拆分条件才拆分且未覆盖区域保留正文，`assemble._table_exclude_boxes` 不再预先排除 TABLE 区域而由替换判断统一处理；同时修正单元格评测口径（`tools/structure_sources.normalize_cell` 统一 Unicode 连字符/负号，`eval_structure._cell_counts` 预测格按 informative 计、tp≤预测匹配格，`eval_docx_reflow.parse_docx` 同步规范化），旧公式存在非 informative 预测格致精确率虚高/负 fp；本轮全量 168/168 成功、表格单元格 F1 **0.8113**（精确率 0.7055 / 召回率 0.9543 / CER 0.2427，tp 10557 / pred 14963），同口径旧 p204d 为 0.7987（+0.0126）；GT v2 草案排除待 OCR 样本 F1 **0.9465**（tp 13441 / gt 14189 / pred 14211，仍低于 0.95 约 0.0035，待用户 10% 抽查后冻结）；`tests/test_p203_page_tables.py` 49 项 + `tests/test_eval_structure.py` 12 项共 61 项通过。

## 模型级公式识别

项目统一 **Python 3.12**，`pix2tex 0.1.4` 及其依赖（`torch 2.15.0+cpu` / `transformers 5.23.0` / `tokenizers 0.23.3` 等）全部命中 cp312 预编译 wheel，**无需 MSVC、Rust 或独立虚拟环境**。在常规依赖之外再装：

```powershell
pip install pix2tex matplotlib
```

首次运行会从 HuggingFace 下载 `weights.pth`（97.4 MB）与 `image_resizer.pth`（18.5 MB）到 `%APPDATA%\Python\Python312\site-packages\pix2tex\model\checkpoints`，之后走本地缓存。

**不装也能用 / 如何卸载**：`pix2tex` 是可选 extra，不装时 `InProcessPix2TexRecognizer.available=False`，公式链自动回退到启发式 + Windows OCR（图片公式仍产出带「需人工校对」标记的 LaTeX 候选，只是精度低于模型）。低内存机器可不装，或直接 `pip uninstall pix2tex`；`matplotlib` 只用于评测脚本，卸载模型后可一并卸载。若要保留模型能力但不在本机加载，设置 `CONVERT_FORMULA_ENDPOINT` 指向外部服务即可。

**进程内识别链**：`InProcessPix2TexRecognizer` 延迟加载并复用一个进程内推理实例（归 `ProcessResources` 的进程级懒加载槽，推理用可重入锁串行化），直接在本进程完成 PNG → LaTeX，不再需要子进程、跨版本解释器或固定前缀协议。P2-06 起实例改为 `analysis/pix2tex_engine.py::Pix2TexEngine`：绕开 `pix2tex.cli` 的 pandas/transformers 等重型导入，直接加载 `pix2tex.models.get_model` 权重、tokenizer 与宽度回归器并复现官方预处理/后处理；按行/裁剪图哈希做有界结果缓存（上限 512，同一公式行复用结果），并按源文本 ASCII 字母数字签名长度限制最大解码步数 `decode_cap()`（与公式 OCR 校验允许的最大 LaTeX 长度一致，避免畸变公式陷入重复输出且不截断可通过校验的结果）。保真链公式 OCR pass 先尝试文本层确定性转换：`analysis.formula.to_latex` + OMML 往返签名完全一致才采用，不再渲染裁剪图或调用模型；模型不可用/失败时回退该文本层路径。自动兜底的混合/可重排产物在写盘后以 `allow_model=False` 补回确定性 OMML，不加载模型。组合根按优先级装配：外部 HTTP 模型（3，可选）→ 进程内 pix2tex（4，装了即用）→ 文本层启发式（10）→ Windows OCR（20）。`pix2tex` 未安装时该后端 `available=False`，链自动回退，其余能力不受影响。

**识别质量评测**：`tools/eval_pix2tex.py` 用 `matplotlib` mathtext 把 8 条公式按 LaTeX 语义真正排版（上标 / 分式 / 根号 / 求和 / 积分是结构化排版，不是纯文本 `^`），再送进进程内模型。本机基线（严格归一）：平均归一化相似度 **0.770**、精确匹配 1/8、≥0.8 共 4/8；`a^2+b^2=c^2` 完全命中，`\sum_{i=1}^n i=\frac{n(n+1)}{2}` 仅把 `i` 读成 `j`，而 `E=mc^2\pm2` 与含 `\frac+\sqrt` 的复合式误差较大。**语义等价口径的划分与真错误边界见「P2 审计」小节**——严格相似度会冤枉排版等价的候选（如 `E=m C^{2}`），不能单独作为可用性判据。

```powershell
python tools\eval_pix2tex.py --output eval.json
```

`matplotlib` 只用于生成评测图片，不进入项目运行时。

**常驻服务（可选）**：进程内模型已复用实例，单进程批量转换无需额外服务。若要让多个进程或机器共享同一份模型，可用 `tools/formula_service.py`：标准库 `ThreadingHTTPServer` 实现，`POST /parse` 收 `{"text","image_base64"}` + 可选 `Authorization: Bearer`，回 `{"latex"}`；`GET /health` 可探活；请求体与图片各 8 MB 上限。配置 `CONVERT_FORMULA_ENDPOINT` / `CONVERT_FORMULA_ALLOW_PRIVATE=1` 后它进入识别链首位（priority 3），共用 SSRF 校验。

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

**其他方案**（可选）：系统级 Tesseract（`winget install -e --id UB-Mannheim.TesseractOCR`，勾选 `Chinese (Simplified)`，把安装目录加入 PATH 或设置 `CONVERT_TESSERACT_PATH`）；或在具备 `onnxruntime` wheel 的 Python 上 `pip install rapidocr-onnxruntime`。注意 PyPI 的同名包 `tesseract` 是天文物理工具，与 OCR 无关，`pip install Tesseract` 无效——检测到该误装时不可用原因里会直接给出 `pip uninstall tesseract` 提示。

在没有任何 OCR 运行时的机器上，`tests/test_ocr_offline_pipeline.py` 仍用真实 TSV 样本把 Tesseract 解析 → 识别内核 → 可搜索 PDF 写出 → 同步 OCR 端点串成离线契约（中英文拼接、bbox 坐标契约、低置信度统计、输入 blob 回收）。

## 可观测性配置与熔断

**日志**：每次启动在 `storage/logs/` 新建一份按启动时间命名的文件（`app-YYYYMMDD-HHMMSS-<pid>.log`），互不覆盖，同日多次启动也不会写进同一份；打包版写到 exe 同级 `storage/logs/`（`main.py` 在解析 settings 后显式传入日志目录——默认推导基于代码位置，冻结版会指向每次打包都被清空的 `_internal/`）。stderr 与文件同为 JSON 行（`ts` / `level` / `logger` / `message` / `request_id`，请求日志另带 method / path / status / duration_ms）。启动记 `logging_ready` 与 `startup`（host、port、存储目录、任务存储、并发上限、日志路径）、就绪记 `service_ready`、退出记 `service_exit`；桌面版失败时除日志外另写 `storage/startup-error.log` 便于窗口模式直接查看。

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `CONVERT_LOG_LEVEL` | `INFO` | 设 `DEBUG` 打开细粒度日志（能力注册、转换器选择与耗时、操作参数名、任务阶段） |
| `CONVERT_LOG_DIR` | `storage/logs` | 日志目录；打包版默认 exe 同级 |
| `CONVERT_LOG_FILE` | `1` | 设 `0` 只输出 stderr、不落文件 |
| `CONVERT_LOG_KEEP` | `30` | 只保留最近 N 份启动日志，`0` 表示不清理 |

`GET /api/metrics` 暴露 Prometheus 指标：`convert_requests_total`、`convert_request_duration_seconds`（按 method/path/status）、`convert_active_tasks`、`convert_task_transitions_total`。指标用独立 Registry，不污染全局状态；端点在未配置 token 时免鉴权，配置 token 后与其余 `/api` 端点一样需要 Bearer 令牌（Prometheus 可用 `authorization` 配置携带）。

公式模型后端内置轻量熔断：连续 5 次故障后短路 30 秒，期间链自动回退到本地实现；成功一次即重置。熔断状态在进程内，重启清零。

## 完整环境变量参考

`CONVERT_HOST`、`CONVERT_PORT`、`CONVERT_LOG_LEVEL`（`INFO` 默认 / `DEBUG`）、`CONVERT_LOG_DIR`、`CONVERT_LOG_FILE=0`、`CONVERT_LOG_KEEP`、`CONVERT_STORAGE_DIR`、`CONVERT_WEB_DIR`、`CONVERT_MAX_UPLOAD_MB`（默认 200 MB）、`CONVERT_MAX_BATCH_MB`（默认 500 MB）、`CONVERT_RESULT_TTL_HOURS`、`CONVERT_TASK_RETENTION_HOURS`（默认 72 小时）、`CONVERT_MAX_PDF_PAGES`（默认 200）、`CONVERT_MAX_IMAGE_PAGES`（默认 2000）、`CONVERT_MAX_PPTX_PAGES`（默认 2000）、`CONVERT_MAX_DOCX_PAGES`（默认 1500）、`CONVERT_MAX_SCANNED_DOCX_PAGES`（默认 500）、`CONVERT_RENDER_ZOOM`（默认 1.6）、`CONVERT_IMAGE_JPEG_QUALITY`（默认 90）、`CONVERT_IMAGE_JP2_LOSSLESS`（默认 1 无损）、`CONVERT_PDF_HTML_MODE`（`semantic` 默认 / `fixed`）、`CONVERT_PDF_MARKUP_ENGINE`（PDF → Markdown 与语义 HTML 的结构引擎，`model` 默认走语义文档模型渲染 / `classic` 回退旧实现，P1-08）、`CONVERT_SPREADSHEET_XML_MODE`（`spreadsheetml` 默认 / `structure`）、`CONVERT_PDF_RTF_PAGE_BREAKS`（默认关闭，按源页硬分页）、`CONVERT_PDF_FIXED_LAYOUT`（默认关闭，设 `1` 默认走保留原版式）、`CONVERT_CHUNK_WORKERS`（PDF→Word 分块并行度，默认按 CPU、总内存与分块阶段可用内存推导并预留主进程/系统内存，Office 计页在进程池关闭后执行）、`CONVERT_CHUNK_PAGES`（单块页数，默认按篇幅档位）、`CONVERT_CLEANUP_INTERVAL_SECONDS`（默认 3600）、`CONVERT_MAX_CONCURRENT_BATCHES`（默认按 CPU 自动推导，1–5）、`CONVERT_BATCH_TASK_WORKERS`（单批内任务并行度，默认 2，不超过批次并发上限；闸门按任务计数，批次本身不占槽位）、`CONVERT_OCR_MIN_CONFIDENCE`（默认 0.6）、`CONVERT_OCR_RENDER_ZOOM`（默认 2.0）、`CONVERT_OCR_LANGUAGES`（逗号分隔，如 `chi_sim,eng`）、`CONVERT_OCR_WORKERS`（OCR 逐页并行度，默认 0 由引擎推导；扫描件转 Word 页面流水线取 `max(4, 该值)`）、`CONVERT_OCR_DISABLE_DML`（设 `1/true/yes/on` 强制 RapidOCR 走 CPU；默认 Windows 且 onnxruntime 带 DirectML 时自动用 GPU，P2-07）、`CONVERT_OCR_BACKEND`（`auto` 默认 / `rapid` / `tesseract` / `windows`，指定优先引擎，不可用时按回退链继续）、`CONVERT_TESSERACT_PATH`（系统级 `tesseract.exe` 完整路径，未加入 PATH 时使用）、`LIBREOFFICE_PATH`（`soffice` 可执行文件路径）、`CONVERT_OFFICE_COM`（默认 1，设 0 禁用 WPS / Office COM 导出）、`CONVERT_OFFICE_HOST`（默认 1，设 0 关闭常驻 PowerShell 宿主）、`CONVERT_OFFICE_HOSTS`（Office 活跃宿主并发上限，1–8，默认跟随 `CONVERT_MAX_CONCURRENT_BATCHES` 推导的批次并发值；空闲缓存固定保留 2 个）、`CONVERT_FIREWALL`（默认 1，设 0 跳过防火墙放行申请）、`CONVERT_FORMULA_ENDPOINT`（外部公式识别模型服务）、`CONVERT_FORMULA_API_KEY` / `CONVERT_FORMULA_TIMEOUT`（默认 10 秒）/ `CONVERT_FORMULA_ALLOW_PRIVATE=1`、`CONVERT_TABLE_MODEL`（默认 `auto`，`off` 关闭结构模型）、`CONVERT_TABLE_MODEL_PATH`、`CONVERT_TABLEFORMER`（默认关闭，设 `1` 启用）、`CONVERT_TABLEFORMER_PATH`、`CONVERT_TASK_STORE`（`sqlite` 默认 / `json` 已弃用，仅兼容保留）、`CONVERT_API_TOKEN`（非回环绑定时必填）、`CONVERT_OPEN_BROWSER=0`。服务启动时会清理超过 `CONVERT_RESULT_TTL_HOURS`（默认 24 小时）的上传与结果文件。上传文件会校验文件头是否与扩展名一致，文本类格式不校验；PDF 转图片受页数与渲染倍率限制；后台批次受并发上限约束。

## 测试环境限制说明

测试覆盖领域状态机、用例编排、接口层契约、转换适配器与文档操作的真实冒烟测试，以及缺陷修复、统一执行模型与资源生命周期的回归测试。接口层有三层验证：① 同步直调路由函数 + 异常处理器直测（状态码、413 限制、下载头与错误响应）；② 孙进程驱动的**真实 ASGI 端到端测试**（`TestClient` 全栈）；③ 孙进程驱动的**真实 TCP HTTP 端到端测试**（`tests/test_tcp_e2e.py`）：孙进程内用 `uvicorn` 监听回环随机端口、`httpx` 走真实 TCP socket，覆盖健康检查、能力表、版面分析、转换任务与后台执行、结果下载、zip 归档与错误 envelope。允许事件循环与回环连接的机器上 ②③ 正常执行；受限环境下会自动跳过。

本机工具环境限制网络与事件循环：由工具直接启动的进程无法运行 asyncio；孙进程在 3.12 下连自己的回环端口也 `TimeoutError`，`uvicorn` 无法启动。因此 ASGI / 真实 TCP 端到端用例在本环境自动跳过，不在本环境假装通过；常规机器不受此限制。所有文件写入 pytest 临时目录，不启动 LibreOffice、不联网。
