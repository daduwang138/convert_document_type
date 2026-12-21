# 外部竞品对照基准

> 自动生成：`py -3.12 -m tools.competitive_benchmark --write`
> 结果 JSON：`docs/baselines/competitive_benchmark.json`；运行日期：2026-12-21
> 环境：Windows-11-10.0.26300-SP0 · Python 3.12.10 · PyMuPDF 1.28.2

本报告只使用**本机真实运行**的外部参考实现做同题对照，不引用二手宣传数据：

- Markdown 渲染对照：`markdown-it-py 4.3.0`
- PDF 文本提取对照：`pdftotext version 4.06 [www.xpdfreader.com]`
- 中文 OCR 对照：`Microsoft Windows OCR（zh-Hans-CN）`

## 1. Markdown → HTML

统一输入集 16 项 CommonMark / GFM 结构特性：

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

- 汇总：convert_tool **16 / 16**；外部实现 **16 / 16**
- 扩展能力（不属于 CommonMark 基础集）：行内公式识别 = True；原始 HTML 标签转义（防 XSS）= True
- 吞吐（约 51.6 KB Markdown）：convert_tool 21.96 ms；外部实现 98.33 ms

## 2. PDF → 纯文本（阅读顺序与行边界）

| 样本 | 指标 | convert_tool | pdftotext |
|---|---|---|---|
| 单栏中英混排 | 行边界保持 | 一致 | 不一致（2 行） |
| 单栏中英混排 | 字符顺序一致 | 是 | 是 |
| 单栏中英混排 | 耗时 | 24.18 ms | 27.05 ms |
| 双栏乱序内容流 | 行边界保持 | 一致 | 不一致（3 行） |
| 双栏乱序内容流 | 字符顺序一致 | 是 | 是 |
| 双栏乱序内容流 | 耗时 | 1.89 ms | 25.0 ms |
| 多页文档 | 行边界保持 | 一致 | 一致 |
| 多页文档 | 字符顺序一致 | 是 | 是 |
| 多页文档 | 耗时 | 1.9 ms | 24.27 ms |

## 3. 中文扫描页 OCR（RapidOCR vs Windows 内置 OCR）

三份公开 PDF 各取 1 页正文（200 dpi），覆盖 clean-200 / jpeg-50 / rotate-0.7 三种劣化条件；按行匹配计算 CER（越低越好）与行匹配率（越高越好）。

| 引擎 | 平均行 CER | 平均行匹配率 | 平均耗时 |
|---|---|---|---|
| convert_tool RapidOCR | 0.09% | 100.00% | 2.933333 s/页 |
| Microsoft Windows OCR | 2.21% | 93.33% | 0.126667 s/页 |

逐页明细见 `docs/baselines/competitive_benchmark.json`（共 9 组）。Windows OCR 延迟更低，但中文行 CER 明显更高；RapidOCR 以每页数秒的代价换取更低错误率。

## 4. 口径与边界

- 以上对照覆盖可在当前离线环境真实调用的三类外部实现；未安装的商业工具（Adobe Acrobat、ABBYY FineReader、WPS PDF 转换组件）不引用其营销数字。
- 其余核心能力（PDF→Word 版式、PDF→Excel 表格、图片互转等）的公开语料实测见 `docs/BENCHMARK.md` 与 `docs/baselines/README.md`；内部基准门禁见 `tools/benchmark_gate.py`。
- 行边界保持按**非空白字符行序列**严格比较；字符顺序一致按去空白字符序列比较，避免空白/分页符差异干扰。
- 本报告是**可复现对照**而非绝对排名：对手版本、样本与条件均在 JSON 中记录，换机器/版本后可直接重跑。
