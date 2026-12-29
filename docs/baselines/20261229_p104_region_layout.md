# P1-04 版面区域划分与阅读顺序评测基线（2026-12-29）

## 1. 结论与验收状态

| 验收项 | 目标 | 实测结果 | 是否达标 |
| --- | --- | --- | --- |
| 阅读顺序 Kendall τ（`tools/eval_regions.py`） | ≥ 0.985 | 均值 **0.9989**，最低 **0.9875**（11 个用例：合成 4 + 真实 7） | **达标**（均值与最低值均 ≥0.985） |
| 300 个区域类型与位置准确率 | ≥ 0.90（`both_accuracy`） | 第 2 轮（当前冻结版）：类型 **0.8567**（257/300），位置 **0.8533**（256/300），双达标 **0.79**（237/300，`pass_90=False`） | **未达标**（距 90% 差 33 个区域） |
| 对照：第 1 轮版本 | ≥ 0.90 | 类型 **0.75**（225/300），位置 **0.7233**（217/300），双达标 **0.6367**（191/300，`pass_90=False`） | 未达标 |

重要边界声明：

1. **核对主体为 AI 逐张看图核对，不是用户本人亲核。** 全部 62 张第 2 轮叠加图（覆盖抽样 300 个区域）与第 1 轮 62 张叠加图均由 AI 阅读页面原图与彩色框叠加图后给出 `true_type` / `position_ok`（部分附 `true_box` 由脚本统一算 IoU）。为方便用户复核，落盘了逐区域明细 `20261229_p104_labels.json`（含预测框 `box`、`true_box`、`iou`、备注 `note`）与一键重算脚本入口。若用户复核对部分条目改判，可用同一条 `--score` 命令重新计分。
2. **本轮遵循「不做无泛化的反复微调」约定，在通用根因修复两轮后冻结主链路启发式。** 剩余未达标项已按「真实产品缺陷 / UND 兜底口径边界 / 源 PDF 文字层异常」三分类落入固定失败台账 `20261229_p104_failure_ledger.json`（63 条），供后续 P3-01 版面模型或专项离线结构方案对照验证，不再继续靠单点正则/启发式追分。
3. **能力隔离：** P1-04 仅作为 `document_ir` 内部库能力提供（`segment_page` / `extract_page_layout` / `build_document_layout` / `order_boxes` 等），供后续 P1-05 段落合并等模块调用，**尚未接入任何现有转换路由**，现有 PDF→Word 输出、能力计数（202 = 177 转换 + 24 操作 + 1 OCR）与前端 `?v=` 均不变。

## 2. 样本与抽样口径

- **页面来源**（`tools/eval_regions.py` 的 `collect_pages()`）：`GLM_问题梳理_1228.md` 涉及的 **14 份切片 PDF**（复杂公式、双栏 arXiv、医院表单/电子病历 WS/T、云计算白皮书、全国数据资源目录、公共云位图表格与隐藏文字层、可信数据空间、数字中国、行动计划、无人机论文）全部取全部切片页；再加上**审计样本目录中的 PDF 按文件名排序等距抽 14 份、每份取前 2 页**。合计 **68 页**，其中直接走文本层 **52 页**、走 RapidOCR **16 页**（含手机拍照、扫描件、无文本层页）。
- **区域规模与栏数分布**：全池共 **782 个区域**，类型分布为 `body 466, title 79, footer 56, formula 40, list 32, header 31, caption 22, undetermined 19, figure 18, table 17, seal 2`；页面最大栏数分布 `{1: 58, 2: 9, 5: 1}`。
- **抽样规则**：`sample_regions(..., count=300, seed=20261228)`。稀有非正文类型每类先保底抽取最多 18 个以保证覆盖，其余名额按固定随机种子从全池均匀补齐；同种子、同页面输入下抽样完全确定。本次抽样类型分布：`body 107, title 27, formula 24, footer 23, header 22, list 22, caption 20, figure 18, undetermined 18, table 17, seal 2`（全池无 `handwriting` 区域，故抽样中该项为 0）。
- **识别入口**：OCR 页默认使用 RapidOCR；复现时可用 `--ocr-cache` 指定磁盘缓存文件加速（缓存仅缓存 OCR 引擎原始行输出，不缓存 `segment_page` 结果，规则改动后重跑仍使用新代码）。

## 3. 计分口径（严格一致，两轮不变）

