# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 风格，版本号按 [语义化版本](https://semver.org/lang/zh-CN/) 维护。详细精度与对照数据见 [docs/BENCHMARK.md](docs/BENCHMARK.md) 与 [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md)。

## [Unreleased]

### Added

- 新增 P2-03 伪 GT 审计与 GT v2 草案（方案 A）：对差异最大的 15 份切片及 0 表/乱码样本看图核对源页，区分 GT 漏表、图内文字误入、待 OCR 重评与真实产品缺陷；`docs/baselines/20270101_p203_gt_v2_draft.json` 与 `20270101_p203_gt_v2_metrics.json` 记录草案与投影指标（第三轮补审后 v2 口径表格单元格 F1 0.9374，仍低于 0.95），审计台账见 `docs/baselines/20270101_p203_gt_v2_audit.md`；旧 GT 与正式指标未改，草案待用户抽查约 10% 后再决定是否冻结。
- 新增可重排 Word 渲染器（P2-01 进行中，`document_ir/render/docx_reflow.py`）与真实 docx 结构评测 `tools/eval_docx_reflow.py`：168 份有 GT 页切片全部生成成功，对照 P1-07 基线 7/8 项达标（段落边界 F1 0.9182 低于防回退下限 0.9198，其余 7 项达标）；接入 P2-03 页面级无框线/三线表发现（`document_ir/page_tables.py` + SLANet+，排除 FIGURE 图内标签与双栏同高正文栏、过滤多色窄条矢量柱状图/条形图）、拆分三线表压行表体后，表格单元格 F1 0.5597→0.7990（精确率 0.6927 / 召回率 0.9437，CER 0.2533），表格检出率 100%（83/83 GT 含表切片），字符召回 95.81%，报告见 `docs/baselines/20261231_p201_reflow_eval.md`，失败台账见 `docs/baselines/20261231_p203_table_ledger.md`。 P2-04 页眉页脚/图注/脚注：页眉页脚渲染前按跨页频次（≥3 页且 ≥60%）复核并排除逐页变化数字文本，首页缺失时写 `titlePg` 不同首页，未通过复核的孤立页底行按普通正文保留；题注按“图/Figure”“表/Table”前缀限定只配图片或表格；脚注匹配同页正文上标 run 后写 Word 原生 `word/footnotes.xml`（全量 9 份 15 条）。`tools/audit_p204_notes.py` 自动核对 p204d：页眉页脚 35 条/233 页次命中 231 处（99.1%），相邻题注 201 对正确 195 对（97.0%），另有 111 条独立题注；全量 168/168 成功，列表 F1 0.3528、段落 F1 0.9182、字符召回 95.79%、表格 F1 0.7990 不变；台账 `docs/baselines/20270101_p204_audit.{json,md}`（规则化自动核对，非人工逐条看图签核）。
- P2-05 自动兜底改为可重排/混合渲染（按区域降级）：页数/版面质量守护与单页高密度多栏路线优先用 `document_ir` 生成可重排/混合 Word，不再整份落版为文本框，>200 页或渲染失败才退回固定版式，显式 `fixed` 保持固定版式严格页数对齐；`docx_structure.classify` 修正近全文本框产物被误报 `mixed` 的口径（文本框段落占比 ≥95% 或正文段为 0 记 `fixed`）。`docx_reflow` 新增 `mixed=True`/`needs_mixed_layout`：按源页分节保持页面尺寸与边距，图片/展示公式/SEAL/UNDETERMINED 等区域用 `wp:anchor` 相对页面坐标浮动定位（公式写 OMML/文本局部文本框，背景图 `behindDoc`），无表页装饰矢量复用 `pdf_fixed_layout.render_vector_graphics` 整页背景，有表页按 SEAL/FIGURE 裁剪矢量，纯图形未定区域/无块 FIGURE/缺失位图用 `render_page_region` 裁剪原图浮动兜底；纯文本/仅水平分隔线文档仍连续流。`tests/test_p205_mixed_render.py` 4 项通过。新增 `tools/audit_p205_mixed.py`/`audit_p205_worker.py` 审计 69 份测试文件并复测 26 份自动兜底受影响样本：67/67 成功项形态一致，整份文本框 1/69（≥800 页固定版式），形态分布 reflow 40 / mixed 26 / fixed 1，结果见 `docs/baselines/20270101_p205_audit.{json,md}`。
- 扩展 Playwright 真实服务端到端测试：覆盖全部 202 项能力的前端展示与 24 项操作表单渲染契约、24 项文档操作逐项提交并用独立语义校验器验证输出、图片导出参数、批量打包下载和异常校验提示，防止前端主链路与能力口径回归漏测。
- 按 MFQ 补充 PDF→Word 框线与表格保真测试设计（`docs/TEST_DESIGN.md` §2.4/§3/§4）与 `tests/test_mfq_borders.py` 7 项用例：覆盖透明路径、宽间距点线、四边显隐/`nil`、固定版式背景、空行保守跳过、多表游标隔离与后处理幂等。
- 补齐全工程 MFQ 测试设计与可追溯性：`docs/TEST_DESIGN.md` 增加 10 个子系统边界、平台横切节点 MD-19..25 / FI-10..12 / QC-08..09 与 202 项能力附录 A；新增 `tests/test_mfq_platform.py` 6 项用例，校验格式别名与全量转换键源文件守卫、202 项能力目录、24 项操作准入、HTTP/注册表同源以及设计引用真实性。
- 新增 Word 产物结构评测 `tools/eval_docx_structure.py`：统计 PDF→Word 产物中的正文段落、文本框、表格、标题样式、列表与公式，计算「可编辑块占比」（不在文本框内的文字段落占全部文字段落的比例）；基线写入 `docs/baselines/docx_structure.json`，公开看板新增「Word 产物结构」一节，基准门禁同步报告数值（暂未设阈值）。

