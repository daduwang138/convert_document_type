# 文档转换工具 · MFQ 测试设计

本文件是测试设计的**唯一权威来源**。用例按设计节点命名（`test_md_*` / `test_fi_*` / `test_qc_*`），覆盖追踪表建立"设计节点 → 用例"的映射。

MFQ（邰晓梅提出的结构化测试分析方法）分三阶段：**KYM**（Know Your Mission，理解测试对象）→ **MD/FI/QC** 三个维度的测试分析与设计 → 用例设计。流程为「需求/规格 → 测试分析 → 测试设计 → 用例设计」，本文件覆盖前两步，用例由 `tests/test_mfq_*.py` 承接。

## 0. 打包 exe 端到端门禁

`tools/e2e_packaged.py` 启动 `dist/文档转换服务/文档转换服务.exe`（临时 storage、自动空闲端口），调用 `/api/health`、`/api/conversions` 上传 TXT/MD，轮询 `/api/tasks` 后下载校验 DOCX ZIP 与 HTML 正文；`ci.yml` 的 `packaged-e2e` 作业每次 push 构建后执行，`release.yml` 构建后执行。

## 0.1 公开基准与提交门禁

静态与类型门禁统一由 `tools.dev` 入口执行（`.githooks/pre-commit` 调 `quick --staged`，`ci.yml` 调 `full`）：对 `convert_tool/`、`tests/`、`tools/`、`main.py`、`build_server.py` 跑 ruff / format，mypy 覆盖 `convert_tool` 与 `main.py` / `build_server.py`，并对 `web/*.js` 全部脚本执行 `node --check`（同步由 `tests/test_frontend_render.py` 的语法用例兜底）。`quick` 额外运行契约守卫与按改动映射的关联测试，核心模块无法映射或关联测试超过 15 个时自动升级为全量门禁（跳过 `doctor --smoke`）；`full` 额外运行 compileall、全量 pytest 与 `doctor --smoke`。

`tools/benchmark_gate.py --check` 在每次提交（`.githooks/pre-commit`）和 CI 中自动运行：

- 校验 `tools/public_corpus.json` 至少 100 份公开样本、字段/类别完整、文件名唯一、静态 URL 去重；
- 校验 `docs/BENCHMARK.md` 与 `docs/baselines/*.json` 同步；
- 校验 13 项核心指标不低于收敛台账阈值：流式/固定版式行位置分 ≥0.95、严格对齐 ≥0.88、页匹配 ≥0.95；公式全量保守可编辑率 ≥0.88、可评估 ≥0.95，数学公式保守 ≥0.90、可评估 ≥0.95；表格 CER ≤1%、F1 ≥0.95、结构一致率 ≥0.88。
- 本地用 `py -3.12 -m tools.fetch_public_corpus --workers 6` 下载 111 份公开样本到 `tests/公开样本/` 后，可追加 `--require-samples` 核对文件存在、下载状态与 sha256；PDF 本体不入库，CI 默认只校验清单与基线快照。
- 111 份扩展保真与双模式版式基线结果见 `docs/baselines/public_corpus_111_baseline.json/.md`、`public_corpus_111_layout_flow.json/.md`、`public_corpus_111_layout_fixed.json/.md`，并汇总进 `docs/BENCHMARK.md`（`test_benchmark_dashboard.py` 锁定 111 扩展指标与看板同步）。

## 1. KYM — 理解测试对象

按 CIDTESTD 引导词记录：

| 维度 | 内容 |
|---|---|
| **C**ustomer | 本地桌面用户，核心动作是上传文档、选能力、拿结果/打包下载；痛点是"格式不支持""扫描件没文本""任务卡住""结果莫名消失" |
| **I**nfo | 转换能力由 `converters/factory.py` 注册表驱动（当前 177 条能力，随可选依赖增减）；文档操作 24 项（部分带参数），数量以 `GET /api/transformations` 实测为准；OCR、版面分析两条旁路；外部依赖 LibreOffice / Tesseract / pix2tex / Ghostscript / HTTP 模型均可在运行时缺失 |
| **T**ask | 验证「上传 → 转换/OCR/操作 → 下载/归档」主链路及异常路径；不验证第三方库自身的正确性，只验证本工具对它的适配与降级 |
| **C**onstraint | Python 3.12；本地文件系统；单实例（文件锁）；浏览器可匿名加载首页，API 可选 Bearer token |
| **T**est Environment | Windows / Linux 双平台；依赖可装可不装，能力矩阵随环境变化；测试用临时目录隔离 |
| **D**ev & Quality | 领域状态机、CAS 乐观并发、TTL 清理、进程互斥、SSRF 防护、路径穿越防护是历史高危区 |
| **D**amage / 风险 | 已修复缺陷集中在：终态被并发覆盖、取消后仍执行转换、清理误删续传任务、归档全量内存、上传失败残留 blob、持久化与恢复竞态 |

**测试边界**：前端只验证「真实渲染结果」而非 mock 一致性（`tests/test_frontend_render.py` 用无头浏览器跑真实页面，找不到浏览器时 skip）；不含第三方转换结果的像素级正确性（仅验证流程与不变量）。

