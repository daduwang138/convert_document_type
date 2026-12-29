# P1-05 把文字行合并成段落评测基线（2026-12-29）

## 1. 结论与验收状态

| 验收项 | 目标 | 实测结果 | 是否达标 |
| --- | --- | --- | --- |
| 段落切分 F1（`ours_region`，`group_line_indices` 作用于 P1-04 `BODY/LIST` 区域的 `Region.lines`） | ≥ 0.90（用户确认以 Acrobat 导出 Word 交叉筛选 + AI 看图抽检伪真值子集替代完整 P1-07 伪真值） | 全池 103 页 F1 **0.9217**（P=0.9224，R=0.9210，TP=618 / FP=52 / FN=53）；heldout 34 页 F1 **0.9494** | **达标**（仅限交叉筛选后的高一致伪真值子集，外推限制见下） |
| 写出真实 `.docx` 正文段落带强制换行 `<w:br>`（非 page 型）占比 | < 10% | 2140 个正文段落中带强制换行 **0 个**，占比 **0.0%**；段落正文 Run 文本含 `\n`/`\r` 的段落数 **0** | **达标** |
| AI 看图抽检（24 页 / 103 页 = 23.3%，**AI 看图而非用户亲核**） | 验收标准原文未设硬阈值，要求披露 GT 可信度 | `page_ok`（评分边界标签质量）通过 **21/24（87.5%）**；评分边界总标签准确率 **98.84%**（1024/1036）；评分 GT 切点 B 精确率 **94.87%**（148/156）；但彩色 `<w:p>` 外框与完整视觉段落严格一致 `full_span_clean` 仅 **2/24（8.33%）** | 原样披露，不改口径美化（详见第 5 节） |

必须一并理解的交付边界（客观事实，不做夸大表述）：

1. **纯内部库模块，未接入现有生产转换链路**：`convert_tool/infrastructure/document_ir/paragraphs.py` 产出 `Paragraph` 写入 `Region.block`（`model.py` 中 `Region` 只有一个 `block` 字段，故多段正文拆为多个 `Region(type=原类型, block=Paragraph, lines=本段行)`），供 P1-06 标题/列表属性与后续结构构建调用。现有 PDF→Word 转换输出、能力计数（**202 = 177 + 24 + 1**）和前端 `?v=` 均**不变**，无新增第三方依赖。
2. **伪真值替代方案与选择偏差**：原验收写「在 P1-07 的伪真值上 F1 ≥ 0.90」。P1-07 原计划的多源方案（Acrobat + Docling + MinerU 三方一致再抽 10% 人工核对）本轮**未完整实施**，经用户单选确认改为「Acrobat 导出 Word 交叉筛选 + AI 看图抽检伪真值子集 + 通用 `paragraph_f1` 指标（供 P1-07 复用）」，且明确**不安装 Docling/MinerU**。最终 103 页 GT 是从约千页候选中按一致率筛选出的高一致子集，存在显著**交叉筛选选择偏差**（难对齐的复杂版面大量在筛选阶段被排除，不进入分母），**0.9217 不可外推为全部 PDF 或全部复杂版面的无条件段落 F1**。
3. **抽检同时揭示「评分边界准」与「跨段外框合并」并存**：`full_span_clean` 只有 2/24，说明大量标题边界、条目间边界、跨表格/图注边界因「交叉筛选要求双方一致才投票」未进入 `valid`，从而未计入 F1 分母。也就是说，**0.9217 度量的是「区域内、Acrobat 与 PDF 高一致的 `valid` 相邻行边界」上的切分能力，并不代表标题切分、图表剔除或跨小节不串段也达到了 92%**。

## 2. 库模块接口与合并规则（已冻结）

模块：`convert_tool/infrastructure/document_ir/paragraphs.py`（已在 `document_ir/__init__.py` 导出 5 个公共接口）：

