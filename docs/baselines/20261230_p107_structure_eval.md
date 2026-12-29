# P1-07 结构评测与伪真值基线报告（2026-12-30）

## 1. 验收结论（按任务要求逐项核对）

任务要求：「新建 `tools/eval_structure.py` 算 6 项结构指标；用 Acrobat、Docling、MinerU 三方输出做『至少两方一致』的伪真值集并人工抽检 10%；样本为 69 份本地测试文件 + 111 份公开语料；产出 `docs/baselines/structure_baseline.json` 并接入提交门禁（结构指标回退时拦截提交）。」

| 要求 | 交付物 / 实测 | 状态 |
| --- | --- | --- |
| 6 项结构指标 | `tools/eval_structure.py`（`--eval` 现场重算本工程预测）：① 标题识别 P/R/F1 + 层级准确率 ② 列表识别 P/R/F1 ③ 段落切分边界 F1 ④ 阅读顺序 Kendall τ ⑤ 表格单元格 F1/CER ⑥ 可编辑块占比（沿用 `docs/baselines/docx_structure.json` 的 `mean_editable_ratio` / `editable_document_rate`） | 已交付 |
| 三方「至少两方一致」伪真值 | 三方采集各 **179/179 ok**（0 失败）；GT `docs/baselines/20261230_p107_structure_gt.json`：168 份切片有 GT 页 / **1107 页** / **54,705 行** / 22,485 条段落边界 / 560,395 个阅读顺序对 / 11,062 个表格单元格 | 已交付 |
| 人工抽检 10% | `--render-audit --seed 20261230 --fraction 0.1` 从 1013 个候选页中抽 **101 页**（78 份切片）出叠加图；**AI 看图核对 8 页**（非用户亲核），逐页结论见 `20261230_p107_gt_audit_labels.json`——见 §5 的诚实披露 | 部分（10% 抽样已渲染，逐页细看 8/101） |
| 样本 69 + 111 | `corpus_pdfs()`：`tests/测试文件` 69 份（local）+ `tests/公开样本` 111 份（public）= 180 条 manifest（每份均匀抽至多 8 页拼切片，179 份可切片；`local/加密的pdf.pdf` 0 页跳过） | 已交付 |
| `docs/baselines/structure_baseline.json` | 由 `--write-baseline` 生成：schema `structure_baseline/v1`，记录指标、阈值（当前值 − 0.002，下限 0；min_gt_files=168、min_gt_pages=1107）、GT SHA-256 与 git HEAD | 已交付 |
| 接入提交门禁 | `tools/dev.py` 的 `_static_steps` 新增 `Step("structure gate", [python, "-m", "tools.eval_structure", "--check"])`；`tests/test_dev_workflow.py::test_full_plan_matches_ci_gate` 断言加入 `"structure gate"`。`--check` 实时重算预测并与基线阈值逐项比较：**实测通过（11 PASS，exit 0，190.7s / 6 workers）**；回退、GT 变化未更新基线、评测报错三类拦截有单测覆盖 | 已接入 |

## 2. 评测口径

### 2.1 伪真值（≥2 方一致投票）

- 切片：每份 PDF 按 `sample_pages` 均匀取至多 8 页（含首页与末页），用 PyMuPDF `insert_pdf` 拼成切片 PDF；三方与本文具的预测处理同一份切片，页序一一对应。
- 行池：以本工程 P1-04 版面判为 `BODY/LIST/TITLE` 的文字区域源行（紧凑文本）为原子单元（`pool_clip`），GT 直接锚定行池，预测评分按行文本序列与当前行池对齐（`_align_lines`，逐份实测行对齐率 **1.0000**，54,705/54,705 行对齐）。
- 条目匹配：三方（Acrobat DOCX → `w:p` 按 Heading/numPr 取角色；Docling `iterate_items()`；MinerU flash markdown 的 `#`/`|` 表/列表标记）各自拼成紧凑文本流，按文本单调匹配到行池（`match_source_lines`，复用 P1-05 的 `_match_paragraph`，窗口 12000）；一行被某个条目覆盖 ≥50% 才归属该条目。
- 投票：**≥2 方同 role** 才入 GT（`heading/list/body`，否则 `none`）；**≥2 方同 level 且 >0** 才入标题层级；段落切点（同页同区域相邻行）需 **≥2 方投出相同 break/nobreak** 才进 `valid`；阅读顺序对（同页跨区域行对）需 **≥2 方在各自条目顺序上一致**才进 `valid`，若与行池方向相反记 `discordant`；表格单元格（文档级多重集）需 **≥2 方都有该格**才入 GT（重数取有该格来源的最小计数）。