- `type_ok`：预测区域 `RegionType.value` 与看图判定的 `true_type` 完全一致。真值按语义归属判定，例如：
  - 表内单元格碎片/参数表字段 → `table`；图内坐标轴标签或水印 logo 字母 → `figure`；
  - 目录条目行及目录序号、页码碎片 → `list`（页底真正的页码与表外「注：」脚注 → `footer`）；
  - 公式独立行碎片、公式编号 `(n)`、分式上下部分 → `formula`；正文行内短分式/下标所在的完整正文行 → `body`；
  - `（一）` 独占一行的小节标题 → `title`；定理中的 `(i)` 条件列举行与时政早报「序号+标题+正文」新闻条目块 → `list`；
  - 竖排 arXiv 水印或窄竖边注 → `undetermined`；作者/落款/表单标签行 → `body`；封面刊眉占位文字 → `header`。
- `position_ok`：优先使用核对时给出的 `true_box`，由 `save_labels` 辅助脚本统一按 **IoU ≥ 0.5** 计算；未给 `true_box` 时给出显式布尔值，判据为：完整连续视觉行块、完整单行目录行或干净的完整多行目录组为 `True`；横向/纵向切行碎片、跨栏或跨列混入、正文框吞入独立标题/公式行、与其他区域框重叠切行、目录页码脱离标题单列窄条为 `False`（与 IoU≥0.5 的整体一致性判据一致）。未给 `true_box` 的条目不会二次由 IoU 重算，明细中如实记录布尔值来源备注。
- `both_ok` 要求同一区域 `type_ok` 与 `position_ok` 同时为真；`pass_90` 用未四舍五入比值 `both_ok / n >= 0.90` 判定。`score_labels` 严格校验 `labels` 覆盖全部抽样 `audit_id`，缺项抛 `ValueError`。

## 4. 两轮结果与逐类对照

下表逐类计数直接取自 `20261229_p104_round1_score.json` 与 `20261229_p104_score.json`（两轮的 300 抽样都来自各自全池、同种子抽取，但因划分结果变化，抽中区域并不完全相同）：

| 类型 | 第 1 轮 total | 第 1 轮 type_ok / pos_ok | 第 2 轮 total | 第 2 轮 type_ok / pos_ok | 第 2 轮类型准确率 | 第 2 轮位置准确率 |
| --- | --- | --- | --- | --- | --- | --- |
| body | 107 | 57 / 63 | 107 | 82 / 85 | 76.6% | 79.4% |
| title | 25 | 22 / 22 | 27 | 22 / 25 | 81.5% | 92.6% |
| formula | 24 | 24 / 13 | 24 | 22 / 20 | 91.7% | 83.3% |
| footer | 25 | 21 / 22 | 23 | 23 / 20 | 100% | 87.0% |
| header | 22 | 21 / 21 | 22 | 22 / 21 | 100% | 95.5% |
| list | 22 | 16 / 13 | 22 | 21 / 21 | 95.5% | 95.5% |
| caption | 19 | 19 / 19 | 20 | 20 / 20 | 100% | 100% |
| figure | 20 | 19 / 18 | 18 | 18 / 17 | 100% | 94.4% |
| undetermined | 18 | 8 / 8 | 18 | 8 / 8 | 44.4% | 44.4% |
| table | 16 | 16 / 16 | 17 | 17 / 17 | 100% | 100% |
| seal | 2 | 2 / 2 | 2 | 2 / 2 | 100% | 100% |
| **合计** | **300** | **225 / 217** | **300** | **257 / 256** | **0.8567（第 1 轮 0.75）** | **0.8533（第 1 轮 0.7233）** |

- **双达标（both_accuracy）变化**：0.6367（191/300）→ **0.79（237/300）**，提升 46 个区域（+15.33 个百分点）。
- **客观看退步项**：`formula` 的 `type_ok` 由 24/24 变为 22/24（有含行内数学表达式的完整正文行被判成 `formula`，见 audit_id 51、94），不过公式框位置准确率从 13/24 提升至 20/24，双达标仍净增 5 条。第 1 轮与第 2 轮抽样构成有重叠但非完全相同，逐类数值差异含抽样变化成分，不作严格的逐区域配对消融解释。

### 第 2 轮确认见效的通用修复（非逐文件特判）

