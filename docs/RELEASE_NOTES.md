# Release Notes

本文件汇总对外发布说明；逐提交明细见 [CHANGELOG.md](../CHANGELOG.md)，精度与外部对照数据见
[BENCHMARK.md](BENCHMARK.md) 与 [COMPETITIVE_BENCHMARK.md](COMPETITIVE_BENCHMARK.md)。

## v1.5.0（2026-12-22）

### 亮点

- **202 项能力**：177 条格式转换（33 源格式 → 24 目标格式）+ 24 项文档操作 + 1 项 OCR/版面分析，
  统一 `high` / `lossless` / `best_effort` 保真标签与运行时依赖探测。
- **外部商业基准补齐**：新增本机 Adobe Acrobat 26.1 桌面版 PDF→Word 同条件对照（7 份公开样本
  页段切片、双方 DOCX 经同一 Office/WPS COM 回导 PDF 评分），并新增 Acrobat COM 导出适配器
  `tools/acrobat_export.py`；结果与结构取舍见下方对照表。
- **统一开发验证入口**：`py -3.12 -m tools.dev`（`quick` / `full` / `fix`）统一静态检查、契约守卫、
  关联测试与 CI 全量门禁，`.githooks/pre-commit` 与 CI 复用同一入口；入口只做检查，不自动提交推送。
- **可靠性与安全**：上传请求体 ASGI 分块计数限额（超限 413）、操作参数提交前静态校验（400 不落盘）、
  任务条件删除与续传 CAS 互斥、OCR 流水线失败可续传、`X-Request-ID` 格式校验、
  CSV/TSV/Excel 公式注入防护、EPUB→HTML 去脚本/事件属性/危险链接。
- **Markdown / DOCX 细节**：`Markdown → HTML` 补齐 GFM 任务列表（☑/☐，DOCX/LaTeX 同步）与 21 项对照集；内置 `DOCX → PDF` 支持显式分页符（仅正文 run，忽略文本框内分页符与 `pageBreakBefore=0`）。
- **核心转换保真增强**：
  - Markdown → Word / HTML / PDF / JSON / LaTeX：统一 AST；补齐 Setext 标题、嵌套与混合列表、
    删除线、表格与单元格行内样式、链接/图片 `title`、硬换行、行内与块级 OMML、本地图片 data URI。
  - PDF → PPT：源页尺寸、逐行可编辑文本框保留字号/颜色/字体/粗斜体、图片与矢量作为无字背景保留。
  - PDF → HTML / XML / Markdown：内嵌图片（含 SMask 合成）以 data URI 自包含输出，文本/表格/图片按阅读顺序编排。
  - DOCX → Markdown / HTML：保留超链接文字与内嵌图片；内置 DOCX → PDF 兜底保留图片与列表标记。
  - ODP → PPTX、ODT → PDF：按源页尺寸并保留包内图片。
  - PDF → 纯文本：块级空间阅读顺序重排，双栏乱序内容流输出标题→左栏→右栏并保留行边界。
- **前端深浅色主题**：语义颜色变量 + 顶栏切换、首屏前应用防闪烁、本地持久化并默认跟随系统。

### 外部对照实测（本机可复现）

运行 `py -3.12 -m tools.competitive_benchmark --write` 生成
[COMPETITIVE_BENCHMARK.md](COMPETITIVE_BENCHMARK.md)：

| 维度 | 对照对象 | 结果 |
|---|---|---|
| Markdown → HTML（21 项 CommonMark/GFM/扩展与安全特性） | `markdown-it-py 4.3.0` | **21/21 vs 17/21**（CommonMark 基础与尖括号自动链接持平；GFM 裸 URL 自动链接、任务列表、行内公式、原始 HTML 防 XSS 转义领先）；约 52 KB 文档 29 ms vs 34 ms |
| PDF → 纯文本（3 组样本） | Xpdf `pdftotext 4.06` | 字符顺序 3/3 一致；行边界保持 3/3 vs 1/3 |
| 中文扫描页 OCR（9 组劣化条件） | Microsoft Windows OCR（zh-Hans-CN） | 平均行 CER 0.09% vs 2.21%；行匹配率 100% vs 93.33%（Windows OCR 延迟更低） |
| Word → PDF 内置兜底（4 份证件/公告/图文表） | 本机 WPS / Office COM | 平均文本召回 99.76%（最低 99.44%）；平均 154 ms vs 2738 ms；公告/图文表页数一致，证件式样版式简化 |
| PDF → Word（7 份公开样本页段切片） | 本机 Adobe Acrobat 26.1.21367.0（COM `SaveAs`） | 字符召回 **100% vs 99.61%**；保序 3-gram **99.76% vs 96.73%**；行位置分/严格对齐 **0.9861/0.9891 vs 0.8494/0.7398**；平均耗时 **4.61 s vs 4.83 s**；convert_tool 版式保真占优，Acrobat 段落/标题/表格结构更丰富（详见报告第 5 节） |

公开语料基线：111 份公开 PDF 保真与双模式版式实测、36 份主基线 flow 行位置 **0.9800** / 严格对齐
**0.9794**、fixed **0.9806 / 0.9813**、页匹配 **1.0000**；扫描表格单元格 CER ≤0.5%、F1 0.9667；
公式可评估可编辑率 96.87%（数学论文 98.58%）。

### 已知边界

- PDF → Word 纯流式复杂版面长尾按 [CONVERGENCE_LEDGER.md](CONVERGENCE_LEDGER.md) 保守保留固定版式/原图，
  不再逐样本追加启发式。
- Office → PDF / 图片高保真依赖本机 WPS / Microsoft Office / LibreOffice，缺失时明确提示；
  DOCX/ODT 保留内置排版兜底。
- OCR 以中文/英文印刷体为主；复杂手写、极端弯曲/印章遮挡继续保守提示。
- Acrobat 对照仅覆盖本机默认「转换为 Word」设置下的 PDF→Word（不同版本/导出偏好会影响结构与版式分）；
  ABBYY FineReader 仍未做同条件实测，PDF→Excel / PDF→PPT 商业对照待后续稳定扩展。
- 明确不做：安装器、代码签名、JPEG XL、CMYK 印刷链路、HDR、云上传。