- `group_line_indices(lines, *, role=BODY) -> list[list[int]]`：给定视觉行序列与角色（`body`/`list`/`heading`），输出段落行下标分组。判断依据包括：字号差与 OCR 估算字号容差（`size_is_estimated` 放宽）、基线间距与行距比例、左右边界对齐与首行缩进、上一行是否满宽/短行收尾、句末标点与悬挂列表回左、项目符号/编号起点、节标题起点（`_SECTION_START_RE` 要求编号后带空白，避免 `25.0%` 误判）。
- `group_lines_into_paragraphs(lines, *, role=BODY)`：直接返回分组后的 `Line` 元组列表。
- `lines_to_paragraph(lines, *, page=..., role=...)`：把段内各行合并为 `Paragraph`（含 `runs` 与 `provenance`）。非标题 `level=0`，`HEADING` 暂置 `level=1` 占位（标题层级由 P1-06 细化）。处理英文行尾连字符（`-\n` 去连字符合并，含 OCR 连字符）与中英文之间空格；段内不输出任何 `\n`/`\r`。`FORMULA` 区域单独用 `Formula(text="\n".join(...), display=True)` 保留原公式行结构，非文字类区域原样保留。
- `merge_page_paragraphs(page, *, merge_cross_region=True)`：对单页 `Page` 的 `Region` 序列分组，非标题 `Paragraph` 块合并被同栏相邻正文区域切开的续段（跨栏/跨标题不误接由区域与规则约束），更新每个 `Region.lines` 为所属段落的行。
- `merge_document_paragraphs(document, *, merge_cross_region=True)`：整份 `DocumentModel` 版本（跨页合并仅通过逐页区域保守处理，不做跨页猜测拼接）。

## 3. 伪真值子集构造与交叉筛选口径（`tools/eval_paragraphs.py`）

- **输入源**：`audit_20261228/results.jsonl` 审计行指向的本机 PDF（`LOCAL_TEST_DIR`）与 `audit_20261222/acrobat/<idx>.docx`（本机 Adobe Acrobat 导出的 Word，共 69 份）。候选要求 PDF 文本层 `text_chars >= 2000`、Acrobat docx 存在、每份最多检查前 18 页。
- **输入行而非 raw_line 碎片**：每页调用 P1-04 `extract_page_layout(pdf_page, pno)`，只取 `EVAL_REGION_TYPES = {BODY, LIST}` 的 `Region.lines` 作为待分组视觉行，按区域分组。已废弃的两条死路：用 PyMuPDF rawdict 的 `raw_line` 当视觉行拼整页（raw_line 是字体碎片，F1 仅 0.588）；用 `page.get_text("text")` 或 `<w:br type="page">` 顺序对齐（Acrobat 导出无 `page` 换行符——2698 个 `<w:br>` 全部是 `w:type="column"` 分栏符，`page`/`textWrapping` 为 0，`<w:cr>`=0，双栏纯文本对齐率仅 0.1–0.2）。
- **Acrobat 源流与单调匹配**：`_acro_paragraph_stream` 输出 `(compact_text, excluded)`；非文本框段落若位于表格 `w:tc` 内**或** `<w:p>` 内部含 `<w:br w:type="column">`，标 `excluded=True`（保留在源流推进游标，但不投切/不切票）。`_match_paragraph` 用全局单调游标在窗口 900 内先做精确匹配，否则 `SequenceMatcher(autojunk=False)` 以前 16 字为锚点（最多试 8 次，覆盖率 ≥0.88·L，跨度在 `[0.5L, 1.5L+25]`）返回各匹配块区间，只接受非重叠单调行跨度。
- **投票与 C1/C2 清洗规则（均不看模型预测）**：
  - **C1 断句碎片合并**：相邻非排除 `<w:p>` 前段 `len(nc)>=12` 且不以句末标点结尾、源流间隔 ≤30、行跨差 `0 <= s.l0 - last.l1 <= 2`，且满足 `tight_cont`（后段首字符为 ASCII 小写字母，或为汉字且后段首行相对左边界缩进 ≤`max(5.0, 0.6*size)`）或 `wide_cont`（后段为直接下一行、无缩进、前段末行满宽、后段非 `[n]`/项目符号标记且首字符为字母数字/CJK/括号引号之一）时，在投票前把两段合并为一个逻辑单元，消除 Acrobat 句中劈段（如 `de-`/`note`、`数据要`/`素流通`）。
  - **字符级连续覆盖**：内部边界 `k`（行 k → k+1）投 `nobreak` 必须满足边界字符位置两侧同时被同一连续非排除匹配块覆盖（`char_cov[p-1] and char_cov[p]`），防止模糊匹配跨过表格/标题后把中间行整段标不切。段首投 `break` 要求 `off` 落在段首偏移阈值内。
  - **C2 内部编号冲突与数字标签不评分**：前一行以句末标点结束（`_LINE_SENT_END_RE`，已修正字符类 `]` 转义）且下一行匹配 `[n]` 编号（`_BRACKET_ITEM_START_RE`）时，标 `internal_item_conflicts` **不评分**（不强行改成 GT=1）；相邻行长度 ≤5 的纯数字标签（图表刻度、页码）边界也不评分。
  - **`valid` 单一明确投票**：内部边界 `k` 仅在同一 `Region` 组内、不在冲突集、不在 `internal_item_conflicts`、**属于 `break_votes` 或 `non_break_votes` 之一（保证 `valid = gt_breaks ∪ non_breaks`）**、两行均被连续匹配文本覆盖 ≥50% 且非表格段覆盖 ≥50%、基线间距 `0 < b_gap <= 2.6*pitch`、两侧非纯数字标签时，进入评分集 `valid`。页级门槛：`len(valid)>=6`、`len(gt_breaks)>=2`、`len(non_breaks)>=3`、`cover_ratio>=0.6`。