### Changed

- 扫描件识别提速（P2-07）：Windows 且 onnxruntime 带 `DmlExecutionProvider` 时 RapidOCR 检测/方向分类/识别自动启用 DirectML（`CONVERT_OCR_DISABLE_DML=1` 强制 CPU，无 DirectML 或初始化失败自动回退）；扫描件转 Word 改按页流式处理与 4 路页面流水线（OCR 推理串行，渲染/框线扫描/表结构重建与 OCR 重叠，按源页顺序写 Word）；倾斜页优先旋转框建表、字数不降时摆正重认，扫描线结果按图像缓存，仅占 ≤1 个文本块的假网格不再整页重认，超宽拼图（>4096px）跳过逐格重认。`超大pdf-229页.pdf` 全量 229 页实测 827.44 s（13 分 47 秒，原历史基线 51 分 43 秒，验收线 900 s）；15 页切片 DirectML 与 CPU 产物 `word/document.xml` 一致，全量各优化阶段产物 `document.xml` 一致；基准见 `docs/baselines/20270101_p207_scan_speed.md`，新增 `tests/test_p207_scan_speed.py` 6 项。
- 公式识别提速（P2-06）：保真链公式 OCR pass 先走文本层确定性转换（OMML 往返签名完全一致才采用，命中时不渲染裁剪图、不加载模型）；进程内 pix2tex 改为轻量 `Pix2TexEngine`（绕开 `pix2tex.cli` 重型导入），新增按行/裁剪图哈希的有界结果缓存与按源文本长度限制解码步数的 `decode_cap()`，自动兜底的混合/可重排产物以 `allow_model=False` 补回确定性 OMML。`arxiv_cs_ai_01.pdf` 第 4–6 页显式 FLOW 完整保真链由 31.83s 降到 6.65s（`formula_ocr` 29.84s→0.28s），切片公式可编辑率 0.3043→0.9130（可评估 21/21）；基准见 `docs/baselines/20270101_p206_formula_perf.md`。
- PDF→Word 页数守护改为在版面修复之后判定：初稿页数不一致时，先运行除公式识别外的全部保真步骤，再核验页数与版面；达标才做公式识别，识别改变了分页就退回识别前的可编辑稿。此前只看初稿页数，修复后能达标的可编辑稿会被整份换成文本框。
- 精简 `CHANGELOG.md`，仅保留各版本面向用户的增改修与质量结论。
- 重写 `CONTRIBUTING.md`：补齐环境搭建、`tools.dev` 验证入口、分层约定、扩展路径、测试基准、文档同步与发布流程。
- 移除内部过程记录 `todolist.md`、`todolist-修改.md`、`问题整改-1220.md`，并加入 `.gitignore`；历史记录保留在 `docs/archive/`。

### Fixed