### 2.2 六项指标定义（在 GT 行池上对当前仓库代码现场重算）

1. **标题识别**：GT role=heading 行 vs 预测 heading 行的行级 P / R / F1；层级准确率 `level_acc` = 命中层级数 / 有 >0 层级投票的 GT 标题行数、`level_acc_on_hit` = 命中层级数 / 标题命中数。
2. **列表识别**：GT role=list 行 vs 预测 list 行的行级 P / R / F1。
3. **段落切分边界 F1**：仅 GT `valid` 边界（两侧行都能对齐到当前行池且相邻）参与，预测切点由 `group_line_indices` 在每个 BODY/LIST 区域的末行给出（复用 `tools.eval_paragraphs.paragraph_f1`）。
4. **阅读顺序 Kendall τ**：GT `order_valid` 行对的方向（`discordant` 则反向）与当前行池顺序比较，`concordance = 一致对数 / 总对数`，`kendall_tau = 2*concordance - 1`。
5. **表格单元格**：GT 单元格多重集 vs 预测侧 `page.find_tables()`（线框默认策略，按行拆换行子格、`informative_cell` 过滤）多重集；一对一贪心匹配，输出 P / R / F1 / CER（复用 `tools.eval_table_cer.cell_cer`）。**不启用**无框文本对齐回退（见失败台账 P107-PD-02）。
6. **可编辑块占比**：不现场重算 Word 转换，直接沿用 `docs/baselines/docx_structure.json`（111 份公开语料）：`mean_editable_ratio=0.074173`、`editable_document_rate=0.072727`（当前线上 Word 链条输出以文本框为主的事实基线；作为指标呈现在报告中，阈值以防回退）。

## 3. 结果（总体 / 本地 / 公开）

产物：`docs/baselines/20261230_p107_eval.json`（`--eval --workers 6`，187.0s，errors 0）。

| 指标 | 总体（168 份 / 1107 页） | local（58 份 / 293 页） | public（110 份 / 814 页） |
| --- | --- | --- | --- |
| 标题 P / R / F1 | **0.8793 / 0.6370 / 0.7388**（TP874 FP120 FN498，GT 1372） | 0.7992 / 0.6828 / 0.7365（GT 309） | 0.9082 / 0.6237 / 0.7395（GT 1063） |
| 标题层级 `level_acc` / `on_hit`（分母 565） | 0.3982 / 0.5844 | 0.4138 / 0.5660（分母 145） | 0.3929 / 0.5914（分母 420） |
| 列表 P / R / F1 | **0.6164 / 0.2398 / 0.3453**（TP765 FP476 FN2425，GT 3190） | 0.5385 / 0.3486 / 0.4232（GT 743） | 0.6658 / 0.2068 / 0.3156（GT 2447） |
| 正文角色 P / R / F1（辅助） | 0.8929 / 0.9767 / 0.9329 | — | — |
| 段落边界 P / R / F1 | **0.9056 / 0.9343 / 0.9198**（TP2917 FP304 FN205，valid 22,485） | 0.8990 / 0.9012 / 0.9001 | 0.9078 / 0.9459 / 0.9265 |
| 阅读顺序 Kendall τ（560,395 对） | **1.0000**（concordant 560,395 / discordant 0） | 1.0000（144,581 对） | 1.0000（415,814 对） |
| 表格单元格 P / R / F1 / CER | **0.4590 / 0.2123 / 0.2904 / 0.8747**（TP2349，GT 11062 / 预测 5118） | 0.3826 / 0.3481 / 0.3645 / 0.7377 | 0.5077 / 0.1788 / 0.2645 / 0.9046 |
| 可编辑块占比（沿用 docx_structure.json） | mean_editable_ratio 0.0742 / editable_document_rate 0.0727（111 份） | 同左（不分组） | 同左（不分组） |
| 覆盖：参与切片 / GT 页 / GT 行 / 角色行 / 对齐率 | 168 / 1107 / 54,705 / 29,368 / 1.0000 | 58 / 293 / 11,476 / 6,361 / 1.0000 | 110 / 814 / 43,229 / 23,007 / 1.0000 |

**诚实解读（必读）**：

