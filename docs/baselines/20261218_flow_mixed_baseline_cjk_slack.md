# 流式中文专利段号同行与 CJK 行宽余量修复

日期：2026-12-18

## 背景

奖项专利真实样本（16 页、12241 个实义字符）在分节空白衬底治理后，pdf2docx 原始 flow 初稿可回到 16 页，但保真链最后一个 `flow_lines` pass 会把它膨胀到 24 页。页数守护仍按“页数不一致优先保留原版式”的口径回退固定版式；本轮继续定位纯流式根因，目标是缩小显式 flow 模式与源版式的差距。

诊断脚本（本机留档，不入库）：

- `storage/diag/measure_awards_widths.py`：统计源 PDF 行宽补偿，321 个长行均未触发 ±0.2em 判错阈值，排除整体字体宽度补偿失效。
- `storage/diag/test_snap_awards.py`：从 `storage/diag/exp_norm.docx` 仅执行 `flow_lines`，用本机 Office 排版计数。
- `storage/diag/awards_group.pdf`、`awards_slack.pdf`：逐页坐标与渲染图对比。

## 根因

### 1. 混合字号同行片段基线差超过固定阈值

专利段号为 10.5pt，正文为 12pt。PyMuPDF 抽取到的同一视觉行基线例如：

- `[0001]`：origin y = 139.7；
- 正文首行：origin y = 141.0。

旧逻辑只允许 `0.8pt` 基线差，因此段号和正文被拆成两个源行。Word 重写时在二者之间插入强制换行，形成“段号独占一行、正文另起一行”。该样本有大量 `[0001]`–`[0099]` 编号段，逐段多占行后显著推高页数。

### 2. 中文密排行的负右余量不足

中文行在目标字体替换/字宽舍入后可能比 PyMuPDF 量出的源行宽数 pt。旧逻辑统一给约 `0.8em` 负右缩进；专利正文接近满行时，最后一个汉字或标点仍会在强制源换行之前被 Word 自然折到下一行，形成孤儿字行。

## 修改

`convert_tool/infrastructure/converters/fidelity/flow_lines.py`：

1. 源行合并保留旧的 `0.8pt` 严格阈值；仅当中文相邻片段存在至少 `0.4pt` 字号差、水平相邻（间距约 `-2pt` 到 `max(18pt, 3em)`）且基线差不超过 `max(1.4pt, 0.14em)` 时，才按混合字号同行合并。英文数学公式的分式/上下标碎片和远距离左右栏/页眉片段不借放宽阈值合并。
2. 重写段落缩进时统计组内 CJK/全角标点占比；CJK 占比 ≥50% 的行使用约 `1.4em` 负右余量，西文行为避免长 token 过度伸入右边距，仍维持 `0.8em`。

## 实测结果

同一 `exp_norm.docx` 检查点，仅运行 `flow_lines` 并通过本机 Office 计数：

| 版本 | flow 后排版页数 |
|---|---:|
| 修改前 | 24 |
| 混合字号同行合并 | 20 |
| 再增加 CJK 行宽余量 | **17** |

逐页文本坐标显示，`[0001]` 等段号已回到正文同一行，多个自然折行孤儿被消除。当前仍有 1 页临界漂移（第 5 页密集混合中英文/长 token 段落仍多出少量行），因此自动模式的页数守护仍会回退固定版式；本轮不改变“页数不一致不硬保留低质量 flow 稿”的产品口径。

## 测试

- 新增 `test_source_pages_merges_adjacent_mixed_size_label_and_body`：覆盖混合字号、水平相邻段号正文合并，以及远距离左右片段不误合并。
- 更新通用中文单栏缩进断言：10.5pt 中文行右余量为 `-294` twips（1.4em）。
- `tests/test_fidelity_flow_lines.py`：**29 passed**。
- 全量：`pytest --ignore=tests/test_frontend_render.py -q` → **1564 passed in 354.72s**。
- `ruff check`、`ruff format --check`、`mypy convert_tool`（172 files）通过。

## 提交后公开回归与合并范围收敛

提交 `a43f199` 后，用同一公开语料执行前 40 页评测：36 份样本中 31 份可评测、5 份扫描件跳过，页匹配率仍为 **1.0000**，平均行位置分 **0.9561**、严格对齐 **0.9340**、阅读顺序 τ **0.9921**、块 IoU **0.7962**、块召回 **0.9055**。该口径的最终产物大多由页数守护回退为固定版式，因此行位置分主要反映守护后的落版质量，不能等同于纯 flow 可编辑稿质量。

与 `docs/baselines/layout_iou_flow.json` 中 2026-12-17 汇总（0.9551 / 0.9290、块 IoU 0.8100、块召回 0.9473）相比，行位置/严格对齐略升，但块指标下降。为排查是否由混合基线放宽误伤英文公式碎片，追加两个收敛条件：

1. 相邻片段至少一侧包含 CJK 或全角标点；
2. 两侧最大字号差至少 `0.4pt`。

收敛后奖项专利从 `exp_norm.docx` 单跑 `flow_lines` 仍为 **17 页**，中文段号同行收益保留。对 `公开-arxiv_math_ap_01.pdf` 前 40 页单样本复测，当前工作树与临时 detached `276d981` 页数守护提交均得到相同结果：块 IoU **0.5701**、块召回 **0.6813**、行位置 **0.9401**、严格对齐 **0.8860**、τ **0.9651**、页匹配 **1.0000**。因此旧汇总中的较高块指标不能归因于本次中文规则；在当前 Office/评测环境下，旧提交单样本也未复现旧 JSON 的块指标，后续若刷新公开看板需整组重跑并记录环境差异，不能只替换单个样本。

收敛后验证：

- `tests/test_fidelity_flow_lines.py`：**29 passed**；新增英文相邻公式碎片不借中文规则合并的反例。
- `tests/test_fidelity_flow_lines.py + tests/test_docs_consistency.py`：**35 passed**。
- 全量 `pytest --ignore=tests/test_frontend_render.py -q`：**1564 passed in 348.31s**。
- `ruff check`、`ruff format --check`、`mypy convert_tool`（172 files）通过。

## 追加负实验

针对中英/数字边界可能由 Word `autoSpaceDE` / `autoSpaceDN` 自动加空隙的假设，曾在 `_rewrite_paragraph()` 生成的锁行段落中显式写入 `w:autoSpaceDE=0`、`w:autoSpaceDN=0`。同一 `exp_norm.docx` 检查点仅执行 `flow_lines` 后仍为 **17 页**，未消除剩余漂移，因此代码已撤回，不把无收益的 OOXML 差异带入产物。

## 未做

- 未把 17 页 flow 稿作为自动模式默认产物；页数仍未达到源 16 页，固定版式回退继续保证页数与视觉位置。
- 未接入 VLM/DocLayout 等外部模型；本轮是可复现的本地几何规则修复。
- 奖项专利中的长英文标识符、表格化两栏信息块和段前距累计仍有长尾，后续可继续按页坐标细分。
- 公开块指标的历史环境差异未在本轮完全定位；不把存储目录中的单次评测 JSON 覆盖为正式看板基线。