- 过滤连续色阶热力图假表（P2-03）：`page_tables.is_chart_like_table` 对超过 80 文字单元的大矩阵仍保守放行，但填充色数 ≥16 且窄矩形占比达标的连续色阶热力图判为图内假表；新增 `test_dense_continuous_colormap_heatmap_is_chart_not_table` 与 `test_dense_discrete_shaded_table_is_not_chart`，`tests/test_p203_page_tables.py` 37 项通过。
- 修复可重排 Word 渲染器两类通用崩溃：PyMuPDF 在少数表格上产出相互重叠的合并矩形导致 python-docx `InvalidSpanError`（`table_grid` 按锚点收缩至最大无冲突矩形，并补齐 `header.external` 表头与 `None` 续格跨度）；文本层含 XML 非法控制字符导致写 docx 抛 `ValueError`（渲染时统一清洗），全量 168 份切片 0 失败。
- 修复列表/段落通用误切：参考文献作者续行（如 `Z. Hatfield-Dodds, D. Hernandez`）不再被识别为字母编号列表项；同左缘或带标记行的字体切换不再拆段，等宽字体代码/JSON 块内硬换行保留同一段；OCR 页表格文字改由版面 OCR 行重建，不再回填可能乱码的 PyMuPDF 文本层。全量 docx 结构评测列表 F1 0.3421→0.3517、段落 F1 0.9074→0.9200。
- 修复显式选择「可编辑」（`layout=flow`）转 Word 时仍被页数守护替换为文本框的问题：现在与 README 的约定一致，页数不一致也保留可编辑结果（页数可能多于源文件），也不为核验页数启动 Office；单页高密度多栏文档目前无法正确重排，仍按保留原版式落版。
- 修复文档操作发散测试发现的问题：`pdf_edit_content` 的换图/贴图/签名动作因准入白名单只允许 PDF，导致正常图片素材无法通过 HTTP/CLI 提交，现支持按输入槽位配置第 2 个文件为图片格式；损坏 PDF 的文档操作统一返回含原文件名的业务错误，不再泄漏 `FileDataError` 与内部存储路径；页面提取保留用户输入顺序（`3,1` 不再变成 `1,3`）；批注清单、比较/质量报告、发票台账、分类归档、混合合并书签与错误提示使用上传原文件名，不再暴露内部 blob 哈希名；无缓存值的 XLSX 公式回退为公式文本而非静默变空；ICO 多尺寸模式对小于 16px 的合法图片按原尺寸写出，不再误报损坏。
- 修复文档操作参数边界导致 HTTP 500：`page=inf/1e309`、`toc` 中 `page=1e309` 等非有限数值统一返回 400，并拒绝 `page=1.9` 静默截断及 `rect` 中的 `NaN/Infinity`。
- 修复损坏 PDF 调用 `/api/ocr/analyze` 返回 500：PyMuPDF 打开失败转为可读的 400 格式错误，并释放 Windows 下失败打开残留的文件句柄，避免上传临时文件删除失败。
- 修复结构化数据转换边界：非 UTF-8 的 CSV/JSON/XML 统一返回业务错误，GBK 等声明编码的 XML 按声明解析；CSV 重复表头与超表头列改为明确报错，不再静默丢列。
- 修复 PDF 转 Word 框线提取的两个通用边界：透明度为 0 的描边/填充不再被当成可见框线，宽间距点线（如 `[0 2.25]`、`[0.5 3]`）按 dash 实线段长度正确判为 `dotted` 而不是 `dashed`。
- 修复 PDF 转 Word 表格框线失真：源 PDF 的点线/虚线不再一律变成实线，源页不存在的内部横线及视觉行网格不再被补出；表单/坐标引擎从 `Rule` 保留源线型，并将无框线的单栏连续文本行合并为一个逻辑单元格；流式 pdf2docx 引擎新增 `table_rules` 保真 pass，按源 PDF 矢量框线还原边框显隐与线型，并合并无横线拆行。
- 修复任务结果下载无扩展名导致文件打开乱码：下载响应统一输出 `filename*`，前端同时兼容 `filename` 与 `filename*`，并回退任务结果名与目标格式扩展名。
- 修复文档操作任务混入格式转换列表：任务列表按当前页签隔离展示，格式转换与文档操作页签分别统计运行中任务徽标。

## [1.5.0] - 2026-12-22

### Added

- **Adobe Acrobat 外部对照**：新增 `tools/acrobat_export.py` 与 PDF→Word 对照基准；7 份公开样本上字符召回 100% vs 99.61%、行位置/严格对齐 0.9861/0.9891 vs 0.8494/0.7398。
- **统一开发验证入口**：新增 `tools.dev`（`quick` / `full` / `fix`），pre-commit 与 CI 复用同一入口。
- **OCR 可选速度模式**：新增 `CONVERT_OCR_BACKEND`（默认仍为精度优先的 RapidOCR）。
- **格式转换增强**：ODT→PDF、ODP→PPTX 保留源页尺寸与内嵌图片；EPUB→Markdown/HTML 保留图片与安全链接并净化 HTML；DOCX→Markdown/HTML 保留超链接与图片；PDF→HTML/XML/Markdown 输出内嵌图片并按阅读顺序编排；PDF→PPT 保留页面尺寸、可编辑文本框与背景图；Markdown→Word 支持真实表格、代码块、引用、超链接与 OMML 公式。
- **内置转换兜底**：DOCX→PDF 保留图片、列表标记、文本框、页眉页脚与分页符；Markdown/HTML/TXT→PDF 支持表格样式、图片与可点击外链。
- **前端深浅色主题**：语义颜色变量、顶栏切换、首屏防闪烁与本地持久化。
- **公开基准扩至 111 份**：新增 `tools/benchmark_gate.py` 提交门禁，覆盖版式、公式与表格阈值。