### 1.1 全工程子系统与测试边界

全工程按 10 个子系统建模：每个子系统都必须落到至少一个 MD/FI/QC 节点，不能只测主流程而漏掉外围入口。

| 子系统 | 主要代码 | 设计节点 | 主要验证入口 |
|---|---|---|---|
| 领域与任务状态机 | `domain/entities.py`、`application/use_cases/` | MD-01..12、FI-03、FI-04、FI-08 | `test_domain.py`、`test_mfq_md.py`、`test_resume.py` |
| 输入归一与源文件守卫 | `domain/value_objects.py`、`converters/input_guard.py` | MD-19 | `test_mfq_platform.py`、`test_corrupt_inputs.py` |
| 转换能力注册表（177 条） | `converters/factory.py`、`converters/registry.py` | MD-20、MD-23 | `test_mfq_platform.py`、`test_converters.py`、`test_eval_format_matrix.py` |
| PDF/Word 版式与表格保真 | `converters/pdf*.py`、`fidelity/` | MD-14..18、FI-09 | `test_mfq_borders.py`、`test_pdf_table_rules.py`、`test_pdf_fixed_layout.py` |
| 文档操作（24 项） | `infrastructure/operations/` | MD-21 | `test_mfq_platform.py`、`test_p0_operations.py`、`test_operation_params_validation.py` |
| OCR 与扫描件链路 | `infrastructure/ocr/`、`converters/scanned*.py` | MD-22 | `test_ocr_pipeline_resume.py`、`test_ocr_pipeline_concurrency.py`、`test_scanned_table.py` |
| 任务持久化、归档与清理 | `infrastructure/persistence/`、`queries.py`、`expiration.py` | MD-24、QC-02..04 | `test_sqlite_tasks.py`、`test_archive_limits.py`、`test_reliability.py` |
| HTTP API 与错误契约 | `interfaces/http/` | FI-07、FI-10、QC-01、QC-05 | `test_api.py`、`test_asgi_e2e.py`、`test_error_envelope.py` |
| 前端全能力与操作链路 | `web/` | FI-11、FI-12 | `test_e2e_playwright.py`、`test_frontend_render.py`、`test_operation_fields_shared.py` |
| CLI、打包、文档与基准 | `cli.py`、`build_server.py`、`tools/`、`docs/` | MD-25、QC-06、QC-08、QC-09 | `test_cli.py`、`test_docs_consistency.py`、`test_dev_workflow.py` |


## 2. MD — 单功能建模（Model-Based Discrete Function）

### 2.1 核心模型：任务状态机

状态：`PENDING` / `RUNNING` / `COMPLETED` / `FAILED` / `EXPIRED`。终态集合由 `TaskStatus.terminal()` 统一派生。

事件与守卫（`domain/entities.py`、`application/use_cases/`）：

| 编号 | 当前状态 | 事件 | 守卫 | 期望结果 |
|---|---|---|---|---|
| MD-01 | PENDING | start | 状态为 PENDING | → RUNNING，progress=5，version+1 |
| MD-02 | RUNNING | advance(percent) | 状态为 RUNNING | progress 单调不减且 ≤ 99 |
| MD-03 | RUNNING | complete | 状态为 RUNNING | → COMPLETED，progress=100，result 写入 |
| MD-04 | PENDING/RUNNING | fail | 非终态 | → FAILED，error_code 置位，version+1 |
| MD-05 | RUNNING | request_cancel | 非终态 | 状态**不变**，cancel_requested=true |
| MD-06 | 任意 | request_cancel | 终态 | 幂等返回，不修改状态 |
| MD-07 | RUNNING/PENDING | interrupt | 非终态 | → FAILED(code=task_interrupted)，阶段置 FAILED |
| MD-08 | FAILED | requeue | 仅 FAILED | → PENDING，stages 重置、artifacts 清空、source 保留 |
| MD-09 | 非 FAILED | requeue | 非 FAILED | 抛 InvalidTaskStateError |
| MD-10 | COMPLETED + result 存在 | expire_result | 仅 COMPLETED | → EXPIRED，result 清空，updated_at 保持 |
| MD-11 | 任意终态 | fail/interrupt | 终态 | 幂等，不覆盖已有终态与 error_code |
| MD-12 | PENDING 且 cancel_requested | execute | 取消标记 | 不调用 runner，→ FAILED(code=task_cancelled) |
| MD-13 | RUNNING | CAS 冲突且存储已终态 | 版本冲突 | 本地执行结果**不得**覆盖终态（单次写保护） |

### 2.2 辅助模型