- **本表是「建立基线 + 防回退门禁」的首个全量快照，不是达标声明**。数值显著低于 P1-06 报告中 130 页定向集上的数字（H P 0.9109 / L F1 0.9116），原因是语料与口径不同：P1-06 的 130 页是书签/粗体特征富集的人工 GT，本轮是 69+111 份全量语料均匀抽 8 页的三方共识 GT，包含 arXiv 参考文献条目、报纸多版、表单、讲义等大量列表/标题风格迥异的页面；而本轮没有改任何模型代码。标题召回 0.637、列表 F1 0.345、表格 F1 0.290 均属真实能力缺口，已登记失败台账（P107-PD-01 / PD-02）。
- **阅读顺序 τ=1.0 近乎恒等，不能当作独立的阅读顺序精度**：GT `order_valid` 对的方向以「≥2 源条目先后一致」投票并与行池顺序比较，相反方向才记 `discordant`；本轮 560,395 对全部与行池同向、discordant 0，所以同一 P1-04 顺序的预测必然 concordant。τ 只能说明「没有两源一致反对 P1-04 顺序」。见失败台账 P107-EC-01。
- **标题层级 `level_acc` 只覆盖 565/1372 个 GT 标题行**（两源都给出 >0 且相同的 level 才算）；其余标题行 level=0（如 Acrobat Title 样式、无层级节标题）不进入分母。0.3982 不代表全部 GT 标题的层级正确率。见 P107-EC-02。
- 表格单元格为**文档级多重集 F1**（不按页、不按表），预测侧只用线框策略；`cer` 只统计 GT 单元格总字符平均编辑距离（0.8747 表示漏/错格仍多）。见 P107-PD-02。
- 可编辑块占比沿用静态摘要 `docx_structure.json`，本轮没有重跑 Word 转换；在 `--check` 门禁里作为「防回退」项保留。

## 4. 伪真值统计与覆盖边界

- GT 顶层（`stats`）：`files=180`，`files_with_pages=168`，`pages=1107`，`lines=54705`，`roles={heading:1372, body:24806, list:3190, none:25337}`（`none` 为不足两源同角色，如表格内容行/页眉/脚注/源间分歧），`para_valid=22485`，`para_break=3122`，`order_valid_pairs=560395`，`order_discordant_pairs=0`，`table_cells=11062`，`source_presence={acrobat:179, docling:179, mineru:179}`。
- **12/180 份无 GT 页**：1 份加密 PDF（`local/加密的pdf.pdf`，page_count=0，无切片）；11 份有切片但行池为空（扫描/照片/水印图片型：`public/居民身份证样证`、`local/公开-居民身份证样证`、`local/身份证-反面-扫描`、`local/图片扫描`、`local/手机拍照`、`local/手写-排版都有`、`local/手写-排版都有-带水印`、`local/扫描文档20261204_091859`、`local/教师系列职称评审表-带水印`、`local/超大pdf-229页`、`local/2026-2027-1-交通本科2026101-C语言程序设计 -实践成绩试卷分析`）。结构 GT 只覆盖「有文本层且 P1-04 有文字区域行池」的页面；行池只含 `BODY/LIST/TITLE` 三类区域源行，表格/图注/页眉页脚/公式行不进行池。见 P107-EC-03。
- 部分页 `para_valid=0`（抽检 012_p0 双栏摘要、052_p6 答案区），仅 922/1107 页有 valid 边界（见 §5 抽检表与 P107-EC-04）。
- GT 中「参考文献条目全部标为 list、选择题选项未标、Abstract 未标 heading」等是多源共识的自然结果，不是错误（P107-RC-01）。

## 5. 人工抽检 10%（AI 看图，非用户亲核）

- 抽样：`py -3.12 -m tools.eval_structure --render-audit --seed 20261230 --fraction 0.1 --audit-dir E:\Temp\p107\audit`；候选页 = GT 页行数 ≥8 的页，共 **1013 页**，按固定种子抽 **101 页（10%）**，涉及 78 份切片；合计 5140 行、148 个标题行、283 个列表行、2249 条 valid 边界。叠加图：红框 + Hn = GT 标题行及层级，蓝框 + L = GT 列表行，红短刻 = GT 断段，灰短刻 = valid 但不断段。PNG 留在本机 `E:\Temp\p107\audit`（约 100 张），未入库。
- **逐页看图核对 8 页**（AI 用图像读取叠加图，非用户本人逐页复核；明细见 `docs/baselines/20261230_p107_gt_audit_labels.json`）：

