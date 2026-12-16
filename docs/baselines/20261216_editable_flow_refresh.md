# 2026-12-16 可编辑 PDF→Word 基准刷新（第四十五轮）

> 代码基线：Office 依赖提示收口前的 `main`（`6032c4a`），随后仅修改提示文案与测试，不改变 PDF→Word 转换算法。样本位于本地 `tests/测试文件/`（gitignore，不分发）；公开样本来自既有 `fetch_public_corpus.py` 语料。

## 1. 所有者专利样本

命令：

```powershell
$env:PYTHONNOUSERSITE="0"; $env:PYTHONPATH="E:\zwl\convert"
py -3.12 -m tools.eval_fidelity_baseline --only "<本地专利样本关键词>" `
  --output storage/patent_fidelity.json --markdown storage/patent_fidelity.md
py -3.12 -m tools.eval_layout_iou --only "<本地专利样本关键词>" `
  --layout flow --max-pages 30 `
  --output storage/patent_flow_layout.json --markdown storage/patent_flow_layout.md
```

| 指标 | 结果 |
|---|---:|
| 源页 / Word 导出 PDF 页 | **16 / 16** |
| 字符召回 | **0.9954** |
| 正文召回 | **0.9954** |
| 顺序 3-gram | **0.9759** |
| 行位置分（flow 坐标参考） | 0.6154 |
| 严格行对齐（flow 坐标参考） | 0.3362 |
| 文本块召回 | 0.6891 |
| 阅读顺序 Kendall τ | 1.000 |
| 页匹配率 | 1.000 |
| 转换耗时 | 约 12.1 s（版面往返评测）/ 3.05 s（文本保真） |

结论：上一轮“表格内段落漏索引导致重复补段”和“多图被搬到第一页导致 16→23 页”的回归在当前样本上未复现；文字层召回和阅读顺序高，但可编辑 flow 模式的段落、表格、图片锚点与分页坐标仍有明显偏差。

## 2. 公开论文/报告样本（18 份）

命令：

```powershell
py -3.12 -m tools.eval_layout_iou --only "公开-" --layout flow `
  --max-pages 15 --limit 18 `
  --output storage/public_flow_layout.json --markdown storage/public_flow_layout.md
```

> 2026-12-16 刷新：评测器 `--max-pages` 已改为转换前物理截断，下表为同页输入下的可复现结果（原表是「评分前 15 页、转换整份全文」的旧口径，页数一列不再用于判断膨胀）。

汇总：

| 指标 | 均值 |
|---|---:|
| 行位置分 | **0.3087** |
| 严格对齐率 | **0.0238** |
| 块 IoU | 0.4584 |
| 块召回 | 0.3673 |
| 阅读顺序 Kendall τ | **0.9665** |
| 页匹配率 | **1.0000** |

最差/典型类别：

- 双栏 arXiv 论文：阅读顺序大多仍在 0.92–1.00，但公式、矩阵、行内符号和插图被 pdf2docx 判为 overlap 后丢弃或碎行，块召回显著偏低。
- 统计公报/图表密集页：坐标和块召回低，主要受图表、数据标签、重叠文本和 flow 重排影响。
- 2 份样本（`arxiv_cs_ai_01`、`arxiv_cs_cl_01`）在 pdf2docx 表格解析出 `IndexError: list index out of range`，触发「逐页转换修复」兜底后成功；该兜底有效但会重复日志栈，后续可收窄到具体页并去掉噪声。

## 3. 指标解释与下一步

1. **flow 可编辑模式不能把严格坐标对齐作为唯一主指标**：重排后行坐标天然变化；应同时验收字符/正文召回、阅读顺序、页序、页数守恒、表格结构、标题层级、图片/图注/脚注归属和 Word 可编辑性。
2. 专利样本优先补“表格内段落、跨页表、图注/脚注、图片锚点”的结构回归；公开论文优先补公式/矩阵 overlap 保留与双栏块归类。
3. 表格 CER/F1 与 911 页性能在本轮另行刷新；结果追加到本文件或 `docs/baselines/table_cer.md`、`perf.md`。
4. 同页范围口径已修复；图注/脚注由 `tools/eval_small_text.py` 覆盖，公式保留率/可编辑率由新增 `tools/eval_formula_retention.py` 覆盖（结果见 `docs/baselines/formula_retention.md`），不再只用坐标分判断 flow 模式。

## 4. 表格 OCR 冒烟复核

默认 `eval_table_cer --only 公开-` 会优先选中 arXiv 论文，这些页面没有规则表格，CER/F1 不能代表表格链路。改用既有表格样本关键词并放大翻页范围：

```powershell
py -3.12 -m tools.eval_table_cer --only "云计算白皮书2024" `
  --docs 1 --pages 2 --scan 120 --conditions clean-200 `
  --output storage/table_cer_smoke.json --markdown storage/table_cer_smoke.md