- **Upload 模型**：`validate → 落盘(uuid 文件名) → 返回 Document`；任一环节失败不留残片。
- **归档模型**：`请求 task_ids → 过滤 COMPLETED → 总量/数量上限 → 流式 zip`；重复文件名加 `(n)` 后缀。
- **能力模型**：`注册表 + 探针(TTL 缓存) → Capability(available, reason)`；`refresh()` 使缓存失效后重新探测。
- **图片导出模型**：PDF → PNG（单页得 PNG，多页自动打包 ZIP）/ 多页 TIFF；共用「页数校验 → 逐页渲染 PNG 字节 → 按格式写出」管线，写出器由目标格式分派表选择。输出格式随页数变化时，`Converter.convert` 返回实际扩展名，由 runner 重命名 blob 并按新扩展名发布。
- **图片像素格式模型**：`ImageExportOptions` 值对象覆盖颜色模式（含 1-bit 二值）、调色板颜色数与抖动、位深（auto/8/16，16-bit 仅 PNG/TIFF）、TIFF 压缩（none/LZW/ZIP/G4）、多帧策略（多页 TIFF / GIF·WebP·AVIF·HEIC 动图保留或首帧）、ICO 多尺寸与 ICC（保留/剥离/sRGB/Display P3/Adobe RGB）。`test_image_formats.py` 断言回读模式、位深、像素值、帧数/时长、ICO 尺寸集合与 ICC 转换色差；`test_image_export_api.py` 覆盖序列化、HTTP Form 校验与端到端参数落盘。
- **图片新格式（P2 第一批）**：9 种栅格格式 72 方向 + PSD → 9 栅格/PDF + AVIF/HEIC → PDF 注册完整；`test_image_formats.py` 验证 AVIF/HEIC 的透明、ICC、EXIF、动图/首帧、目标体积压缩，PSD 合成图（含 RGBA 透明与转 PDF 嵌入 PNG）及损坏/伪造文件头校验（`test_p0_limits.py`）。
- **操作参数模型**：操作处理器签名为 `(sources, target, params)`；参数从表单显式提取，缺失或越界抛 `InvalidOperationInputError`。带参能力：页码（位置/起始页）、旋转（角度）、裁剪（四边比例）、水印（文字/透明度）、加密/解锁（密码）、密文/去水印（文本）、表单（JSON 字段）、压缩（档位）、比较（上下文行数）、增强（阈值）。

### 2.3 基础用例覆盖策略

状态机采用「状态覆盖 + 迁移覆盖 + 关键迁移对」：每个状态至少进入一次，每条迁移至少执行一次，重点迁移对（start→cancel→fail、start→complete→expire、fail→requeue→start）必须成组测试。非法迁移验证守卫生效。

### 2.4 PDF→Word 框线与表格保真模型

被测对象是「源 PDF 矢量框线 → Word 表格边框」的保真输出。核心输入是 PyMuPDF `get_drawings()` 的线型/颜色/线宽/透明度、页面文本行，以及 DOCX 表格行结构与 `tcBorders/tblBorders`。

| 编号 | 模型节点 | 规则与不变量 | 风险 |
|---|---|---|---|
| MD-14 | 框线可见性与填充判定 | 透明度 ≤ 0.01 的描边/填充不是可见框线；白底填充矩形忽略；细长深色填充矩形可作为 `single` 实线 | 透明构造线/蒙版被误识别为框线，切出 phantom 行 |
| MD-15 | PDF dash → Word 边框 | 按 dash 首个实线段长度判 `dotted/dashed`（如 `[0 2.25]` 是 dotted）；`sz=round(width*8)`、颜色按 RGB 写入；表单引擎与 pdf2docx+table_rules 两条路线同源一致 | 宽间距点线被写成虚线，或颜色/线宽丢失 |
| MD-16 | 流式 table_rules 四边显隐 | 逐行匹配源文本，按源水平/垂直框线还原四边；源页无底边写 `nil`；表级 `tblBorders` 统一写 `none`；无横线视觉行合并 | 默认实线网格补出多余线，或缺失边误画实线 |
| MD-17 | 固定版式矢量框线 | 固定版式将矢量图形/框线渲染成页面背景图，不把源框线归一成 Word 表格边框 | 固定版式丢框线或输出表格化假版式 |
| MD-18 | 空行与 `vMerge` 保守边界 | 表内出现完全空 `<w:tr>` 时整表跳过；含 `vMerge` 的单元格不改写边框（见收敛台账 §7.7） | 错配行几何造成更大面积错线，先保守保留 |

### 2.5 框线保真基础用例策略

- **样式矩阵**：`single`、`[1 1]`、`[0 2.25]`、`[0.5 3]`、`[4 2]`，叠加线宽与颜色检查。
- **可见性矩阵**：透明描边、透明填充、白底填充、深色细填充矩形。
- **显隐矩阵**：完整四边、分开四边（底边缺失写 `nil`）、无内部横线的多行正文。
- **引擎矩阵**：表单/坐标引擎、流式 pdf2docx + `table_rules`、固定版式。
- **保守边界**：空表行整表跳过、重复执行幂等、多表连续匹配游标推进。

### 2.6 平台与全工程横切模型