- **无空格节标题与括号小节标题**：`5文档头规范`、`3 Model` 等数字后直接跟中文的节标题正确判 `title`（`_NUM_SUBSECTION_RE` 限制为 `\d{1,2}(?![.．、])` 后接汉字，避免 `5k ADM` 图表刻度误命中）；`（一）`~`（九）` 独占行小节标题判 `title` 且框准。
- **节号小数防误伤**：`_CN_SECTION_RE` 将小数段约束为 `\d{1,2}(?!\d)`，避免新闻里 `4.183 舰舰名为...` 被截成 `4.18` 节标题。
- **页眉页脚防吞正文与小节标题**：页底完整句（以 `。` 结尾）和 `3.1 WORLD-MODEL GENERATION...` 这类小字号节标题不再被页底 FOOTER 规则吞掉。
- **图注与表题覆盖**：`Table 1: Model architecture.`（带冒号）与 WS/T 病历规范的 `表 1 (续)` / `表3 (续)`（表题字号上限放宽至正文 1.35 倍内）均判为 `caption`，抽样中 caption 达 **20/20 类型与位置全对**。
- **公式编号与主体合并**：econ p6/p7 的公式 `(3)(5)(7)(2)` 与 `(8)(9)(10)(11)` 主体及编号整行合并为准确 `formula` 框。
- **目录行装配**：全国数据资源报告 p6/p7 目录行（含右端页码）装配为完整 `list` 单行（抽中 13 条中 12 条双达标）。
- **位图表格识别**：公共云 p12 位图表 1 判为 `table` 且框准（table 总体 **17/17** 双达标）。

## 5. 未达标分解与固定失败台账（第 2 轮 63 条）

63 条未双达标区域的构成：

- **仅类型判错（位置已达标）**：19 条
- **仅位置不达标（类型判对）**：20 条
- **类型与位置均未达标**：24 条

按既定原则分三类归档（完整逐条记录见 `20261229_p104_failure_ledger.json`）：

| 一级类别 | 数量 | 主要失败模式（条数） | 后续处置方向 |
| --- | --- | --- | --- |
| 真实产品缺陷 `product_defect` | 51 | 正文框吞入公式/切行/重叠 `body_overlap_or_line_cut`(11)；目录条目缺序号/页码残块 `toc_row_text_missing_pagenum`(9)；标题漏判为正文 `title_missed_as_body`(7)；公式碎片判正文 `formula_piece_as_body`(4)；logo/水印字母判标题 `logo_or_watermark_as_title`(3)；公式编号或右半段未合并 `formula_fragment_or_tag_split`(3)；其余页眉线外页码、行内公式误判、落款/副标题合并等(14) | 属可复现的几何与规则短板；其中跨行公式并回、重叠正文框消解、目录整行闭合优先级最高。建议交由 P1-05 段落合并与 P3-01 版面模型阶段一并验证，不在 P1-04 继续单点追分 |
| UND 兜底口径与碎片语义差异 `undetermined_fallback_boundary` | 10 | 几何信息不足的短下标（如 `k`、`)`、`d`）、窄竖页码列或印章单字按设计约定标 `undetermined`，真值按所属公式/正文/列表/印章归类；这 10 条位置（按完整对象看）也均不达标 | 这是「宁标未定、不瞎猜类型」设计与细粒度人工语义真值之间的口径差异。后续接入版面模型（P3-01）后主要依赖模型消解 UND，而非继续放宽启发式把碎片硬塞进某类 |
| 源 PDF 文字层异常 `source_pdf_layer_artifact` | 2 | 公共云 p11（audit_id 31、99）：源 PDF 带不可见/错位文字层，文字框落在背景图空白处，无可见页眉页脚对应 | 非几何分类规则本身误判；源页面可视区域与隐藏文字层不一致，保留原状记录 |

## 6. 阅读顺序 Kendall τ 评测

- **算法**：`document_ir/reading_order.py` 的 `order_boxes`：先用递归 XY-cut 按显著水平空白带（跨栏元素阻断）与垂直空白列切分页面为任意栏带；同栏内再按视觉行聚类（`visual_line_groups`，允许同行行内短分式/基线小偏移归并）从左到右、从上到下排列。对照组为项目现有 `convert_tool/infrastructure/converters/reading_order.py` 的 `order_blocks`，在完全相同的元素子集上计算 Kendall τ。
- **结果**（`20261229_p104_tau.json`）：

| 用例 | 元素数 | `order_boxes` τ | 旧 `order_blocks` τ |
| --- | --- | --- | --- |
| synthetic_2col_with_spanning | 块级 | 1.0000 | 1.0000 |
| synthetic_3col_with_spanning | 块级 | 1.0000 | 0.8122 |
| synthetic_4col_with_spanning | 块级 | 1.0000 | 0.7845 |
| synthetic_5col_with_spanning | 块级 | 1.0000 | 0.7208 |
| real:arxiv_cs_lg_02 p6 | 63 | 1.0000 | 0.8904 |
| real:arxiv_cs_lg_02 p7 | 24 | 1.0000 | 0.4420 |
| real:arxiv_cs_lg_02 p8 | 58 | 1.0000 | 0.9008 |
| real:arxiv_cs_lg_01 p1 | 68 | 1.0000 | 0.7805 |
| real:无人机测图 p1 | 90 | 0.9875 | 0.5795 |
| real:math_ap_01 p1 | 54 | 1.0000 | 0.6758 |
| real:econ_em_01 p5 | 49 | 1.0000 | 1.0000 |
| **均值 / 最低** | — | **0.9989 / 0.9875** | **0.7806 / 0.4420** |

