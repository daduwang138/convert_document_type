# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 风格，版本号按 [语义化版本](https://semver.org/lang/zh-CN/) 维护。详细精度与对照数据见 [docs/BENCHMARK.md](docs/BENCHMARK.md) 与 [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md)。

## [Unreleased]

### Changed

- 精简 `CHANGELOG.md`，仅保留各版本面向用户的增改修与质量结论。
- 重写 `CONTRIBUTING.md`：补齐环境搭建、`tools.dev` 验证入口、分层约定、扩展路径、测试基准、文档同步与发布流程。
- 移除内部过程记录 `todolist.md`、`todolist-修改.md`、`问题整改-1220.md`，并加入 `.gitignore`；历史记录保留在 `docs/archive/`。

### Fixed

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