| 编号 | 模型节点 | 规则与不变量 | 风险 |
|---|---|---|---|
| MD-19 | 格式归一与源文件守卫 | 扩展名别名（jpeg/docm/xlsm/pptm/heif/tif/yml 等）归一；全部已注册转换键先检查源文件存在；不可用键抛带原因的 UnsupportedConversionError；损坏 OOXML 转中文 ConversionError | 别名漏配、缺失/坏包漏到第三方库抛英文异常或产出空文件 |
| MD-20 | 能力目录完整性 | 目录 202 项 = 177 转换 + 24 操作 + 1 OCR；标识唯一；转换键与转换注册表同源；操作均有标签/结果名/结果格式/分类/文件数上下限；不可用必有 reason | 前端少项/重复项、空 label、不可用却无原因 |
| MD-21 | 文档操作准入矩阵 | 24 项操作全部有处理器与能力元数据；min_files/max_files/accepted_formats 生效：合法接受，空输入/超过上限/格式不符拒绝；未知操作拒绝 | 入口校验缺失，越界文件数或错格式进入处理器 |
| MD-22 | OCR 与扫描件流水线 | OCR 引擎/状态选择、阶段（检测→识别→写出）推进、进度、取消、续传、失败保留源、成功回收源；扫描件不走普通文本假成功 | 扫描件链路卡死、无法续传、把 OCR 结果降级成整页图 |
| MD-23 | 动态输出扩展名与结果发布 | 多页图片导出返回实际扩展名（如 .zip），runner 按实际扩展名重命名并发布；空结果必须失败并回收 blob | 下载扩展名错误、空产物被标记为成功 |
| MD-24 | 持久化、归档与清理 | 任务/版本 CAS 持久化、SQLite 迁移、归档仅取 COMPLETED、同名去重、TTL 清理不删受保护 blob | 重启丢任务、归档 500、清理误删源或结果 |
| MD-25 | CLI 与批量模板 | info/convert/ops/batch 四命令；退出码 0/1/2 语义；batch 模板先整体预校验再执行；单文件失败隔离 | 批处理半途失败、退出码错、参数未校验 |

## 3. FI — 功能交互测试分析与设计

单功能正确不代表组合正确。以下五组交互是设计重点：

| 编号 | 交互对象 | 风险 | 设计要点 |
|---|---|---|---|
| FI-01 | 上传 → 转换 → 下载结果 | 结果发布失败残留空 blob | runner 产出空文件时，目标 blob 被清理，任务转 FAILED |
| FI-02 | 上传 → 归档 → 下载 | 归档期间结果被 TTL 清理 / 重复文件名 | 归档基于任务快照筛选 COMPLETED；同名结果加序号；流式响应关闭后释放临时流 |
| FI-03 | 取消 × 恢复 × 续传 | 恢复把用户已取消任务复活；续传后源文件过期 | 启动恢复只处理 PENDING/RUNNING；续传校验输入文件存在（多文件操作要求全部输入仍在）；终态不被覆盖 |
| FI-04 | 执行 × TTL 清理 × 并发闸门 | 清理删掉正在执行任务的 blob；满载时清理阻塞 | 受保护 blob 集合覆盖所有非终态任务的 source/result/artifacts/inputs；清理按版本复核后再删 |
| FI-05 | 能力探测 × 执行 | 运行中依赖状态翻转导致校验与执行落到不同引擎 | 一次业务操作绑定同一引擎快照；refresh 后新操作才看到新状态 |
| FI-06 | 单实例锁 × 关闭失败 | 后台任务未 drain 完时释放锁导致并发写 | close 返回 False 时保留锁；第二次实例启动被拒 |
| FI-07 | 鉴权 × 路由 | 静态资源/首页被误保护导致前端死锁；API 未保护 | `/api/health`、`/api/metrics` 公开；其余 API 需 Bearer；非回环绑定强制 token |
| FI-08 | 删除 × 运行中任务 × 批量 | 删除运行中任务导致执行器写回幽灵记录；批删部分成功留下不一致 | 非终态任务整批拒绝删除（提示先取消），校验先于任何副作用；批删去重；删除同时回收 source/result/artifacts/inputs |
| FI-09 | 多表连续匹配 × 源行游标 | 前一表的源行游标未推进，第二张同文表错配前一表的框线样式 | 同一 PDF 内多张表按文档顺序消费源行；同文多表时后表必须使用第二段源框线（dotted vs dashed 可区分） |
| FI-10 | 多入口能力目录一致性 | HTTP `/api/transformations`、容器列表用例、转换注册表、操作注册表分别维护一份能力口径 | 清单接口直接取容器用例；其转换 ID 集合等于当前转换注册表，操作 ID 集合等于 OperationType 全集，含 1 项 OCR |
| FI-11 | 前端全能力渲染 × 24 操作表单 | 前端按 kind 分区漏项、操作表单字段与后端脱节、提交缺必填字段 | 真实服务端 Playwright 遍历 202 项能力展示与 24 项操作表单/字段契约 |
| FI-12 | 任务类型隔离 × 下载 | 文档操作任务串到格式转换列表、下载扩展名与响应字节不一致 | 两类任务分 Tab 显示且互不串台；下载响应校验扩展名与文件头/可打开性 |

## 4. QC — 质量属性测试分析与设计