| 页 | 切片 | 核对结论 |
| --- | --- | --- |
| `024_p6.png` | local/公开-arxiv_mistral7b_01（原第 7 页） | References 标 H2；51 个参考文献行标 list、条目内不切段、条目尾切段——与视觉一致（但「参考文献条目计 list」属多源共识口径） |
| `063_p0.png` | local/西安信息职业大学12月12日四级考试流程安排 | 学校名 H1；三个「一、二、三、」节标题为 heading 但显示 H0（无 >0 层级投票）；编号条目 [1]-[4] 标 list 合理 |
| `064_p1.png` | local/西安信息职业大学2026年12月英语四六级考试培训（原第 8 页） | 13-16 四条编号条目整段标 list，段尾切段正确 |
| `012_p0.png` | local/公开-arxiv_cs_cv_01 | 论文题名两行 H1 合理；Abstract 未进 heading；整页 para_valid=0（覆盖边界） |
| `039_p0.png` | local/公开-统计公报75周年 | 报纸整版：主标题 H1；182 行正文仅 12 个 valid 边界（覆盖很低，未见明显错标） |
| `016_p3.png` | local/公开-arxiv_deepseekmath_01（原第 13 页） | 公式页：段首红刻与正文段首一致；独立公式行不在 GT |
| `052_p6.png` | local/每周时政演练11.30-12.06 | 第 3 题编号题干标 list，A-D 选项未标，答案区无 valid 边界（多源共识差异） |
| `017_p4.png` | local/公开-arxiv_econ_em_01（原第 31 页） | 纯正文页：3 个段首切段位置正确，行内加粗小句未误标 heading |

- 抽检结论：**已看的 8 页未见与页面视觉明显矛盾的 GT 标签**；发现的问题集中在口径/覆盖（H0 层级不参与分母、参考文献条目计 list、双栏摘要/报纸整页 para_valid 低或为 0），均已在 §3 与失败台账披露。
- **局限（必须声明）**：101 页抽样只逐页细看了 8 页（约 0.8% 候选页），其余 93 页只渲染了叠加图未逐页复核；抽检人是 AI 看图，不是用户亲核；若用户亲核发现分歧，应重算对应指标。

## 6. 失败台账摘要（三分类）

台账文件：`docs/baselines/20261230_p107_failure_ledger.json`。本轮为「建立基线与门禁」而非修模型，因此没有已修产品缺陷，条目为「开放冻结 / 口径边界 / 保留口径」：

| 分类 | 条目 | 要点 |
| --- | --- | --- |
| `product_defect`（开放冻结） | P107-PD-01、P107-PD-02 | 标题 R 0.637 / 列表 F1 0.345 低于 P1-06 定向集；表格只测线框表，R 0.212 / CER 0.875（无框 text 回退会产出 873 个双栏假格，不纳入口径）。本轮冻结主链路，门禁只防回退 |
| `eval_calibration`（口径边界） | P107-EC-01~04、P107-ENV-01 | 阅读顺序 τ 近乎恒等（discordant=0）；层级分母只有 565/1372；扫描/加密 12 份无 GT；partial valid=0；三方采集依赖只在开发机 |
| `residual_closed`（已处理/固定口径） | P107-RC-01、P107-RC-02 | 多源共识语义差异保留不改；≥15 位连续数字脱敏 23 行 + 2 格，评测两侧对称脱敏不影响指标 |

## 7. 可复现产物、命令与耗时

入库产物（`docs/baselines/`）：

- `20261230_p107_structure_gt.json`（约 7.8 MB）：伪真值集（schema `structure_pseudo_gt/v1`；`clips[]` 含 `id/group/pdf/pages_original/sources/pages[]/table_cells`；每页含 `lines/regions/roles/levels/para_valid/para_break/order_valid/order_discordant`；顶层 `redaction` 记录 23 行 + 2 格被脱敏；GT 用仓库相对路径 `tests/...`，无本机绝对路径）。
- `20261230_p107_eval.json`：`--eval --workers 6` 的完整结果（overall / local / public + `editable` + `coverage`，errors 0，含 GT SHA-256）。
- `structure_baseline.json`：门禁基线（11 项阈值；含 gt_sha256、git_head、metrics）。
- `20261230_p107_gt_audit_labels.json`：10% 抽检记录（101 页抽样 + 8 页逐页结论 + 局限）。
- `20261230_p107_failure_ledger.json`：失败台账。
- 新增代码：`tools/structure_sources.py`（三方适配器 + 本工程预测 `predict_clip` + 分片采集 worker）、`tools/eval_structure.py`（切片/manifest/GT/评分/基线/门禁/抽检渲染 CLI）、`tests/test_eval_structure.py`（11 项单测，含脱敏对称性）。