```

| 条件 | 页数 | 单元格 CER | 单元格准确率 | F1 | 结构一致率 |
|---|---:|---:|---:|---:|---:|
| clean-200 | 2 | **0.14%** | 99.86% | 0.9302 | **100%** |

完整三劣化条件基线仍以 `table_cer.md` 的 5 份文档 / 10 页为准（CER 0.45%–0.49%，F1 0.9607–0.9627）。

## 5. 本轮发现并修复的结构问题

- **公式 pass 顺序错误**：`formula` 原在 `text_rescue` 之前执行；被 pdf2docx 判为 overlap 丢弃的公式行即使后续被文字兜底补回，也不会再转 OMML。已将公式 pass 移到文字兜底之后，并新增 pass 顺序测试。
- **表格内公式遗漏**：`restore_formulas()` 原来只遍历 `document.paragraphs`，不遍历表格单元格；已改为遍历正文和嵌套表格的全部 `w:p`，并新增表格公式 OMML 回归测试。
- **表注被续写进单元格**：文字兜底原来只保留文本，无法区分“单元格内折行”和“表后小字注释”；现在保留源行字号/坐标，对末行末格后满足明显小字+纵向间隔或“注/Source”标记的缺失行，改为插入到表格之后并恢复字号。同字号普通单元格续行仍留在格内。新增 2 条单元回归；合成“图—图注—数据表—表注”探针的 body 顺序为图片表、图注、数据表、表注。
- **坐标/表单引擎长表漏标表头**：`table_header` pass 原来只对 pdf2docx 引擎开放；合成 3 页 42 行规则长表被拆成两张续表后，手动执行可分别标记表头，但真实转换链跳过。该 pass 只做幂等的 Word 行属性标记，已改为对两个引擎开放，并新增架构契约测试；探针转换结果为两张表首行均带 `w:tblHeader`。
- **评测器转换范围与评分范围不一致**：`eval_layout_iou --max-pages` 原来只在提取源文本时截断，转换器和 Office 回导仍处理全文。新增 `clip_pdf_pages()` 在转换前生成前 N 页临时 PDF，并记录 `original_pages`；新增截断单测。3 份样本、前 3 页冒烟中，两份 arXiv 的目标页从全文口径 72/59 页修正为同页输入下的 7/6 页，耗时从 31.2/25.6 s 降到 4.9/4.0 s；该小样本均值为行位置分 0.3126、严格对齐 0.0163、块召回 0.2623、τ=0.9877、页匹配 1.00，只作口径验证，不替代 18 份全量基线。
- **新增公式保留率专项指标**：`tools/eval_formula_retention.py` 按“数学字体占比 ≥ 35% 或 `looks_like_formula` 命中 + 签名 ≥ 4 字符”取候选公式行，分别统计字符 bigram 覆盖率 ≥ 0.7 的保留率与 OMML 可编辑率，并新增 5 条单测。5 份 arXiv 数学论文全文 2534 条公式行：保留率 **1.0000**、可编辑率 **0.6275**（未转 OMML 的多是无显式数学符号的纯代数式）。结果落盘 `docs/baselines/formula_retention.md/.json`。

表注修复后复跑所有者专利样本：16/16 页、字符召回 0.9954、顺序 3-gram 0.9759、行位置分 0.6154、严格对齐 0.3362、块召回 0.6891、τ=1.000、页匹配率 1.000，与上一轮持平；全量 **1405 passed / 2 skipped**（253.64 s）。表头引擎范围修复后全量 **1406 passed / 2 skipped**（269.51 s）；评测截断修复后全量 **1407 passed / 2 skipped**（272.72 s）。

## 6. 大文件性能

911 页全量样本（默认 100 页/块、进程池并发）实测：

| 样本 | 页数 | 耗时 | 折算 | DOCX 大小 |
|---|---:|---:|---:|---:|
| `AI系统：原理与架构--911页.pdf` | 911 | **228.54 s** | 25.09 s/100 页 | **180.18 MB** |

说明：

- 100 页折算仍在 30 s 目标线内，但全量绝对耗时约 3.8 分钟，且产物很大；日志显示大量公式/矢量符号被 pdf2docx 判为 overlap，后续文字兜底、公式 OMML、字体和图片处理会放大尾延迟。
- 本次运行与基准分析、OCR 冒烟并行准备过，数值只作当前本机回归锚，不能替代独占 CPU 的多次中位数基准。
- 直接用临时 Python 脚本调用分块进程池时必须有 `if __name__ == "__main__"` 保护，否则 Windows spawn 会在子进程导入脚本时递归启动失败（正式服务入口已有保护）。
- P1-5 需继续做分块后保真 pass 的重复扫描/大图片资源压缩/内存峰值治理，并在独占机器上取 3 次中位数。