- **口径边界说明（避免夸大）**：
  - 合成 4 例为已知真值（带通栏页眉页脚的 2/3/4/5 栏）；真实 7 例的参考真值是由人工核对页面后设定栏带 y 区间、栏列 x 区间与剔除框（图/表内部元素剔除）构造的顺序，栏内再调用 `visual_line_groups` 按 y 排，**并非完全独立第三方标注的逐行人工阅读序列**。因此该 τ 主要度量「通栏跨栏块归位 + 栏带归属 + 栏内排序」的正确性。
  - 它与 `tools/eval_layout_iou.py` 中「源 PDF 块 vs 生成 Word 块名次一致性」的 Kendall τ 不是同一指标（后者衡量转换后 Word 块相对源块的顺序保持），不可直接混用数值。
  - `pass_0985` 字段在代码中按均值 ≥0.985 计算（本批最低值 0.9875 亦 ≥0.985）。

## 7. 复现方法

环境：Windows、Python 3.12（本机命令前缀 `$env:PYTHONNOUSERSITE='';` 用于恢复用户级 site-packages）。

1. **离线复核第 2 轮计分**（秒级，不重新跑 OCR）：

   ```powershell
   $env:PYTHONNOUSERSITE=''
   py -3.12 -m tools.eval_regions `
     --sample-in docs/baselines/20261229_p104_sample.json `
     --score docs/baselines/20261229_p104_labels.json
   ```

   预期输出：`type_accuracy=0.8567, position_accuracy=0.8533, both_accuracy=0.79, pass_90=false`，不一致 63 条。第 1 轮复核同理把两个文件换成 `20261229_p104_round1_sample.json` 与 `20261229_p104_round1_labels.json`。

2. **完整重跑区域抽取、抽样、叠加图与 τ**（首次会调 RapidOCR 处理 16 个无文本层/OCR 页，之后可用 `--ocr-cache` 加速；需先用 `tools` 指定的切片与审计样本路径可访问）：

   ```powershell
   $env:PYTHONNOUSERSITE=''
   py -3.12 -m tools.eval_regions --summary `
     --ocr-cache E:\Temp\p104_ocr_cache.json `
     --sample-out E:\Temp\p104_sample_repro.json `
     --render-dir E:\Temp\p104_audit_repro `
     --tau-out E:\Temp\p104_tau_repro.json
   ```

   渲染目录下生成约 62 张 PNG 叠加图及同名 `.txt`（列出该图包含的 `audit_id`、颜色、预测类型与文本预览）和 `manifest.json`。当前冻结版本的正式叠加图本地留存于 `E:\Temp\p104_audit_r2`（第 1 轮在 `E:\Temp\p104_audit_final`），PNG 体积较大未纳入 git；若需永久归档可随时从 `--render-dir` 重新生成（同代码、同缓存输入下逐框一致）。

## 8. 质量门禁

- 交付前执行 `$env:PYTHONNOUSERSITE=''; py -3.12 -m tools.dev full`：compileall、ruff check/format、mypy、node --check、benchmark gate、全量 pytest（**2064 passed, 2 skipped**，较 P1-03 基线 2039 passed 净增 25 项新增测试）与 `doctor --smoke` 共 **16 个步骤全部通过**。
- 单元测试 `tests/test_regions_layout.py` 共 25 项用例，覆盖纯几何区域分类、目录行装配、节标题正则边界、页眉页脚防误吞、印章优先级、递归多栏 XY-cut 阅读顺序、Kendall τ 数学性质与参数边界、`Region`/`Page` 序列化往返、OCR 字符与区域抽取链路。

## 9. 随附基线文件清单

| 文件 | 内容 |
| --- | --- |
| `20261229_p104_sample.json` | 第 2 轮（冻结版）抽样的 300 个区域（含 `audit_id, region_id, page_key, box, predicted_type, text`） |
| `20261229_p104_labels.json` | 第 2 轮 300 条 AI 看图核对标签与位置明细（可直接作为 `--score` 输入） |
| `20261229_p104_score.json` | 第 2 轮 `score_labels` 完整输出（含 `per_type` 与 63 条 `mismatches`） |
| `20261229_p104_failure_ledger.json` | 第 2 轮 63 条未达标项三分类固定失败台账 |
| `20261229_p104_tau.json` | 阅读顺序 Kendall τ 11 个用例明细与新旧算法对照 |
| `20261229_p104_round1_sample.json` / `20261229_p104_round1_labels.json` / `20261229_p104_round1_score.json` | 第 1 轮抽样、核对标签与计分快照，供前后对照与复盘 |