| 编号 | 属性 | 设计要点 | 关键用例 |
|---|---|---|---|
| QC-01 | 安全性 | 非回环绑定必须 token；Bearer 恒定时间比较；外部端点 SSRF 白名单；magic number 校验；zip 条目名无路径穿越 | `test_qc_auth_*`、`test_qc_endpoint_*` |
| QC-02 | 并发一致性 | 版本号 CAS；有限重试；终态保护；单实例互斥；后台任务闸门 | `test_qc_cas_*`、`test_qc_single_instance_*` |
| QC-03 | 可靠性 | 异常路径文件回收；启动恢复；续传；过期收敛；关闭排空 | `test_qc_cleanup_*`、`test_qc_close_*` |
| QC-04 | 性能边界 | 归档数量/字节上限；TIFF 页数上限；图片帧数上限；探测不阻塞并发读者 | `test_qc_limits_*` |
| QC-05 | 可观测性 | 请求计数器与耗时直方图；request_id 贯穿日志与错误响应；错误分类不泄露内部上下文 | `test_qc_metrics_*` |
| QC-06 | 交付文档一致性 | 能力计数、API 表、环境变量、打包可选依赖、内置使用说明、基准看板与已下线功能必须和代码/构建脚本一致 | `test_docs_consistency.py`、`test_benchmark_gate.py`、`test_benchmark_dashboard.py` |
| QC-07 | 框线后处理幂等性 | 同一 DOCX 重复执行 `table_rules` 第二次必须无变更：行数、段数与边框样式保持不变 | `test_mfq_borders.py::test_qc07_table_rules_second_run_is_idempotent` |
| QC-08 | 测试设计可追溯性 | TEST_DESIGN.md 中引用的测试文件/用例必须真实存在；每个 MD/FI/QC 设计节点必须在覆盖追踪表有记录 | `tests/test_mfq_platform.py::test_qc08_test_design_references_exist_and_every_node_is_traced` |
| QC-09 | 全量能力清单覆盖 | 当前注册表的 177 转换 + 24 操作 + 1 OCR 必须全部列在设计文档附录 A | `tests/test_mfq_platform.py::test_qc09_test_design_lists_every_live_capability` |

## 5. 测试数据设计

- **文档样本**：最小 PDF（1 页文本层）、扫描件模拟（图片页）、带表格/公式的 PDF、多帧 TIFF、非法扩展名但合法内容、合法扩展名但内容不符。
- **任务样本**：五状态各一；带 artifacts/stages 的失败任务；超保留窗口的终态任务；被并发更新的任务（版本号错配）。
- **依赖样本**：PIL/PyMuPDF/LibreOffice 可用与不可用两种；OCR 引擎在线/离线；公式 HTTP 模型在线/离线/慢响应/响应超大。
- **并发样本**：8 线程同时读引擎状态；两线程同时取消/完成同一任务；清理与执行交叉。

## 6. 覆盖追踪表

> 状态：`已覆盖`=存在可运行用例；`待补`=本设计新增用例尚未编写；`部分`=有单点用例但缺组合。

