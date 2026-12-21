# 外部竞品对照基准

> 自动生成：`py -3.12 -m tools.competitive_benchmark --write`
> 结果 JSON：`docs/baselines/competitive_benchmark.json`；运行日期：2026-12-21
> 环境：Windows-11-10.0.26300-SP0 · Python 3.12.10 · PyMuPDF 1.28.2

本报告只使用**本机真实运行**的外部参考实现做同题对照，不引用二手宣传数据：

- Markdown 渲染对照：`markdown-it-py 4.3.0`
- PDF 文本提取对照：`pdftotext version 4.06 [www.xpdfreader.com]`
- 中文 OCR 对照：`Microsoft Windows OCR（zh-Hans-CN）`
- Word → PDF 内置兜底对照：`Excel（Excel.Application） / PowerPoint（PowerPoint.Application） / Word（Word.Application）`

## 1. Markdown → HTML

统一输入集 21 项 CommonMark / GFM / 扩展与安全特性：

| 特性 | convert_tool | 外部实现 |
|---|---|---|
| ATX 标题 | 通过 | 通过 |
| Setext 标题 | 通过 | 通过 |
| 引用块 | 通过 | 通过 |
| 无序列表 | 通过 | 通过 |
| 有序列表起始页 | 通过 | 通过 |
| 嵌套列表 | 通过 | 通过 |
| 表格（列对齐） | 通过 | 通过 |
| 围栏代码块（语言与转义） | 通过 | 通过 |
| 行内强调/代码 | 通过 | 通过 |
| 删除线 | 通过 | 通过 |
| 链接与 title | 通过 | 通过 |
| 图片与 title | 通过 | 通过 |
| 分隔线 | 通过 | 通过 |
| 硬换行 | 通过 | 通过 |
| HTML 转义 | 通过 | 通过 |
| 危险链接不生成 href | 通过 | 通过 |
| 尖括号自动链接 | 通过 | 通过 |
| GFM 裸 URL 自动链接 | 通过 | 失败 |
| 任务列表（GFM 扩展） | 通过 | 失败 |
| 行内公式（扩展） | 通过 | 失败 |
| 原始 HTML 活动内容转义（安全） | 通过 | 失败 |

- 汇总：convert_tool **21 / 21**；外部实现 **17 / 21**
- 扩展能力（不属于 CommonMark 基础集）：行内公式识别 = True；原始 HTML 标签转义（防 XSS）= True
- 吞吐（约 51.6 KB Markdown）：convert_tool 23.51 ms；外部实现 31.44 ms

## 2. PDF → 纯文本（阅读顺序与行边界）

| 样本 | 指标 | convert_tool | pdftotext |
|---|---|---|---|
| 单栏中英混排 | 行边界保持 | 一致 | 不一致（2 行） |
| 单栏中英混排 | 字符顺序一致 | 是 | 是 |
| 单栏中英混排 | 耗时 | 26.02 ms | 31.57 ms |
| 双栏乱序内容流 | 行边界保持 | 一致 | 不一致（3 行） |
| 双栏乱序内容流 | 字符顺序一致 | 是 | 是 |
| 双栏乱序内容流 | 耗时 | 1.86 ms | 23.01 ms |
| 多页文档 | 行边界保持 | 一致 | 一致 |
| 多页文档 | 字符顺序一致 | 是 | 是 |
| 多页文档 | 耗时 | 1.58 ms | 25.17 ms |

## 3. 中文扫描页 OCR（RapidOCR vs Windows 内置 OCR）

三份公开 PDF 各取 1 页正文（200 dpi），覆盖 clean-200 / jpeg-50 / rotate-0.7 三种劣化条件；按行匹配计算 CER（越低越好）与行匹配率（越高越好）。

| 引擎 | 平均行 CER | 平均行匹配率 | 平均耗时 |
|---|---|---|---|
| convert_tool RapidOCR | 0.09% | 100.00% | 2.614444 s/页 |
| Microsoft Windows OCR | 2.21% | 93.33% | 0.104444 s/页 |

逐页明细见 `docs/baselines/competitive_benchmark.json`（共 9 组）。Windows OCR 延迟更低，但中文行 CER 明显更高；默认精度优先使用 RapidOCR，需要速度优先时可设置 `CONVERT_OCR_BACKEND=windows` 切换（延迟约 0.1 s/页，精度回落到此行）。

## 4. Word → PDF 内置兜底 vs WPS / Office COM

生产链路检测到 WPS / Microsoft Office 时直接调用其 COM 导出（输出与套件一致）；本节衡量的是未安装办公套件时的内置兜底：对照本机商业办公套件的 PDF 导出，比较字符多重集召回（去空白后按字符计数交集 / 对手字符数）与耗时。内置兜底以简化版式换取文本完整与快速可用。

对手：`Excel（Excel.Application） / PowerPoint（PowerPoint.Application） / Word（Word.Application）`；样本 4 份。

| 文档 | 页数（内置 / 套件） | 文本召回 | 耗时（内置 / 套件） |
|---|---|---|---|
| 格式-公开-网约车驾驶员证式样.docx | 2 / 3 | 99.59% | 267.8 ms / 3718.7 ms |
| 格式-公开-网约车运输证式样.docx | 2 / 3 | 99.44% | 177.0 ms / 2052.7 ms |
| 格式-公开-莆田仲裁公告附件.docx | 2 / 2 | 100.00% | 93.0 ms / 1949.5 ms |
| 格式-合成-图文表格.docx | 1 / 2 | 100.00% | 69.4 ms / 2130.5 ms |

汇总：平均文本召回 **99.76%**（最低 99.44%），平均耗时 151.8 ms vs 2462.85 ms；内置兜底以简化版式换取文本完整与快速可用。

## 5. 口径与边界

- 以上对照覆盖本机可真实调用的四类外部实现（`markdown-it-py`、Xpdf `pdftotext`、Microsoft Windows OCR、WPS / Office COM）；Acrobat / ABBYY 等未安装工具的公开资料口径不一，不做未经同条件实测的对比。
- 其余核心能力（PDF→Word 版式、PDF→Excel 表格、图片互转等）的公开语料实测见 `docs/BENCHMARK.md` 与 `docs/baselines/README.md`；内部基准门禁见 `tools/benchmark_gate.py`。
- 行边界保持按**非空白字符行序列**严格比较；字符顺序一致按去空白字符序列比较，避免空白/分页符差异干扰。
- 本报告是**可复现对照**而非绝对排名：对手版本、样本与条件均在 JSON 中记录，换机器/版本后可直接重跑。