### Changed

- **可靠性 / 安全加固**：上传请求体分块计数限额（413）、操作参数提交前校验（400 不落盘）、任务条件删除与续传 CAS 互斥、OCR 流水线失败可续传、CSV/TSV/Excel 公式注入防护、路径与临时目录清理。
- **PDF→Word 质量门与页数守护**：质量门与计页共用一次 Office 渲染；流式版式低分时自动回退固定版式。
- **文档操作后台任务化**：`/api/operations` 改为提交任务并支持取消、续传与历史；入口拦截加密 PDF 并提示先解密；批量任务改为按任务占用并发槽位。
- **性能与资源**：源 PDF 单次打开缓存、进程级共享资源统一到 `ProcessResources`、Office 宿主池拆分活跃并发与空闲缓存、页数守护分段统计、默认单文件上传限额提高到 200 MB。
- **工程结构**：`web/app.js` 按视图拆分为多个静态脚本；DOCX 保真与流式版式大模块按职责拆分；默认部署补齐来源校验、metrics 鉴权与外部端点 SSRF 防护。

### Fixed

- 修复流式 PDF→Word 版面错位、页末空白页与专利段号/表格识别问题。
- 修复固定版式公式识别、中英混排字距、多级表头重复与行内公式排版问题。
- 修复扫描件表格 OCR 重建、框线浅灰阈值、表格小字放大、透视与弯曲矫正问题；修复扫描件框线表短横分隔线被误并成跨行单元格、Word 表格列宽/行高比例失真与数字区间倒读问题。
- 修复扫描件 OCR 小表被拉满版心导致行高溢出页数暴涨、随后被页数守护覆盖成整页图片的问题（评审表 18 页输出由 0 字/19 张整页图恢复为 4237 字/18 张可编辑表格/0 图片；超大扫描件前 3 页样本由整页图恢复为可编辑文本）。
- 修复固定版式（保留原版式）因 PyMuPDF 浮点 DPI 参数抛错被静默吞掉、矢量表格框线背景图完全丢失的问题（准考证 fixed 输出补回 36 条框线、背景图 1 张）。
- 修复「清除内容（去水印）」无法识别单页扫描件上透明叠图文字水印的问题（手写扫描件留空或填「张卫龙test」均失败；现可自动移除且保持底纹连续，不误删不透明 logo 与彩色印章）。
- 修复 Markdown 列表续行、PDF 预处理与表单图片临时目录残留等边界问题。

### Quality

- 全量测试 **1922 passed, 2 skipped**；基线：flow 行位置/严格对齐 0.9800/0.9794，fixed 0.9806/0.9813，页匹配 1.0000。
- 表格单元格 CER 0.49%，公式保守可编辑率 88.12%；ruff / format / mypy 与基准门禁全部通过。

## [1.4.0] - 2026-12-18

### Added

- **OpenDocument 支持**：ODS → XLSX/CSV、ODP → PPTX；保留多工作表、类型、合并单元格与可编辑文本。
- **中文行内公式**：固定版式与流式正文按汉字/全角标点边界拆分行内 OMML。
- **长任务实时取消**：进度回调检查取消，OCR 与 PDF 分块支持页级/子进程级中止。
- **拍照件矫正**：新增透视矫正；OCR 支持逐页流式渲染，表格小字自适应放大，低清浅框线表格恢复，遮挡/水印提示与 Tesseract 语言包探测。
- **发布与看板**：新增绿色版 exe 端到端门禁、公开精度看板与版本历史快照；能力矩阵 202 项（33 源格式 → 24 目标格式）。

### Changed

- 页数守护先恢复公式 OMML 再统一核验；超长与图册/矢量密集文档提前走固定版式，显著降低耗时。

### Fixed

- 修复中文混合字号基线导致的流式拆行、页末空白页、多图组合图与共享图注归位、中文叙述中行内公式丢失等问题。

### Quality

- 全量测试 **1564 passed**；可编辑 PDF→Word 版面 0.9580/0.9306，字符召回 0.9995/0.9996，扫描表格单元格 F1 0.9607–0.9627。
- 绿色免安装版约 332.9 MB（onedir，未内置 Office，未签名）。

[1.5.0]: https://github.com/daduwang138/convert_document_type/releases/tag/v1.5.0
[1.4.0]: https://github.com/daduwang138/convert_document_type/releases/tag/v1.4.0