- **抽样与切分**：按分层均衡抽样，每文件最多 5 页（切片页优先最多 2 页），`seed=20261229`，上限 `max_pages=140`，最终保留 **103 页 / 30 份文件**。其中 14 份切片页区间命中 **7 页 / 5 份文件**；按文件名 md5 前 8 位整数 `% 3 == 0` 归 `heldout`，其余归 `dev`（**文件粒度切分不泄漏**），得 `dev` **69 页**、`heldout` **34 页**。
- **计分器**：`paragraph_f1(pred_breaks, gt_breaks, valid=None)` 只统计 `valid` 内的 TP/FP/FN 并按 micro 汇总 P/R/F1，为通用函数，可直接被 P1-07 `tools/eval_structure.py` 复用。

## 4. 正式评测结果（v7 冻结版）

数据直接取自入库的 `docs/baselines/20261229_p105_paragraph_eval.json` 与 `20261229_p105_pseudo_gt.json`：

| 范围 | 页数 | `ours_region`（主指标）P / R / F1 | `ours_page`（整页跨区合并映射）F1 | 对照 `legacy_region`（现行 `flow_match._group_lines`）F1 | 对照 `line_per_para`（每行一段）F1 |
| --- | --- | --- | --- | --- | --- |
| all | 103 | P 0.9224 / R 0.9210 / **F1 0.9217**（TP 618, FP 52, FN 53） | 0.9217 | 0.3747（P 0.2957 / R 0.5112） | 0.2652 |
| dev | 69 | P 0.9071 / R 0.9163 / **F1 0.9117**（TP 449, FP 46, FN 41） | 0.9117 | 0.4446 | 0.2887 |
| heldout（文件级隔离） | 34 | P 0.9657 / R 0.9337 / **F1 0.9494**（TP 169, FP 6, FN 12） | 0.9494 | 0.2469 | 0.2173 |
| slice（切片页子集） | 7 | P 0.95 / R 0.9048 / **F1 0.9268**（TP 19, FP 1, FN 2） | 0.9268 | 0.7273 | 0.1834 |