| 节点 | 现有覆盖 | 用例 |
|---|---|---|
| MD-01/02/03 | 已覆盖 | `tests/test_domain.py::test_task_lifecycle` |
| MD-04 | 已覆盖 | `tests/test_domain.py::test_failed_task_is_terminal` |
| MD-05/06 | 已覆盖 | `tests/test_cancellation.py::test_cancel_marks_pending_task_only_once`、`test_cancel_is_noop_for_terminal_task` |
| MD-07 | 已覆盖 | `tests/test_mfq_md.py::test_md07_interrupt_marks_running_failed_and_fails_active_stages` |
| MD-08/09 | 已覆盖 | `tests/test_resume.py::test_requeue_resets_failed_task_to_pending`、`test_requeue_rejects_non_failed_states` |
| MD-10 | 已覆盖 | `tests/test_mfq_md.py::test_md10_expire_result_keeps_updated_at_for_retention` |
| MD-11 | 已覆盖 | `tests/test_mfq_md.py::test_md11_*`（fail/interrupt/expire 三类终态矩阵） |
| MD-12 | 已覆盖 | `tests/test_cancellation.py::test_conversion_skips_runner_when_cancelled` |
| MD-13 | 已覆盖 | `tests/test_cas_resilience.py::test_cas_conflict_replays_completed_result` |
| MD-删除 | 已覆盖 | `tests/test_deletion.py` 全组：终态校验、blob 回收、整批原子性、路由接线 |
| MD-扫描件DOCX | 已覆盖 | `tests/test_scanned_docx.py`：有文本层走 pdf2docx、扫描件回退可编辑 OCR、无回退报错 |
| FI-01 | 已覆盖 | `tests/test_mfq_fi.py::test_fi01_empty_result_is_removed_and_task_failed` |
| FI-02 | 已覆盖 | `tests/test_mfq_fi.py::test_fi02_archive_dedupes_duplicate_result_names`、`tests/test_observability_final.py::test_archive_response_streams_and_closes_stream` |
| MD-图片导出 | 已覆盖 | `tests/test_converters.py::test_pdf_to_png_and_tiff`、`test_pdf_single_page_png_returns_png`、`test_pdf_all_pages_to_png_zip`、`test_runner_renames_multi_page_png_result_to_zip` |
| MD-页面操作 | 已覆盖 | `tests/test_pdf_operations.py`：页码（含位置校验）、旋转（含非法角度）、裁剪、水印（含中文）、去水印（含多词与缺参）、页面删除/提取/重排（含全删拒绝与重排非全排列） |
| MD-安全操作 | 已覆盖 | `tests/test_pdf_security.py`：加解密往返与错密码、密文底层删除、表单填写与字段提示、精细压缩、缺参校验 |
| MD-扩展操作 | 已覆盖 | `tests/test_pdf_extras.py`：Markdown 结构、比较（相同/差异/单文件）、增强（含非法阈值）、PDF/A 缺依赖提示 |
| MD-扫描件PPT | 已覆盖 | `tests/test_pdf_pptx.py`：文本层按坐标还原、扫描件 OCR 回退、无回退报错 |
| MD-自动脱敏 | 已覆盖 | `tests/test_smart_redact.py`：身份证 MOD 11-2、银行卡 Luhn、类型过滤、误报防护（订单号）、底层删除 |
| MD-质量评分 | 已覆盖 | `tests/test_quality_report.py`：同文件满分、丢字降召回、缺页/空页标记、参数校验 |
| MD-字段抽取 | 已覆盖 | `tests/test_extraction.py`：发票/合同/简历模板全字段、部分命中 missing、模板不匹配、扫描件提示 |
| MD-发票台账 | 已覆盖 | `tests/test_invoice_ledger.py`：多发票汇总、SUM 公式、未识别 sheet、公式注入防护、金额解析 |
| MD-分类归档 | 已覆盖 | `tests/test_classify_archive.py`：三类识别、阈值调节、扫描件标记、同名去重、清单 JSON |
| QC-栏级阅读顺序 | 已覆盖 | `tests/test_reading_order.py`：双栏重排、标题/页脚跨栏定位、单栏退化、PDF→MD 集成 |
| MD-页面管理 | 已覆盖 | `tests/test_pdf_operations.py`：页码表达式、删除/提取/重排、全删拒绝、重排非全排列；`tests/test_page_ops_p1.py`：插空白页、清理空白页（含全空白拒绝）、N-up 2/4/6/9、海报打印瓦片与重叠、自动纠偏（倾斜扫描页转正/直页保持文本层）、书签编辑与页码越界校验 |
| QC-CLI | 已覆盖 | `tests/test_cli.py`：info/convert/ops/batch 四命令、退出码语义、模板校验、单文件失败隔离、损坏文件兜底 |
| FI-批量模板 | 已覆盖 | `tests/test_cli.py::test_batch_*`：规则套用到多文件、含逗号参数值、部分失败继续、多输入操作禁止 |
| MD-操作注册完整性 | 已覆盖 | `tests/test_p0_operations.py::test_operation_capabilities_are_listed`（数量与集合断言） |
| MD-操作任务 | 已覆盖 | `tests/test_operation_tasks.py`：提交即返回任务、结果名取 `capability.result_name`、取消/失败收敛与结果回收、续传要求全部输入、删除回收全部输入、`operation` 字段持久化、`POST /api/operations` HTTP 端到端 |
| MD-进程资源 | 已覆盖 | `tests/test_process_resources.py`：懒加载缓存 / 并发单飞 / 不可用记忆 / 异常不记忆、槽按名复用、宿主池懒创建与替换关闭、`close()` 释放池与会话、进程单例与重置、`office_host.shared_pool()` 归属 |
| FI-03 | 已覆盖 | `tests/test_mfq_fi.py::test_fi03_recovery_does_not_revive_terminal_tasks`、`test_fi03_recovery_clears_stale_cancel_marker` |
| FI-04 | 已覆盖 | `tests/test_mfq_fi.py::test_fi04_protected_blobs_cover_nonterminal_tasks`、`test_fi04_purge_skips_tasks_updated_after_snapshot` |
| FI-05 | 已覆盖 | `tests/test_endpoint_deps.py::test_runtime_engine_reflects_factory_output` |
| FI-06 | 已覆盖 | `tests/test_executor_shutdown_lifecycle.py::test_close_keeps_lock_when_background_is_still_running` |
| FI-07 | 已覆盖 | `tests/test_auth.py`、`tests/test_endpoint_deps.py` |
| QC-01 | 已覆盖 | `tests/test_auth.py`、`tests/test_mfq_qc.py::test_qc01_*`（SSRF 私有地址、magic number、路径穿越） |
| QC-02 | 已覆盖 | `tests/test_cas_resilience.py`、`tests/test_concurrent_transitions.py` |
| QC-03 | 已覆盖 | `tests/test_reliability.py`、`tests/test_executor_shutdown_lifecycle.py` |
| QC-04 | 已覆盖 | `tests/test_p0_limits.py`、`tests/test_terminal_and_limits.py` |
| QC-05 | 已覆盖 | `tests/test_metrics.py`、`tests/test_observability.py` |
| QC-06 | 已覆盖 | `tests/test_docs_consistency.py`：能力计数、API/环境变量文档、打包说明、安装版移除与下线功能残留 |
| FI-08 | 已覆盖 | `tests/test_deletion.py::test_delete_rejects_running_task_without_side_effects`、`test_delete_batch_deduplicates_ids`、`test_deletion.py::test_delete_routes_delegate_to_use_case` |
| MD-14 | 已覆盖 | `tests/test_mfq_borders.py::test_md14_transparent_shapes_ignored_and_dark_fill_line_kept` |
| MD-15 | 已覆盖 | `tests/test_mfq_borders.py::test_md15_wide_gap_dotted_with_color_width_survives_both_routes`；`tests/test_pdf_table_rules.py::test_dash_style_maps_pdf_dash_pattern_to_word_border` |
| MD-16 | 已覆盖 | `tests/test_mfq_borders.py::test_md16_table_rules_restores_edges_and_open_bottom_as_nil`；`tests/test_pdf_table_rules.py::test_table_rules_post_pass_merges_phantom_line_rows_and_restores_dotted`、`test_admission_ticket_notes_area_has_no_extra_lines_and_dotted_border` |
| MD-17 | 已覆盖 | `tests/test_mfq_borders.py::test_md17_fixed_layout_keeps_vector_borders_as_background`；`tests/test_pdf_fixed_layout.py::test_fixed_layout_renders_vector_art_background` |
| MD-18 | 已覆盖（保守行为） | `tests/test_mfq_borders.py::test_md18_blank_row_table_is_conservatively_skipped`；台账 §7.7 |
| FI-09 | 已覆盖 | `tests/test_mfq_borders.py::test_fi09_two_tables_keep_independent_source_line_cursors` |
| QC-07 | 已覆盖 | `tests/test_mfq_borders.py::test_qc07_table_rules_second_run_is_idempotent` |
| MD-19 | 已覆盖 | `tests/test_mfq_platform.py::test_md19_format_aliases_and_all_conversion_keys_guard_missing_source`；`tests/test_corrupt_inputs.py` |
| MD-20 | 已覆盖 | `tests/test_mfq_platform.py::test_md20_capability_catalog_is_complete_and_well_formed`；`tests/test_docs_consistency.py` |
| MD-21 | 已覆盖 | `tests/test_mfq_platform.py::test_md21_operation_admission_matrix_covers_every_operation`；`tests/test_p0_operations.py`；`tests/test_operation_params_validation.py` |
| MD-22 | 已覆盖 | `tests/test_ocr_pipeline_resume.py`；`tests/test_ocr_pipeline_concurrency.py`；`tests/test_scanned_table.py` |
| MD-23 | 已覆盖 | `tests/test_converters.py::test_runner_renames_multi_page_png_result_to_zip`；`tests/test_conversion_edge_cases.py` |
| MD-24 | 已覆盖 | `tests/test_sqlite_tasks.py`；`tests/test_archive_limits.py`；`tests/test_reliability.py` |
| MD-25 | 已覆盖 | `tests/test_cli.py` |
| FI-10 | 已覆盖 | `tests/test_mfq_platform.py::test_fi10_http_catalog_matches_operation_and_conversion_registries` |
| FI-11 | 已覆盖 | `tests/test_e2e_playwright.py::test_all_capabilities_and_operation_forms_exposed`；`tests/test_operation_fields_shared.py` |
| FI-12 | 已覆盖 | `tests/test_e2e_playwright.py::test_conversion_journey_tab_isolation_and_download`、`test_operation_journey_tab_isolation_and_download` |
| QC-08 | 已覆盖 | `tests/test_mfq_platform.py::test_qc08_test_design_references_exist_and_every_node_is_traced` |
| QC-09 | 已覆盖 | `tests/test_mfq_platform.py::test_qc09_test_design_lists_every_live_capability` |
| 前端-目标格式过滤 | 已覆盖 | `tests/test_frontend_render.py`：真实渲染后读取目标下拉选项与说明区字段 |
| 前端-任务列表 | 已覆盖 | `tests/test_frontend_render.py`：真实 DOM 上每页 5 条分页、批量选中只勾终态任务、批量条计数 |
| 前端-能力中心 | 已覆盖 | `tests/test_frontend_render.py`：分组与芯片渲染、不可用项虚线样式、多列网格、搜索过滤与空状态 |
| 前端-轮询退避 | 已覆盖 | `tests/test_frontend_render.py`：退避序列 `[800, 1600, 3200, 6400, 8000, 8000]` 与 8 次上限 |