复现命令（Windows PowerShell，仓库根目录，`$env:PYTHONNOUSERSITE=''`，Python 3.12）：

```powershell
# 1) 切片（179 份，约 420 MB，不入库）
py -3.12 -m tools.eval_structure --collect --stage clips --work-dir E:\Temp\p107\work
# 2) 三方采集（需本机 Acrobat 桌面版；Docling 2.159.2 与 MinerU 4.5.7 仅开发机用户级安装，MinerU 需先 mineru server start）
py -3.12 -m tools.eval_structure --collect --stage acrobat --workers 1 --work-dir E:\Temp\p107\work
py -3.12 -m tools.eval_structure --collect --stage docling --workers 4 --work-dir E:\Temp\p107\work
py -3.12 -m tools.eval_structure --collect --stage mineru --workers 3 --work-dir E:\Temp\p107\work
py -3.12 -m tools.eval_structure --collect --stage status --work-dir E:\Temp\p107\work
# 3) GT / 评测 / 基线 / 门禁 / 抽检
py -3.12 -m tools.eval_structure --build-gt --work-dir E:\Temp\p107\work
py -3.12 -m tools.eval_structure --eval --out docs/baselines/20261230_p107_eval.json --workers 6
py -3.12 -m tools.eval_structure --write-baseline
py -3.12 -m tools.eval_structure --check --workers 6
py -3.12 -m tools.eval_structure --render-audit --seed 20261230 --fraction 0.1 --audit-dir E:\Temp\p107\audit
```

实测耗时（16 逻辑核 / 15.6 GB，6 workers）：`--build-gt` **708 s**（单进程逐份跑 P1-04 版面）；`--eval` **187 s**；`--check` **190.7 s**；`--render-audit` 101 页 **>300 s**（不在门禁内）。采集：acrobat 单进程 179 份（重图 arXiv 切片单份最慢约 99 s；曾因 180 s 超时 + 共享 Acrobat 卡死，改为单份 300 s 超时、失败后重置 Acrobat 进程并断点续采后 179/179 通过）；docling 4 分片、mineru 3 分片各 179/179 通过（0 失败）。

**门禁口径**：`tools/eval_structure --check` 每次运行都现场用仓库代码重算 168 份切片预测（不缓存预测），按 11 项阈值比较：heading_f1 ≥ 0.7368、heading_level_acc_on_hit ≥ 0.5824、list_f1 ≥ 0.3433、paragraph_f1 ≥ 0.9178、reading_order_kendall_tau ≥ 0.998、table_cell_f1 ≥ 0.2884、mean_editable_ratio ≥ 0.0722、editable_document_rate ≥ 0.0707、line_alignment_rate ≥ 0.998、min_gt_files ≥ 168、min_gt_pages ≥ 1107；GT 文件 SHA-256 变化（说明 GT 被改动但基线未重建）、评测 errors、任一阈值回退都返回非 0 并拦截提交。阈值 = max(0, 当前值 − 0.002)（避免浮点抖动）；GT 或模型有意更新后必须重新 `--write-baseline`。

**依赖与隔离**：`tools/structure_sources.py` 只在采集阶段导入 docling/mineru/Acrobat；`predict_clip`（预测侧）只用仓库 `convert_tool` + PyMuPDF。未改 `convert_tool` 能力、未改转换路由，能力计数（202 = 177+24+1）、前端 `?v=`、安装包依赖均不变。

## 8. 脱敏与可移植性

- GT 行文本与表格单元格中 15 位及以上连续数字（发票号/税号/证件号等）统一替换为 `<REDACTED_NUM>`（23 行 + 2 格）；评测时 `_align_lines` 与 `_cell_counts` 对 GT 与预测**两侧对称**套用同一替换，脱敏不改变任何指标（单测 `test_redact_numbers_symmetric_scoring`）。
- GT 中 `pdf` 为仓库相对路径；`pages[]` 用切片页序号 `page`（0 起）+ 原 PDF 页序号 `original_page`（0 起）。换机器复现 GT 需要同一批 PDF 与三方工具（见 §7）；只复现指标只需仓库代码 + PyMuPDF + 入库 GT（`--check` 不依赖三方工具）。