补充说明：

- 主指标 `ours_region` 与 `ours_page` 的 F1 完全一致，因为 GT `valid` 只含同一 P1-04 区域内相邻行，而 `merge_page_paragraphs` 的跨区合并不会把 `valid` 内的边界切掉或新增。
- 对照基线 `legacy_region`（生产现行行分组逻辑）在同一伪真值子集上 F1 仅 **0.3747**（大量把整段或整栏拆碎，FP=817），`line_per_para` F1 0.2652。P1-05 相对它们有量级提升，但仍须结合第 1、5 节的选择偏差与外框合并限制理解。
- **Word 真实产物验收**：python-docx 写出 2140 个正文段落并回读 XML，`<w:br>`（`w:type` 为 `None` 或 `"textWrapping"`）段落数 **0**，`forced_break_ratio = 0.0`（< 0.10 达标）；段落文本内换行符数 **0**；去空白与软连字符后的紧凑字符数 / 源紧凑字符数 = **0.9982**（轻微 <1 来自英文行尾断词连字符去除，属于预期行为）。

## 5. 24 页 AI 看图抽检（非用户亲核）与双口径结果

- **抽样与核对方式**：固定种子从 103 页 GT 中随机抽 24 页，用 `_render_gt_overlays` 在页面原图上画出彩色 `<w:p>` 匹配跨度外框（下端红短横 = GT 切点）与灰色圆点（非评分边界），由 AI 逐张阅读原图叠加图，并对照这 24 页全部 `valid` 边界的逐条 `B/N` 与前后文本核对（共 1036 个评分边界）。逐条明细、错误边界下标与每页备注全部保存在 `docs/baselines/20261229_p105_gt_audit_labels.json`。
- **统一 `page_ok` 判据（事先定好、24 页一致套用，不为单页改阈值）**：
  - `boundary_accuracy_est >= 0.90`（该页 `valid` 边界 GT 标签准确率 ≥90%）**且** `b_precision_est >= 0.80`（该页评分 GT 切点 B 中落在真实视觉段界上的比例 ≥80%）。
  - 另设辅助指标 `full_span_clean`：叠加图上画出的彩色 `<w:p>` 匹配跨度外框是否与完整视觉段落/条目严格对齐（没有跨未评分灰点把相邻段、标题、公式或表格包进同一外框）。

结果汇总：

| 指标 | 实测值 |
| --- | --- |
| `page_ok` 页数与比例 | **21 / 24 = 87.5%** |
| `full_span_clean` 页数与比例 | **2 / 24 = 8.33%**（pos 17 可信数据空间 p10、pos 23 专利说明书 p11） |
| 0 错误的页面数 | 18 / 24（75%） |
| 24 页评分边界标签总准确率 | **98.84%**（1024/1036，共 **12** 个错误边界） |
| 评分 GT 切点（B）精确率 / 不切（N）精确率 | B：**94.87%**（148/156，错 8 个）；N：**99.55%**（876/880，错 4 个） |

3 页 `page_ok=False` 明细（均可按文件页码复现）：

1. `公开-arxiv_cs_cv_01.pdf` p14（`audit_pos=7`）：62 个评分标签中错 2 个（`[3]B` 把文献 `[122]` 题名与期刊名 `ACM Transactions...` 切开；`[82]B` 把文献 `[137]` 的 `Early access. 3` 尾行切开）。虽然边界准确率 96.8% ≥90%，但全页**仅有的 2 个评分 B 全错**（B 精确率 0%），其余大量文献间边界因交叉筛选未进入 `valid`（灰点）。
2. `公开-arxiv_math_ph_01.pdf` p13（`audit_pos=11`）：19 个评分标签中错 2 个（`9B` 把文献 `[7]` 的 `Signal Processing` 与卷期行 `43, 341...` 切开；`45B` 把文献 `[18]` 的刊名与 `43, 1211...` 切开）。仅有的 2 个评分 B 全错，且边界准确率 89.5% <90%。
3. `公开-arxiv_math_pr_01.pdf` p4（`audit_pos=12`）：23 个评分标签中错 2 个（`6B` 在句中 `Mytnik and Perkins` 与次行 `[11] construct` 之间假切；`11B` 把新段 `More closely related...` 首行单独切走，次行 `[1] and Chen` 另起一段——叠加图上紫色括号 3 只框住该段第一行）。B 精确率 2/4 = 50% <80%。