## 7. 用例命名规范

新增用例统一放在 `tests/test_mfq_*.py`，函数名携带设计节点编号：

```
test_md_<节点号>_<场景>_<期望>
test_fi_<节点号>_<交互>_<期望>
test_qc_<节点号>_<属性>_<期望>
```

这样每行测试都能反向追到本设计文档的节点，覆盖完整性可审计。

## 附录 A 全量能力清单

> 本清单由当前注册表导出；`tests/test_mfq_platform.py::test_qc09_test_design_lists_every_live_capability` 校验每一项能力都出现在文档中。

### A.1 格式转换（177 条）

| 源格式 | 数量 | 目标能力 |
|---|---:|---|
| avif | 9 | `avif->bmp` / `avif->gif` / `avif->heic` / `avif->ico` / `avif->jpg` / `avif->pdf` / `avif->png` / `avif->tiff` / `avif->webp` |
| bmp | 10 | `bmp->avif` / `bmp->gif` / `bmp->heic` / `bmp->ico` / `bmp->jpg` / `bmp->pdf` / `bmp->png` / `bmp->tiff` / `bmp->webp` / `bmp->xlsx` |
| cbz | 1 | `cbz->pdf` |
| csv | 2 | `csv->json` / `csv->xlsx` |
| doc | 1 | `doc->pdf` |
| docx | 6 | `docx->html` / `docx->jpg` / `docx->md` / `docx->pdf` / `docx->png` / `docx->txt` |
| eml | 3 | `eml->html` / `eml->md` / `eml->txt` |
| epub | 3 | `epub->html` / `epub->md` / `epub->txt` |
| gif | 9 | `gif->avif` / `gif->bmp` / `gif->heic` / `gif->ico` / `gif->jpg` / `gif->pdf` / `gif->png` / `gif->tiff` / `gif->webp` |
| heic | 10 | `heic->avif` / `heic->bmp` / `heic->gif` / `heic->ico` / `heic->jpg` / `heic->pdf` / `heic->png` / `heic->tiff` / `heic->webp` / `heic->xlsx` |
| html | 2 | `html->pdf` / `html->txt` |
| ico | 8 | `ico->avif` / `ico->bmp` / `ico->gif` / `ico->heic` / `ico->jpg` / `ico->png` / `ico->tiff` / `ico->webp` |
| jpg | 10 | `jpg->avif` / `jpg->bmp` / `jpg->gif` / `jpg->heic` / `jpg->ico` / `jpg->pdf` / `jpg->png` / `jpg->tiff` / `jpg->webp` / `jpg->xlsx` |
| json | 4 | `json->csv` / `json->tsv` / `json->xlsx` / `json->yaml` |
| md | 6 | `md->docx` / `md->html` / `md->json` / `md->latex` / `md->pdf` / `md->txt` |
| odp | 1 | `odp->pptx` |
| ods | 2 | `ods->csv` / `ods->xlsx` |
| odt | 1 | `odt->pdf` |
| pdf | 12 | `pdf->docx` / `pdf->html` / `pdf->jp2` / `pdf->jpg` / `pdf->md` / `pdf->png` / `pdf->pptx` / `pdf->rtf` / `pdf->tiff` / `pdf->txt` / `pdf->xlsx` / `pdf->xml` |
| png | 10 | `png->avif` / `png->bmp` / `png->gif` / `png->heic` / `png->ico` / `png->jpg` / `png->pdf` / `png->tiff` / `png->webp` / `png->xlsx` |
| ppt | 3 | `ppt->jpg` / `ppt->pdf` / `ppt->png` |
| pptx | 3 | `pptx->jpg` / `pptx->pdf` / `pptx->png` |
| psd | 10 | `psd->avif` / `psd->bmp` / `psd->gif` / `psd->heic` / `psd->ico` / `psd->jpg` / `psd->pdf` / `psd->png` / `psd->tiff` / `psd->webp` |
| raw | 10 | `raw->avif` / `raw->bmp` / `raw->gif` / `raw->heic` / `raw->ico` / `raw->jpg` / `raw->pdf` / `raw->png` / `raw->tiff` / `raw->webp` |
| rtf | 1 | `rtf->pdf` |
| tiff | 10 | `tiff->avif` / `tiff->bmp` / `tiff->gif` / `tiff->heic` / `tiff->ico` / `tiff->jpg` / `tiff->pdf` / `tiff->png` / `tiff->webp` / `tiff->xlsx` |
| tsv | 2 | `tsv->json` / `tsv->xlsx` |
| txt | 2 | `txt->docx` / `txt->pdf` |
| webp | 10 | `webp->avif` / `webp->bmp` / `webp->gif` / `webp->heic` / `webp->ico` / `webp->jpg` / `webp->pdf` / `webp->png` / `webp->tiff` / `webp->xlsx` |
| xls | 3 | `xls->jpg` / `xls->pdf` / `xls->png` |
| xlsx | 8 | `xlsx->csv` / `xlsx->html` / `xlsx->jpg` / `xlsx->json` / `xlsx->pdf` / `xlsx->png` / `xlsx->tsv` / `xlsx->xml` |
| xml | 2 | `xml->json` / `xml->yaml` |
| yaml | 3 | `yaml->csv` / `yaml->json` / `yaml->xlsx` |

### A.2 文档操作（24 项）

- `add_page_numbers`
- `add_watermark`
- `classify_archive`
- `content_cleanup`
- `crop_pdf`
- `extract_fields`
- `fill_pdf_form`
- `image_collage`
- `images_to_pdf`
- `invoice_ledger`
- `manage_pages`
- `merge_documents`
- `merge_documents_images`
- `merge_presentation`
- `merge_word`
- `pdf_annotations`
- `pdf_compare`
- `pdf_edit_content`
- `pdf_edit_text`
- `pdf_optimize`
- `pdf_outline`
- `pdf_password`
- `rotate_pdf`
- `split_pdf`

### A.3 OCR（1 项）

- `ocr`