**如何理解 `page_ok` 21/24 与 `full_span_clean` 2/24 的巨大反差（核心诚实结论）**：

- 叠加图上的彩色括号是匹配到的 `<w:p>` 在 BODY/LIST 行序列上的跨度 `[l0, l1]` 外框；即便括号中间若干边界因交叉筛选未进入 `valid`（灰点），括号线仍会连续画过去。因此会出现「一个紫色括号从 `Proof-Pile-2` 一直画到页底、跨过 2.2.1 标题、正文段、整张 Table 1 和 2.2.2 标题，但这页 19 个评分边界标签全对」的现象（`deepseekmath` p6）。
- 这同时暴露了两件事：
  1. **F1 的分子分母本身比较干净**：在 `valid` 选中的 1036 个评分边界里，24 页抽检实测标签错误率约 **1.16%**（12/1036），说明 `paragraph_f1` 的分数没有被大面积错标标签污染。
  2. **但 F1 的分母筛掉了很多真正难的边界**：标题两侧边界、条目间边界、跨表格/跨图注边界之所以被标灰点，往往正是因为 PDF 几何段落线索与 Acrobat 块边界不一致——这些恰恰是段落合并最容易出错的地方（例如「正文→条目标题」边界未评分而「标题→正文」评分，导致标题被外框并入上一段）。此外部分复杂行（如 `全国数据资源调查报告` p13 柱状图纵轴刻度数字）被 P1-04 分进了 `BODY` 区域行，段落合并器若作用在整页原始行而非严格区域上，跨标题/图表风险仍在。
  - 因此本轮结论严格限定为：**P1-05 段落合并规则在交叉筛选的高一致 `valid` 边界上 F1 达 0.9217 且写出 Word 无行级强制换行**；「完整文档结构（标题识别、列表分类、表格/图表归属）」未在本轮验收中证明达标，留给 P1-06、P1-07 与 P3-01。

## 6. 阶段演进与口径归因（避免把口径修正当成模型变准）

详见 `20261229_p105_failure_ledger.json` 的 `stage_metrics_reference` 与 11 条台账（3 条已修真实产品缺陷、3 条已修评测/口径误差、5 条达标冻结后关闭/披露的长尾与覆盖局限）。核心事实：

- **唯一同 GT、同预测的单变量消融**：在 v6 GT 上有 89 个「两行均被覆盖、但既无 break 票也无 nobreak 票」的边界，原先未出现在 `gt_breaks` 就被当作 GT 负样本（不切）。只把 `valid` 改成显式投票集合（不改模型、不改其他 GT），全池 F1 即从 **0.8301 → 0.8842**（P 升至 0.9344），heldout 从 **0.8605 → 0.8978**。
- **其余阶段 F1 演进（GT 与模型同变，不可做单变量相加归因）**：v2（0.757）→ v3 剔除内部含分栏符 `w:p` 并同期修复小数节号误切与 `[3]` 脚注续行误切（0.7849，heldout 0.8010）→ v5 加 C1/C2 初版（0.8218，heldout 0.8497）→ v6 加字符级连续覆盖与匹配区间（0.8301，heldout 0.8605）→ v7 加 `wide_cont` 与强制单一投票（**0.9217**，heldout **0.9494**）。
- **遵循「达标后冻结主链路、不反复微调追长尾」约定**：v7 全池 F1 0.9217 达标后，`paragraphs.py` 主链路规则不再改动。残余 52 个 FP、53 个 FN 与伪真值自身残余噪声全部归入固定失败台账，不继续加单点正则。

## 7. 顺带修复的 P1-04 崩溃缺陷（随本轮交付、单独提交）

P1-05 构建整页 `layout` 并核对图注时发现 `convert_tool/infrastructure/document_ir/regions.py` 中 `_consolidate_figures_by_caption` 的缺陷：跨多个 caption 合并组对同一个 `result` 列表反复按初始下标 `result.pop(i)`，导致下标漂移，会抛 `IndexError` 或静默误删不相干的图框区域。

- 修复方式：每组固定快照 `snapshot = list(result)` 计算分组，收集 `removed_ids`（对象 `id`）与 `added_boxes` 后一次性重建 `result`。
- 回归测试：`tests/test_regions_layout.py::test_consolidate_figures_by_caption_multi_group_index_shift`（新增，40 项区域+段落测试全部通过）。

## 8. 产物清单与复现命令

入库文件（`docs/baselines/`）：

- `20261229_p105_pseudo_gt.json`：v7 伪真值子集（103 页，含 `valid`、`gt_breaks`、`non_breaks`、行指纹与区域规模校验字段；加载时 `load_gt_groups` 会校验 `fingerprints` 与 `region_sizes` 与当前 `Region.lines` 完全吻合，防止代码改动后拿旧 GT 错配新行）。
- `20261229_p105_paragraph_eval.json`：正式评测结果（含各口径 P/R/F1、Word 强制换行检查与 `ai_visual_audit` 双口径统计）。
- `20261229_p105_gt_audit_labels.json`：24 页 AI 看图抽检逐页明细、判据、汇总与备注。
- `20261229_p105_failure_ledger.json`：三分类失败台账与阶段指标说明。

本机前置条件：Python 3.12，本机样本库（`LOCAL_TEST_DIR`）包含对应 PDF，`audit_20261228/results.jsonl` 与 `audit_20261222/acrobat/`（本机 Acrobat 导出的 69 份 docx）存在。

```powershell
# Windows PowerShell：必须开启用户级 site-packages（否则找不到 fitz）
$env:PYTHONNOUSERSITE = ''
Set-Location 'E:\zwl\convert'

# 1) 单元测试
py -3.12 -m pytest tests/test_paragraphs.py tests/test_regions_layout.py -q

# 2) 从 Acrobat docx + P1-04 Region.lines 重建伪真值（确定性 seed=20261229）
py -3.12 -m tools.eval_paragraphs --build-gt --gt-out docs/baselines/20261229_p105_pseudo_gt.json

# 3) 用已入库 GT 重算指标、写出验收 docx 并合并 AI 抽检结果（不重新生成 GT）
py -3.12 -m tools.eval_paragraphs --eval `
  --gt-in docs/baselines/20261229_p105_pseudo_gt.json `
  --audit-labels docs/baselines/20261229_p105_gt_audit_labels.json `
  --out docs/baselines/20261229_p105_paragraph_eval.json `
  --docx-out E:\Temp\p105_paras_v7.docx

# 4) 重新渲染 24 张 AI 抽检叠加图（固定 seed 抽样，输出目录可自定）
py -3.12 -m tools.eval_paragraphs `
  --gt-in docs/baselines/20261229_p105_pseudo_gt.json `
  --render-dir E:\Temp\p105_gt_v7_audit_repro `
  --audit-render-count 24
```

说明：24 张叠加图 PNG 体积较大且可确定性重绘，未提交进 git；它们保留在开发机 `E:\Temp\p105_gt_v7_audit\` 并可通过上面第 4 条命令重绘。AI 抽检是非自动化的视觉核对过程，重绘叠加图不会自动生成 `page_ok` 标签，需人工或 AI 重新看图复核。
