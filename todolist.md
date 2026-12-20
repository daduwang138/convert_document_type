# 待办清单

对标 `docs/FEATURE_GAP.md`（30 项）与 `docs/PRODUCT_ROADMAP.md`（产品路线图）的执行记录。
状态：已完成项均已测试验证并提交推送；遗留项均已做可行性验证，写清了启动条件与方案。

## 🚦 当前执行批次（2026-12-16 第四十五轮起）

> 2026-12-18 所有者口径补充：绿色版体积按现有约 333 MB 收口，不再为压到 300 MB 牺牲精度或继续投入。
> 2026-12-18 公开精度看板静态版落地：`tools/build_benchmark_dashboard.py` 从基线 JSON 生成 `docs/BENCHMARK.md`，`--check` 校验数字不漂移；`--record` 追加 `docs/benchmark_history.json` 快照并在看板渲染版本曲线。
>
> 所有者最新口径：干净 Windows **不内置 LibreOffice**，但必须在能力状态、前端提示、README、打包内置使用说明中明确要求安装 WPS / Microsoft Office / LibreOffice；复杂版面的**可编辑 PDF→Word** 是精度主线；所有优化先刷新可复现基准；下列 P1 五项全部排入执行。
>
> **2026-12-20 收敛口径**：B2/P1 中未勾选项不再按“无限微调”推进，统一按 [`docs/CONVERGENCE_LEDGER.md`](docs/CONVERGENCE_LEDGER.md) 分为达标冻结、保守保留原版式/原图、评测口径、可选离线架构实验、产品化长尾和明确不做；只有出现可复现真实缺陷、页数/内容丢失/乱码或已达标指标回归时才重开修复轮次。

- [x] **2026-12-20 公开基准样本扩充到 111 份 + 提交自动基准门禁**：`tools/public_corpus.json` 从 31 条扩到 **111 份**（政府报告/公报/白皮书/医疗与证件样证 17 份 + 20 个 arXiv 分类 94 份），arXiv 条目固定到具体论文 URL 并去除跨分类重复；PDF 下载到 `tests/公开样本/`（gitignore 不入库），`tools/fetch_public_corpus.py` 增加分类内序号修正与直链并发下载（默认 4、上限 8）。新增 `tools/benchmark_gate.py`：校验公开语料清单（≥100 份、字段/类别/文件名唯一/静态 URL 唯一）、看板与 JSON 同步、版式/公式/表格 13 项核心指标阈值，`--require-samples` 额外校验本地样本存在与 sha256；接入 `.githooks/pre-commit` 与 `.github/workflows/ci.yml`，同步 README / CONVERGENCE_LEDGER / INDUSTRY_LEADER_GAP / BENCHMARK 头部说明。
  - [x] **111 份公开样本全量保真实跑（4 路并行，单份超时 300s）**：107/111 成功（104 文本层 + 3 扫描件，3393 页），文本层字符召回均值 **1.0000**、正文口径 **1.0000**、顺序 3-gram 均值 **0.9957**（最低 0.9781），OMML **58445**；2 份超时（`arxiv_cs_dc_06` 延长 600s 仍超时、`arxiv_math_st_06`），2 份 WS/T 500 医疗标准因乱码文本层按扫描件拒转；证据 `docs/baselines/public_corpus_111_baseline.json/.md`。
  - [x] **111 份公开样本双模式版式扩展评测（前 40 页、2 路并行、单份超时 600s）**：flow 105 份成功（5 份扫描件/乱码文本跳过、`arxiv_cs_dc_06` 超时），行位置 **0.9752**、严格对齐 **0.9685**、τ **0.9858**、页匹配 **1.0000**，块召回 0.8648；fixed 106 份成功（5 份跳过），行位置 **0.9756**、严格对齐 **0.9712**、τ **0.9875**、页匹配 **1.0000**，块召回 0.9256；flow 超时样本在 fixed 下 11.8 秒完成（0.9799/0.9952）；证据 `docs/baselines/public_corpus_111_layout_flow.*`、`public_corpus_111_layout_fixed.*`。

- [x] **B0 基准刷新（第一轮）**：用公开下载样本、合成边界样本和本地专利样本，重跑 PDF→Word 字符召回、页数守恒、flow/fixed 行位置分、严格对齐、表格 CER/F1 与 911 页性能；结果写入 `docs/baselines/`，失败样本转回归测试。
- [x] **B1 Office 依赖提示收口（代码/文档/测试完成并已并入全量回归）**：无 WPS/Office/LibreOffice 时，Office→PDF/图片、Word/PPT 真合并等外部依赖能力必须给出统一、可执行的中文原因与安装建议；前端、API reason、README、`打包.md`、`build_server.py` 使用说明和测试一致。
- [x] **B2 可编辑 PDF→Word 复杂版面攻坚（2026-12-20 主线收敛；原记录：公式顺序、表格内公式、表注归位、公式矩阵/上下叠标、英文空格与字体保真、流式源行锁定通用化（含英文/数学单栏论文与分页护栏）、公式碎片容忍匹配/源行空格补齐/行主基线、纯 OMML 缩进放宽、单页多栏自动回退定位式可编辑、**页数一致性守护（先保页数再保精度、解析不了保留原格式）**、2026-12-18 流式页码迁页脚/OMML 段距归一/源行游标限幅、中文无空格行内公式拆分、同页相邻多图共享图注组合图成组归位已落地；2026-12-19 全量 flow 基线 **0.9800 / 0.9794**（块 IoU 0.8008 / 召回 0.9032 / 页匹配 1.0000），fixed 基线 **0.9806 / 0.9813**，所有数学样本严格对齐 ≥0.8884（`math_pr` flow 0.8564→0.8989、fixed 0.8409→0.9353），页匹配 **1.0000**；`math_ph` 纯 flow 24→17 页，`mixed_layout` 回归已修复）**：继续围绕纯流式版式精度、含纵向合并/跨页断行的复杂表头、浮动图与文字环绕、图注脚注页眉页脚小字、公式结构、分页/重复内容、表格型文档 flow 结构做专项；精度优先，允许增加 OCR、结构模型与处理耗时。2026-12-18 所有者奖项专利 16 页样本复测：flow 17 页触发守护回退固定版式，COM 16=16、字符召回 1.0、文本框可编辑（见 `docs/baselines/20261218_awards_patent_page_guard.md`）；flow 临界 1 页溢出与固定版式原生表格化待攻。**2026-12-20 收敛关闭**：36 主基线 flow 0.9800/0.9794、fixed 0.9806/0.9813；111 扩展 flow 105/111 0.9752/0.9685、fixed 106/111 0.9756/0.9712，页匹配均 1.0000；剩余长尾转 `docs/CONVERGENCE_LEDGER.md` 保守保留、评测口径或可选架构 backlog。
  - [x] **2026-12-18 流式中文段号同行与 CJK 行宽余量**：`flow_lines` 对中文相邻、存在真实字号差且水平相邻的混合字号片段放宽基线合并阈值（专利 10.5pt 段号与 12pt 正文基线差约 1.3pt），CJK 占比 ≥50% 的行负右余量由 0.8em 提至 1.4em；奖项专利同一检查点仅跑 `flow_lines` 排版页数 24→20→17（源 16），新增/更新测试，全量 **1564 passed**、ruff/format/mypy 通过。提交后公开 31 份页匹配 1.0000、行位置 0.9561/严格对齐 0.9340；英文数学单样本块指标与旧提交同环境复现一致，合并范围已加中文/字号门槛。关闭中英 autoSpace 仍为 17 页；`2.0em` 余量虽达 16 页但版面仅 0.6488/0.2304，均撤回；仍有 1 页临界漂移，自动模式继续页数守护固定回退，后续需先补流式质量门禁或段号重排；详见 `docs/baselines/20261218_flow_mixed_baseline_cjk_slack.md`。
  - [x] **2026-12-19 流式版面质量门**：新增 `layout_quality.py`，默认自动模式在最终保真链后回导 PDF 评分；前 40 页、≥100 匹配行且位置分 <0.80、严格对齐 <0.60 时回退固定版式，显式 flow 不拦截。奖项“等页但错位”实验稿 **0.6640/0.2000/445 行**命中；新增 5 项测试，全量 **1569 passed**，ruff/format/mypy 通过；详见 `docs/baselines/20261219_flow_layout_quality_gate.md`。
  - [x] **2026-12-19 专利合并段号 Tab 误判修复**：多个 `[0001]<Tab>正文`、连续 Tab 或 `[0001] <Tab>` 被合并为一段时不再按多列表格行跳过；至少两组段号 Tab 且无剩余分列 Tab 时恢复源行换行，新增/扩展 1 项回归，全量 **1570 passed**。奖项 flow 检查点改写 89 段、达到 16 页、约 0.681/0.229/519 行；默认端到端质量门实测 0.6745/0.2123/504 行并回退为 16 页固定稿（1190 文本框），孤儿折行与段距累计待后续。
  - [x] **2026-12-19 代码标识符伪空格与字距折行修复**：源行抽取切到 rawdict 字符坐标，合成空格不再直接视为词边界；flow 重写时过滤 `RANCLI`/`queryCellpower` 等标识符内部伪空格并折叠连续空格；中英代码混排行的 CJK 正补偿只施加于非 ASCII 片段，避免长 token 被撑宽。新增 5 项单元回归。奖项 flow 检查点仍改写 89 段、16 页、519 匹配行，评分提升至 **0.6944/0.2331**，第 8 页 `pow/er` 孤儿行消失；定向 35 项、全量 **1578 passed in 403.45s**；剩余段号-正文水平间隙、单字孤儿与段距漂移继续处理。
  - [x] **2026-12-19 多级表头重复标记扩展到 2–5 层**：`restore_repeated_table_headers` 从最细列名行向上逐层回溯短分组行，允许相邻层单元格数不增（兼容同格数分组），最多 5 层且必须回溯到首行；列名后同构数据兜底，分组行 ≤30 字/单段/无整句标点；续页缺表头时三层及以上表头整组复制，原首行数据不标记。`tests/test_pdf_table_rebuild.py` 新增 3 项（共 29 项），全量后端 **1598 passed in 392.55s**，ruff/format/mypy 通过；详见 `docs/baselines/20261219_multilevel_table_headers.md`。
  - [x] **2026-12-19 固定版式中英自动间距关闭、NEU 字体映射与 CJK run 内 ASCII 真实度量**：`_line_paragraph_xml` 为所有固定版式文本框段落写入 `w:autoSpaceDE=0` / `w:autoSpaceDN=0`，消除 Word/LibreOffice 在数字与汉字边界自动补视觉空格撑宽行的问题（妇女发展纲要行宽由 201pt 回到源 179.7pt 附近，严格对齐 0.7467→0.9582）；`map_font` 将统计公报常用 `NEU-B3-Regular` / `NEU-HZ-Regular` 映射到 Times New Roman（源数字宽约 0.49em，Arial 0.556em）；`_line_compensation` 对中文行凯体/宋体 run 内的 ASCII 括号、数字启用真实 CJK 字体文件度量（2025 统计公报脚注 `[23]见注释[11]。` 行宽 71.4→64.2pt，源 64.1pt）。public 36 份/31 份可评估双基线刷新：flow **0.9636 / 0.9566**（原 0.9580 / 0.9306）、fixed **0.9628 / 0.9523**（原 0.9526 / 0.9169，样本集统一 36/31），2025 统计公报 0.9125/0.8346→**0.9449/1.0000**、妇女发展纲要 0.8981/0.7467→**0.9368/0.9713**、可信数据空间 0.9785/0.9704→**0.9932/1.0000**、数字中国 0.9619/0.9508→**0.9916/1.0000**、统计公报 75 周年 0.9364/0.7825→**0.9762/0.9837**、统计服务成效 0.9370/0.9335→**0.9468/0.9942**；新增 4 项回归，详见 `docs/baselines/20261219_fixed_layout_autospace_neu_font.md`。
  - [x] **2026-12-19 固定版式裁掉行首尾填充空白并收缩文本框**：新增 `pdf_fixed_layout.py::_trim_line_padding_spaces`，对含首尾空白的行取 `rawdict` 可见字形范围，裁掉填充空白并把行/span bbox 收缩到可见边界，文本框左边界落到源可见起点、行宽补偿只看可见文字（统计指标解释 P0/P65/P15 行原先左移约 10pt、行宽约 +7%）。公开 36/31 双基线刷新：flow **0.9788 / 0.9745**（0.9768 / 0.9685）、fixed **0.9788 / 0.9733**（0.9760 / 0.9638）；统计指标解释 0.9561/0.9100→**0.9923/1.0000**（全部行严格对齐）、病历黑龙江 0.9828/0.9748→**0.9846/0.9770**、全国数据资源 0.9700/0.9625→**0.9726/0.9667**、公共云 0.9802/0.9804→**0.9812/0.9804**；新增 1 项裁剪回归，详见 `docs/baselines/20261219_fixed_layout_trim_padding_spaces.md`。
  - [x] **2026-12-19 固定版式数学符号真实度量与单字符补宽**：`_measure_font` 对 Times New Roman 改读本机 `times.ttf`/`timesbd.ttf`（修正 base14 把 `≥`/`≤`/`∞` 度量退化成 1 em：`≥` 10pt 返回 10pt、真实 5.49pt）；`_is_math_symbol` 纳入 U+2300–23FF，LMMathExtension 可伸缩花括号/方括号分段切 Cambria Math；`_line_compensation` 对单字符数学符号与 `LMMath*` 字母按源 bbox 写 `w:w` 水平缩放。公开双基线刷新：flow **0.9800 / 0.9794**（0.9788 / 0.9745）、fixed **0.9806 / 0.9813**（0.9788 / 0.9733），页匹配 1.0000；所有数学样本严格对齐越过 0.88（`math_pr` 0.8564→**0.8989** / 0.8409→**0.9353**，`math_st` 0.8636→**0.8884** / 0.8839→**0.9280**，`math_ap` 0.9147→**0.9320** / 0.8908→**0.9284**，`math_na` 0.9361→**0.9703** / 0.9317→**0.9665**）；新增 4 项回归，详见 `docs/baselines/20261219_fixed_math_metrics.md`。
- [x] **2026-12-19 版面评测识别 Math 回退字形异常 bbox**：`tools/eval_layout_iou.py::page_lines` 跳过零宽组合字符，并把「宽 >4em 或 高 >4em 且宽 >1.5em」的异常字形（LibreOffice Cambria Math 回导 `⟨`/`⟩`/`∥`/`↦`/`∗` bbox 被撑到整行大小，math_pr 目标 407 个、源 0 个）改用 origin 到下一可见字形起点估算范围；公开 flow 基线 **0.9788/0.9745**（前 0.9782/0.9717）、fixed **0.9788/0.9733**（前 0.9773/0.9669），页匹配 1.0000；`math_st` fixed 严格对齐 **0.8839** 越过 0.88，`math_pr` flow 0.8478→**0.8564**、fixed 0.8192→**0.8409**；新增异常 bbox 单测，详见 `docs/baselines/20261219_math_fallback_glyph_bbox.md`。
  - [x] **2026-12-19 版面行位置/行宽改按可见字形墨迹度量**：`tools/eval_layout_iou.py::page_lines` 改用 `rawdict` 字符坐标只取非空白字形的 origin 与左右边界，消除源 PDF 行首/行尾填充空格与 LibreOffice 导出丢失空白字符造成的假错位（病历黑龙江源可见文字 x=115.6 vs 目标 115.8，旧口径误判 dx≈44pt/dw≈47%）。公开 36/31 双基线刷新：flow **0.9768 / 0.9685**（旧口径 0.9732 / 0.9574）、fixed **0.9760 / 0.9638**（旧口径 0.9723 / 0.9528）；病历黑龙江 0.9566/0.8943→**0.9828/0.9748**、统计指标解释 0.9333/0.8500→**0.9561/0.9100**、公共云 0.9510/0.9241→**0.9802/0.9804**、云计算 0.9664/0.9152→**0.9886/0.9887**、全国数据资源 0.9604/0.9004→**0.9700/0.9625**；新增 1 项空白裁剪指标回归，详见 `docs/baselines/20261219_visible_ink_line_metric.md`。
  - [x] **2026-12-19 固定版式字距补偿按 DOCX 半磅取整字号估算自然宽**：`_line_compensation` 统一用 `rendered_size = round(span_size * 2) / 2` 计算 `text_length` 与 `wide * rendered_size`，消除源 8.82pt 落成 DOCX 9pt 后自然宽偏小、多补正字距撑宽行的问题。public 36/31 双基线刷新：flow **0.9732 / 0.9574**（原 0.9636 / 0.9566，块 IoU 0.8022 / 召回 0.9041 / τ 0.9921 / 页匹配 1.0000）、fixed **0.9723 / 0.9528**（原 0.9628 / 0.9523）；2025 统计公报 0.9449/1.0000→**0.9892/0.9974**、妇女发展纲要 0.9368/0.9713→**0.9812/0.9713**、统计服务成效 0.9468/0.9942→**0.9882/0.9884**、统计工作会议报道 0.9427/0.9910→**0.9903/0.9910**、math_st 0.9375/0.8545→**0.9410/0.8523**；新增 1 项回归，详见 `docs/baselines/20261219_fixed_layout_halfpoint_render_size.md`。
  - [x] **2026-12-19 固定版式行内公式符号与边界补齐**：`docx_layout_fidelity.py` 行内 token 白名单补 `∥/⊤/≃/⪯/≍/≅/∼/≺/≻/⊕/⊙/′/ˆ` 与变体选择符，成对竖线 `|...|` 作数学锚点，比值判定支持 `/` 后接括号/方括号，`cn`/`OP` 等非停用词两字母短变量允许并入公式且保留英文连接词/两字母停用词阻断；`_fixed_inline_fragment_ok` 同步扩展符号集。新增 2 项行内 token 回归，全量后端测试 **1595 passed in 402.28s**；全量 18 份 3189 行保守可编辑率 **0.8658→0.8777**、可评估 **0.9593→0.9652**，5 份数学 2534 行保守 **0.8931→0.9017**、可评估 **0.9754→0.9819**（独立 0.9946、行内 **0.9015→0.9329**），`math_st` 可评估 **0.9079→0.9456**、行内 **0.7634→0.8602**，OMML 对象 5068→5715；详见 `docs/baselines/20261219_fixed_inline_formula_symbols.md`。
  - [x] **2026-12-19 公式可编辑率评测拆分**：`eval_formula_retention` 区分独立公式行与混排行内公式，行内按源数学字体 span 签名与全部 OMML 并集覆盖率判定（<4 位实义字符短片段保守沿用旧口径）；同分母全量 3189 行保守可编辑率 **0.7247→0.8658**、数学 2534 行 **0.7356→0.8931**，可评估对象可编辑率 **0.9593 / 0.9754**（独立 0.9956、行内 0.8266）；看板新增可评估与独立/行内拆分；评测单测 6 passed、看板与文档门禁通过。详见 `docs/baselines/20261219_formula_inline_metric_split.md`。
  - [x] **2026-12-19 奖项专利流式版式达标生产 0.9513 / 0.9789**：修复生产 `normalize_layout` 清理段内硬换行后 2 Tab 长正文被多列表格行保护误跳过、页眉表后伪段号表格行、页码字距、段号基线/字距、无前一行锚定段前距扣减、短 ASCII 标签 bbox 偏差、段号-正文源空档显式制表位与源行全角空格字距补偿等规则；生产默认 CLI 实测 **16 页、0.9513 / 0.9789、521 匹配行**，质量门不回退。新增 11 项回归，定向 **46 passed**，全量 **1589 passed in 391.19s**；详见 `docs/baselines/20261219_flow_awards_layout.md`。
- [x] **P1-1 低成本格式补齐（已完成：TSV/YAML/通用 XML、OOXML 宏/放映别名、ODS → XLSX/CSV、ODP → PPTX）**：WPS/ET/DPS 入口按 `docs/CONVERSION_MATRIX.md` §6.2 口径不做（Office/WPS 另存为即可）；ODF 新增 3 条转换均含转换器注册、前端排序、测试、矩阵与文档计数更新。
- [x] **P1-2 页面操作补齐**：显式插页、N-up 拼版、海报打印、书签/目录编辑、自动纠偏/空白页清理全部落地。
- [x] **P1-3 表单与批注增强**：图形批注、批注扁平化、签名图落位、PDF 表单字段创建/编辑、批注清单导出均已落地。
- [x] **P1-4 OCR 与表格增强（2026-12-20 收敛关闭）**：拍照/扫描表单、手写混排、公章水印遮挡提示、无框线/多级/跨页表格、透视与弯曲矫正、多语言包探测（2026-12-18 已落地：透视（梯形）矫正并接入图片→Excel 表格重建——`ocr/perspective.py` 四角检测 + 透视变换，接入 RapidOCR/Tesseract/Windows 三引擎并原图择优，斜拍页给出页级提示，5 项测试；2026-12-19 已落地曲面弯曲/书脊卷曲纵向矫正——`ocr/curvature.py` Otsu 墨迹 + 24 竖条投影追踪行高起伏，去线性后保守门限（幅度/平滑/相关性/文本带）通过才 `cv2.remap` 逐列拉直，接入 RapidOCR/Tesseract/Windows OCR 与图片表格重建并原图择优、页级提示；合成弯曲文本页 RapidOCR CER 100%→1.37%，6 项测试，定向 32 passed，证据 `docs/baselines/20261219_curvature_correction.md`；`--list-langs` 解析 stdout/stderr 探测已安装语言、请求缺失语言回退并提示）、公章水印遮挡提示（2026-12-18 已落地：红章页、疑似水印重复文字与疑似相机水印行写入 OCR 识别阶段消息，提示人工核对且不删正文）、表格小字自适应放大（2026-12-18 已落地：短边过小先 Lanczos 放大、低置信/空结果二次放大，Rapid/Tesseract/Windows 区域框坐标缩回原图并择优，5 项单测；clean-200 与关闭矢量重渲的模拟低清 A/B 均无汇总差异，追加小字行高触发/同分采纳/二次翻倍实验无收益并撤回，后续低清表格优先攻网格结构与 VLM 整页表格路线）、低清浅框线恢复（2026-12-18 已落地：160 阈值漏线且 220 阈值可恢复成组横竖线时保守重建多表，模拟低清 3 页 F1 0.7583→0.8497、黑龙江病历 CER 0.2048→0.1084，clean-200 不回归，新增 1 项单测）；**2026-12-19 表格结构清理落地**：表题/句末短块从表带文本剥离但保留旧裁图边界，去掉模型首尾空行并平移合并区，清理图下色标行（含 JPEG/旋转后「高」+纯数字拆分两行），全国热力表 p18 校准真值形状 32×4；官方口径结构一致率 **88.89%（8/9）/ 88.89%（8/9）/ 88.89%（8/9）**，人工校对口径 **100% / 100% / 100%**，F1 **0.9667/0.9667/0.9647**，CER **0.49%/0.45%/0.45%**；2026-12-19 另新增 `_complete_roman_rows` 按跳号与纵向间距证据补回 rotate 黑龙江 p13 漏识别罗马数字 `III` 行（6×3 结构恢复、单文档 CER 0.00%），人工校对 rotate 结构 8/9→9/9，详见 `docs/baselines/20261219_table_roman_row_recovery.md`；下一条结构路线仍是更强表格结构模型，继续压低单元格 CER 与复杂表格结构。**2026-12-20 收敛**：单元格 CER/F1 与人工结构口径已达标并纳入基准门禁，更强表格结构模型转可选架构 backlog。
- [x] **P1-5 图册长文档直走固定版式 + PDF 文本提取复用（2026-12-18）**：
  - 自动模式下 ≥20 页、≥20 MB、抽样图片页 ≥1/4 时直接走固定版式，显式 `LayoutMode.FLOW` 仍尊重用户；`build_fixed_layout` 与 `restore_formulas_fixed_layout` 复用同一份逐页 PDF 文本提取。
  - 54 页图册论文同机 57.22→**26.19–27.81 s（≤30 s 达标）**；`test_formula_restore.py` 缓存等价、`test_page_count_guard.py` 路由测试，全量 1524 passed。
- [x] **P1-5 页数守护固定版式核验合并（2026-12-18）**：`_fallback_fixed` 先转 OMML 再核验一次页数，仅 OMML 引起变化才重建复核；54 页图册论文同机 63.73→57.22 s（-10.2%），`test_page_count_guard.py` 11 项，全量 1522 passed。
- [x] **P1-5 大文件性能与稳定性（2026-12-20 收敛关闭）**：911 页级 Word/扫描件分段处理、图册型单页尖峰、进度/取消/续传（2026-12-18 已落地：Tesseract/Windows OCR 逐页流式渲染 + 页末临时文件清理，位图/临时盘峰值不再随总页数累积，见 `docs/baselines/20261218_ocr_streaming_render.md`；进度回调页级取消实时生效，OCR 并发取消撤销排队页、PDF 分块并行取消终止子进程，不再等整份任务跑完）、内存峰值与产物大小；精度不得被并行切片破坏。2026-12-19 前 100 页教材默认链路实测自动并发 26.19s/约965MB，worker=2 为 35.76s/约597MB，worker=1 为 42.39s/约734MB，DOCX 均 21.6MB，flow 100→191 页后自动固定回退至 100 页；911 页整份高占用串行保守档实测 403.21s/约2927MB/156.9MB，flow 1642 页后回退固定 911 页；2026-12-19 分段 Office 计页已落地：`docx_sections.split_docx_sections` 对 ≥200 个 `nextPage` 分节、关系简单的固定版式/整页原图 DOCX 每 150 节切小文档（过滤媒体关系、块尾 sectPr 移到 body 级），`page_guard.rendered_docx_page_count` 逐块统计求和，流式连续分节/复合部件/损坏包自动回退整份；真实 911 页固定版式 DOCX 7 段合计 **911**，计页步骤含切分 29.51→46.94 s（+17 s，换更小单次打开体积/峰值内存），新增 5 项分节测试、定向 18 passed，证据 `docs/baselines/20261219_segmented_office_page_count.md`。分块并发按当前可用内存与 1GB 预留推导（新增 2 项测试）；≥800 页默认自动文档提前走固定版式（新增 1 项测试，显式 flow 例外），见 `docs/baselines/20261219_large_pdf_memory_probe.md`。**2026-12-20 收敛**：100 页 25.32s 达标，911 页页数守护保守档 403.21s/约 2.9GB/156.9MB、分段计页已落地；911 页级扫描件分段转可选架构 backlog。

> 第四十五轮证据：专利样本 16/16 页、字符召回 0.9954、阅读顺序 τ=1.0；18 份公开样本 flow 行位置分 0.3136、τ=0.9735；表格冒烟 CER 0.14%、结构一致率 100%；911 页全量 228.54s、DOCX 180.18MB。详见 `docs/baselines/20261216_editable_flow_refresh.md`。

## ✅ 已完成（对标清单 28 项 + 路线图 P0 八项）

### 2026-12-17 第五十轮：单栏英文/数学论文流式通用化与分页护栏

- [x] **单栏判定通用化**：改为按正文行跨页面中线比例 ≥0.30 判定单栏，并移除中文比例门槛；英文/数学单栏论文的居中公式与缩进标题不再误判多栏。
- [x] **流式细节修复**：忽略页边旋转/水排水印行；支持负缩进与行末负右余量防自动折行；居中多行标题按中心拆段；超大脚注基线跳变不写入段前距；跳过多列 `w:tab` 单行表格段；页首基线对齐仅用于页首无自动行高内联图片/表格的纯文本页。
- [x] **测试**：`tests/test_fidelity_flow_lines.py` 扩为 11 项；全量 **1448 passed / 2 skipped**（290.24 s），Ruff 通过。
- [x] **全量基线刷新**：flow **0.4807 / 0.1707**（旧 0.4580 / 0.1392），块 IoU 0.4906、块召回 0.4142、τ 0.9886、页匹配 0.9664；`mistral` 0.602/0.27→**0.644/0.39**、`zephyr` 0.274/0.03→**0.367/0.13**、`公共云` 0.622/0.20→**0.770/0.39**。
- [x] **文档同步**：新增 `docs/baselines/20261217_flow_lines_guards.md`，刷新 `docs/baselines/layout_iou_flow.json/.md`，同步 `docs/baselines/README.md`、`docs/INDUSTRY_LEADER_GAP.md`、`docs/DESIGN.md`、本文件。

### 2026-12-18 第五十七轮：P1-2 收尾——扫描页自动纠偏

- [x] **自动纠偏**：`manage_pages action=deskew` 对选定页（`pages` 留空=全部页）用水平投影方差估计倾斜角（±10° 粗搜 1° + 0.25° 细化），仅对 |angle|≥0.5° 的倾斜页按 150 DPI 栅格转正并保留原页面尺寸；直页与未选中页原样保留，不破坏文本层。
- [x] **前端与文档**：`web/operation-fields.js` 增加 `deskew` 动作；README、`docs/CAPABILITY_INVENTORY.md`、`docs/FEATURE_GAP.md`、`docs/TEST_DESIGN.md`、本文件同步；能力计数保持 199（扩展 `manage_pages`）。
- [x] **测试**：`tests/test_page_ops_p1.py` 新增 2 项（倾斜扫描页纠偏+未选页保留文本层、直页保持原生文本不栅格化），共 11 项；定向 28 passed；全量 **1493 passed / 2 skipped**（360.05 s），ruff format/check 通过。

### 2026-12-18 第五十六轮：P1-3 批注清单导出（新增第 24 项操作）

- [x] **新增操作 `pdf_annotations`**：`export_annotations` 导出批注 JSON 清单（页码 / xref / 类型 / 坐标 / 内容 / 作者 / 主题 / 透明度 / 颜色），支持 `pages` 页码表达式筛选；无批注时明确报错。
- [x] **注册与前端**：`OperationType.PDF_ANNOTATIONS` 加入「内容编辑」分组，输出 `annotations.json`，能力矩阵变为 **199 项（174 转换 + 24 操作 + 1 OCR）**；`web/operation-fields.js` 增加页码参数。
- [x] **文档同步**：README、`docs/ARCHITECTURE.md`、`docs/CAPABILITY_INVENTORY.md`、`docs/CONVERSION_MATRIX.md`、`docs/TEST_DESIGN.md`、`docs/PROJECT_GOALS.md`、`docs/INDUSTRY_LEADER_GAP.md`、`build_server.py` 内置说明与计数测试同步为 199/24。
- [x] **测试**：新增 `tests/test_export_annotations.py` 2 项（JSON 字段、按页筛选与空批注拒绝），`tests/test_docs_consistency.py` / `tests/test_server_launcher.py` / `tests/test_p0_operations.py` / `tests/test_watermark_auto.py` 计数断言更新；全量 **1491 passed / 2 skipped**（397.11 s），ruff format/check 通过。

### 2026-12-18 第五十五轮：P1-3 表单字段创建与编辑

- [x] **新建字段**：`pdf_edit_content` 新增 `action=add_form_field`，按 `field_name` / `field_type=text|checkbox` / `field_value` / `rect` / `page` 新建文本框或复选框；重复字段名、缺字段名、缺区域均明确报错。
- [x] **编辑字段**：新增 `action=update_form_field`，按 `field_name` 定位并更新字段值/位置；找不到字段明确报错。
- [x] **前端与文档**：`web/operation-fields.js` 同步动作与 `field_name`/`field_type`/`field_value` 字段；README、`docs/CAPABILITY_INVENTORY.md`、`docs/INDUSTRY_LEADER_GAP.md`、本文件同步；能力计数仍为 198（扩展既有 `pdf_edit_content`）。
- [x] **测试**：`tests/test_edit_content.py` 新增 2 项（文本框创建/编辑、复选框创建与重复/未知/非法类型拒绝），全文件 19 项；全量 **1489 passed / 2 skipped**（374.01 s），ruff format/check 通过。

### 2026-12-18 第五十四轮：P1-3 批注与签名图增强

- [x] **图形批注**：`pdf_edit_content` 的 `annotate` 新增 `rect`（矩形框）、`circle`（椭圆框）、`line`（直线）三种样式，仍复用 `rect` 或 `text` 定位。
- [x] **批注扁平化**：新增 `action=flatten_annotations`，用 PyMuPDF `Document.bake(annots=True, widgets=False)` 将批注外观烧进页面内容并移除批注对象；无批注时给出明确错误。
- [x] **签名图放置**：新增 `action=signature`，第 2 个文件为签名图片；`page` 留空默认最后一页，`anchor` 留空默认底部居中，复用 `x`/`y`/`width` 或 `rect` 落位。
- [x] **前端与文档**：`web/operation-fields.js` 同步动作选项、签名参数显示与批注样式选项；同步 README、`docs/CAPABILITY_INVENTORY.md`、本文件；能力计数仍为 198（扩展既有 `pdf_edit_content` 动作）。
- [x] **测试**：`tests/test_edit_content.py` 新增 4 项（矩形/椭圆/直线批注、扁平化去对象且保留外观、无批注拒绝、签名图默认最后一页底部居中）；定向 34 passed；全量 **1487 passed / 2 skipped**（375.96 s），ruff format/check 通过。

### 2026-12-17 第五十三轮：P1-2 页面操作第一批（插空白页 / 清空白页 / N-up / 书签编辑）

- [x] **后端**：`manage_pages` 扩展 `action=insert_blank`（在指定页后插入 N 张等大空白页）、`remove_blank`（清理无文字/图片/矢量内容的空白页，全空白拒绝）、`nup`（每张 2/4/6/9 页拼成横向纸张，`show_pdf_page` 保留矢量与可选中文字）、`poster`（每页按 `rows×cols` 切瓦片分别成页，`overlap_mm` 预设 0–20mm 重叠边）、`toc`（按 JSON 重建书签/目录，校验页码范围与层级 1–3）。
- [x] **前端与参数**：`web/operation-fields.js` 补齐动作选项与 `count`/`per_sheet`/`rows`/`cols`/`overlap_mm`/`toc` 条件字段，`PageEditParams` 类型化解析与错误提示；HTTP `/operations` 表单同步接收全部新字段。
- [x] **测试**：新增 `tests/test_page_ops_p1.py` 9 项（插页顺序与数量、清空白页、全空白拒绝、N-up 横向与拼页、非法网格、海报瓦片/重叠/单选拒绝、书签读写与越界/缺参、未知动作）；全量 **1483 passed / 2 skipped**（377.84 s），ruff 通过。
- [x] **文档与打包**：同步 README、`docs/CAPABILITY_INVENTORY.md`、`docs/FEATURE_GAP.md`、`docs/TEST_DESIGN.md`、本文件；能力计数仍为 198 项（扩展既有 `manage_pages` 动作）；重建绿色版 333 MB，打包 exe 冒烟 `/api/health` 200，打包内 `web/operation-fields.js` 已含新动作。

### 2026-12-17 第五十二轮：单页多栏统计版式自动回退定位式可编辑

- [x] **问题定位**：6 份单页多栏统计公报/指标解释被 pdf2docx 流式按行混排左右栏，1 页膨胀成 2–4 页且块召回仅 0.01–0.12；固定版式可稳定 1 页且行位置分 0.91–0.94、块召回 0.91–1.00。
- [x] **通用回退**：在 `PdfToDocxConverter` 中增加“源 PDF 恰好 1 页 + 检出多栏 + 高密度（≥100 条文本行或 ≥1000 非空白字符）”判断，flow/默认模式自动走定位式可编辑文本落版；坐标型票据仍在更早引擎分支处理，简单单页双栏与多页论文不受影响；新增两项单测覆盖多栏与单栏。
- [x] **基线刷新**：6 份受影响样本全部复测（其余 25 份成功样本路径未变），flow 行位置分 0.4801→**0.5889**、严格对齐 0.1692→**0.3419**、块 IoU 0.4912→**0.6150**、块召回 0.4143→**0.5937**、τ 0.9873、页匹配 0.9615；`统计指标解释2023` 0.314/0.03/4 页→**0.933/0.85/1 页**。
- [x] **B2 分页漂移维持固定版式回退（2026-12-18）**：检查点保留流式稿实验在公开 31 份行位置 0.9561/严格 0.9340、页匹配 1.0，但奖项专利仅 0.6187/0.3384；按所有者决策撤回自动保留接线，`flow_lines` 导致页数不符时仍由页数守护回退固定版式。基准留档 `docs/baselines/20261218_flow_checkpoint_layout_benchmark.md`。
- [x] **B2 流式分节空白衬底/承载段落溢出治理（2026-12-18）**：新增 `section_marks.normalize_pdf2docx_sections`，首次页数守护前压缩空 nextPage 分节承载段落（1pt/固定行距/零段距），并仅删除紧邻分节符、像素校验为近白不透明的衬底图段落；真实附图与非页末空白图保留。奖项专利原始 flow 初稿 17→16 页（删 14、压 15），字符召回 1.0；新增 6 项单测，全量 **1557 passed**。逐 pass 定位确认该样本保真链膨胀点为 `flow_lines`（16→24），端到端仍由页数守护回退固定版式，flow_lines 分页治理继续。详见 `docs/baselines/20261218_flow_blank_spacer_overflow.md`。
- [x] **B2 浮动图与图注成组归位（2026-12-18）**：`restore_image_position` 新增 `_pdf_figure_contexts` / `_restore_figures_with_captions`：每页至多一个图片块时提取图片 bbox、底行优先纵向重叠文字与最近图注（图下 90 pt 内 `图N`/`Figure N`/`Fig. N`，次选图上 60 pt）；按源页顺序与 DOCX 图片段落配对，用归一化文本匹配图注与环绕文字锚点，把「图片 + 图注」整体移到锚点之后（图注在上时顺序相反），支持多页文档与多页各一张图，已就位不重复搬动。单页组合图/多图片块页保守跳过，无图注单图与单节表单多图保持旧逻辑。合成单页、2 页图在第 2 页、2 页两图端到端默认转换页数均守恒（1=1、2=2、2=2）且图注紧邻图片位于图下正文前；新增 `tests/test_figure_caption_position.py` 3 项，相关 4 文件 41 passed，全量 `pytest --ignore=tests/test_frontend_render.py` **1506 passed**（486.88 s），ruff/mypy 通过。详见 `docs/baselines/20261218_flow_figure_caption_ownership.md`；同步 README、DESIGN、CAPABILITY_INVENTORY、INDUSTRY_LEADER_GAP、baselines/README。
- [x] **B2 2–5 层多级表头标记与续页回填（2026-12-19）**：`restore_repeated_table_headers` 从最细列名行向上逐层回溯短分组行，允许相邻层单元格数不增（兼容同格数分组），最多 5 层且必须回溯到首行；列名后同构数据兜底，分组行 ≤30 字/单段/无整句标点；续页缺表头时三层及以上表头整组复制，原首行数据不标记。`tests/test_pdf_table_rebuild.py` 新增 3 项（共 29 项），ruff/format/mypy 通过，全量后端测试 **1598 passed in 392.55s**。详见 `docs/baselines/20261219_multilevel_table_headers.md`；同步 README、CHANGELOG、DESIGN、CAPABILITY_INVENTORY、INDUSTRY_LEADER_GAP、baselines/README。
- [x] **B2 续页无重复表头回填（2026-12-18）**：`restore_repeated_table_headers` 按 body 顺序跟踪换页分节符（排除 `continuous`/`nextColumn`），识别上一表与续页表相邻、列数/列宽一致（5% 容差）、表头最细层与续页首行同构、中间只有空段/页码、续页首行不是已有表头的续表；深拷贝上一表头（单层列名或两层分组+列名）插入续表顶部并标 `w:tblHeader`，原首行数据不再误标；源 PDF 已重复表头不重复插入，中间有正文/列宽不同不猜测，幂等。合成两页续表 PDF 端到端转换：2 表各 4 行，第二表第 0 行 `Name/Qty/Price` 带 `tblHeader`、原首行 `Grape/9/5.1` 不带，页数 2=2；`tests/test_pdf_table_rebuild.py` 新增 4 项（共 26 项），相关回归 31 passed，全量 `pytest --ignore=tests/test_frontend_render.py` 1503 passed，ruff/mypy 通过。详见 `docs/baselines/20261218_flow_continuation_table_headers.md`；同步 README、DESIGN、CAPABILITY_INVENTORY、INDUSTRY_LEADER_GAP、baselines/README。
- [x] **B2 流式正文行内数学片段拆分（2026-12-18）**：`restore_formulas` 不再把夹数学符号的英文叙述段整段转 OMML；新增 `_has_prose_words` + `_inline_math_spans`，以数学符号/上下标/运算符为锚点保守拆出行内片段替换为 `m:oMath`，周围正文保留普通 run 与 `w:pPr`；过滤 URL/百分比/无操作数等式，含超链接/图片/换行段落跳过重建。原始 `math_ph` 草稿（含表格 811 段）：27 个 `looks_like_formula` 命中段中 23 个含英文叙述，改前整段变公式字、改后 17 段拆出 26 个行内 OMML、6 段保持原文；纯公式段仍整段转换。`tests/test_formula_restore.py` 新增 6 项（共 10 项），相关 4 个测试文件 39 passed，全量 `pytest --ignore=tests/test_frontend_render.py` 1499 passed，ruff/format/mypy 通过；默认页数守护回退路径与全量公式指标不变。详见 `docs/baselines/20261218_flow_prose_inline_formulas.md`；同步 DESIGN、CAPABILITY_INVENTORY、baselines/README。
- [x] **B2 固定版式文本框公式转 OMML（2026-12-18）**：页数守护回退固定版式后公式可编辑率为 0；新增 `restore_formulas_fixed_layout`，只遍历 `w:txbxContent` 段落，按段落 `w:rFonts` 数学字体字符占比复用 `is_formula_line`，过滤 `_looks_like_prose`/常见叙述英文词/长度 >80 的文本框，保留 `w:pPr` 与文本框定位并二次核验页数（页数变化则重建无 OMML 固定版式）。默认转换 `math_ph` 可编辑率 **0→0.6596**（62/94 行、142 OMML 对象，页数 14=14；行位置分 0.9342→**0.9502**、严格对齐 0.8616→**0.9329**、块 IoU 0.4736→**0.4846**、τ 0.9878→**0.9907**），5 份 arXiv 数学论文 2534 行汇总 **0.0000→0.1630**，全量 18 份 3189 行 **0.1838**（保留率均 1.0；页数守护前历史流式基线 0.7375/0.7360）。新增 3 项文本框公式回归测试（`tests/test_formula_restore.py`，文件共 4 项），修复 `tools/eval_real_fidelity.py` `docx_text()` 漏读 OMML `m:t` 的评测口径并补 1 条单测；相关 7 个测试文件 **82 passed**（全量初跑 1501 passed / 1 failed 为该评测口径问题，修复后门禁通过）。未采用“固定版式全量转 OMML”和“源 PDF 公式签名全量匹配”（实测复杂公式在固定文本框内重排后重叠、视觉变差，保留原格式优先）。详见 `docs/baselines/20261218_fixed_layout_textbox_omml.md`；同步 DESIGN、CAPABILITY_INVENTORY、INDUSTRY_LEADER_GAP、formula_retention.md/.json、baselines/README。
- [x] **B2 固定版式源 PDF 公式签名与基线上下标重建（2026-12-18）**：固定版式把 LMMath/CMMI/CMSY 映射成 Times New Roman 导致 DOCX 内读不到数学字体；`restore_formulas_fixed_layout(..., source_pdf=...)` 新增源 PDF 数学字体公式签名集合（长度 ≤80、ASCII 签名 ≥4 位、`_looks_like_prose` 不命中、无 `_FIXED_FORMULA_SOURCE_PROSE` 连接词、去空白全文逐字一致才匹配），并读取 run `w:position`/`w:vertAlign` 重建 LaTeX `^{}/_{}` 上下标（仅紧跟字母/数字/希腊字母/右括号/竖线才挂，`= 1` 等抬高数字保持普通文本）；`page_guard._fallback_fixed` 传入源 PDF。全量 18 份含公式样本 3189 行保留率 1.0、可编辑率 **0.1838→0.7212**；5 份数学论文 2534 行 **0.1630→0.7316**（`math_na` 0.9614、`math_ap` 0.7789、`math_ph` 0.6596、`math_pr` 0.6477、`math_st` 0.5678）；`cs_cv_01` 0.0256→0.8974、`cs_cl_02` 0→1.0、`econ_em` 0.3504→0.7033；页数保持 1:1（`math_pr` 40=40、`math_ap` 52=52、`math_na` 37=37、`math_ph` 14=14、`math_st` 20=20），人工渲染对比 `math_pr` 前 4 页无新增错位/重叠。`tests/test_formula_restore.py` 新增 3 项（文件 13 项）；定向 65 passed，全量 `pytest --ignore=tests/test_frontend_render.py` **1509 passed**（394.44 s），ruff format/check/mypy 通过。详见 `docs/baselines/20261218_fixed_layout_source_baseline_formula.md`；同步 README、DESIGN、CAPABILITY_INVENTORY、INDUSTRY_LEADER_GAP、formula_retention.md/.json、baselines/README。
- [x] **B2 固定版式行内数学片段与源 PDF 拆行防护（2026-12-18）**：修复连接词正则裸 `\b` 误伤 `e−at`/`e−as`（要求空白/行首/括号/标点边界）；`_pdf_formula_line_evidence()` 同时返回纯公式签名 keys 与逐字符 `inline_masks`，对同页水平重叠 >1pt 且垂直重叠 >较矮行高 50% 的上下标拆行整组跳过（防止 `1/2∂xx` 分子被拆走）；`restore_formulas_fixed_layout` 新增正文行内片段转换：需源 PDF 行与文本框逐字一致、`raw_text == text`、纯文本 run（`rPr/w:t`）、长度 ≤240、片段源数学字体占比 ≥0.35、长度 2..80、无中文、括号平衡、含字母/希腊字母、边界感知/非数学字体粘连连接词过滤（`∞for` 拒绝），由 `_fixed_span_with_scripts` 保留 `w:position` 上下标生成行内 `m:oMath`，`_rewrite_fixed_paragraph_with_inline_formulas` 保留周围正文 run/`rPr`/`pPr`；无源 PDF 不做行内猜测。全量 18 份 3189 行保留率 1.0、可编辑率 **0.7212→0.7241**；5 份数学 2534 行 **0.7316→0.7352**（`math_ap` 0.7789→0.7802、`math_pr` 0.6477→0.656、其余不变）；行内 OMML 对象数 `math_pr` 677→1316、`math_ph` 142→224、`math_ap` 623→1202；页数 `math_ph` 14=14、`math_pr` 40=40；人工对比 `math_ph` p1/4/8、`math_pr` p4/10 无错位，并据 p4 `½∂xx` 丢分子问题补上拆行防护；几何评测 `math_ph` 行位置 0.9494/严格 0.9306、`math_pr` 0.9230/0.8172，块指标下降为 OMML 文本抽取口径问题。`tests/test_formula_restore.py` 新增/调整 4 项（共 17 项），定向 49 passed；全量 `pytest --ignore=tests/test_frontend_render.py` **1513 passed**（421.62 s），ruff format/check/mypy 通过。详见 `docs/baselines/20261218_fixed_layout_inline_formula.md`；同步 README、DESIGN、CAPABILITY_INVENTORY、INDUSTRY_LEADER_GAP、formula_retention.md/.json、baselines/README。
- [x] **B2 固定版式拆行碎片判定收紧（2026-12-18）**：`_pdf_formula_line_evidence()` 的拆行碎片判定新增“较窄行宽 ≤120pt 且横向重叠 ≥较窄行宽 15%”，修复正常排版行尾轻擦 3–4pt 的正文行被误标碎片、整行跳过行内 OMML 的问题（如 `math_pr` p1 `2∂xxu + |u|γ ˙W ... pathwise...`）；`t`/`i`/`2`/`(e2` 等窄上下标碎片仍整组跳过（`math_pr` p4 `½∂xx` 分子保护保持）。默认转换全量 18 份 3189 行保留率 1.0、可编辑率 **0.7241→0.7247**（`math_pr` 0.656→**0.657**、`econ_em` 0.7033→**0.7059**）；5 份数学 2534 行 **0.7352→0.7356**；行内 OMML 对象数 `math_pr` 1316→**1534**、`math_ap` 1202→**1322**、`math_ph` 224→**238**、`math_st` 367→**409**；页数保持 1:1。`tests/test_formula_restore.py` 新增 1 项（共 18 项），定向 `test_formula_restore.py + test_docs_consistency.py` 24 passed；全量 `pytest --ignore=tests/test_frontend_render.py` **1514 passed**（386.31 s），ruff/mypy 通过。详见 `docs/baselines/20261218_fixed_layout_overlap_ratio.md`；同步 README、DESIGN、CAPABILITY_INVENTORY、INDUSTRY_LEADER_GAP、formula_retention.md/.json、baselines/README。
- [x] **B2 流式页码迁页脚 + OMML 段距归一 + 源行游标限幅（2026-12-18）**：`flow_lines` 匹配源行限制前视 160 行且跨页不超过 2 页（修复重复 DOI 把 cursor 甩到文末）；含 OMML 段落按 `w:t+m:t` 可见文本精配/近似 bigram 匹配后重算段前距与精确行距；源页底部连续页码（≥3 页、固定偏移）在紧跟分节符/文末/重复页眉时从正文移除并迁到 Word 页脚 `PAGE` 域。关闭页数守护纯 flow：`math_ph` 24→**17 页**（源 14，保留 63 个 OMML 段；跳过结构段后按源行重锚消除 TOC 孤立页）、`云计算白皮书2024` 65→**64 页**（移除 53 个正文页码）；`妇女发展纲要` 前 20 页 0.9115/0.8146 无回退。并修复 OMML 近似匹配携带后续表格行、单行公式超大定位行高导致 `mixed_layout` 溢出 2 页的回归。`tests/test_fidelity_flow_lines.py` 新增 6 项（共 28 项）。详见 `docs/baselines/20261218_flow_page_number_omml_cursor.md`。
- [x] **B2 源行匹配与公式基线/缩进治理（2026-12-17）**：`flow_lines.py` 容忍孤立公式碎片匹配（跳过 ≤3 字符短源行、每页最多 4 行）、源行空格补齐、行主基线投票、纯 OMML 段右缩进放宽、细化内部制表符保护；`公共云` 0.7705/0.3938→0.8057/0.5320，`math_pr` 0.3165→0.3230（40/67→40/64 页），`math_ap` 0.4948→0.4998；全量 flow 基线刷新为 **0.5896 / 0.3460**（块 IoU 0.6154、块召回 0.5947、τ 0.9876、页匹配 0.9593），回退项 `math_na`/`math_st`/`mistral`/`数字中国`/`cs_cv_02` 与负实验记录见 `docs/baselines/20261217_flow_source_line_matching.md`。
- [x] **B2 页数一致性守护（2026-12-17）**：新增 `page_guard.py` 与 `build_page_image_docx`；flow 转换后渲染核验页数，不一致自动回退固定版式（定位式可编辑文本），固定版式仍不一致或解析失败则整页原图落版；无 Office/WPS/LibreOffice 时跳过核验并提示安装。全量 flow 基线刷新为 **0.9551 / 0.9290**、块 IoU **0.8100**、块召回 **0.9473**、τ **0.9926**、页匹配 **1.0000**（31/31；此前 0.5896/0.3460/0.6154/0.5947/0.9876/0.9593）；`cs_cl_02` 0.283/0.03/8→10 页→0.971/0.99/8→8 页，`math_pr` 0.323/0.03/40→64 页→0.920/0.79/40→40 页。详见 `docs/baselines/20261217_page_count_guard.md`；同步 README、docs/DESIGN、docs/SCALE_AUDIT、打包.md、build_server.py 使用说明与前端落版选项文案。
- [x] **纯流式锁行：目录条目跳过修复（2026-12-17）**：`flow_lines` 新增 `_is_toc_entry`，跳过 `normalize_toc` 拆出的点前导目录条目，避免目录「标题+页码」前缀命中后文同名图注/正文导致 cursor 跳到几十页之后、中间正文全部失去锁行。回归测试 `test_toc_entry_skip_keeps_later_body_locked`。关闭页数守护实测：`公开-云计算白皮书2024.pdf` 纯 flow 91→**65 页**（源 61；flow_lines 改写 49→354 段），`公开-数字中国发展报告2024.pdf` 纯 flow 68=68 页匹配；其余 7 份公开样本仍漂移，暂不后移页数守护顺序，记录于 `docs/baselines/20261217_flow_toc_cursor_fix.md`。
- [x] **页数核验提速与绿色版瘦身（2026-12-17）**：`OfficeComRunner.count_docx_pages` 走常驻宿主 `count_pages` 动作 + Word/WPS `ComputeStatistics(2)` 直接读取排版页数（16 页专利样本实排 23 页，热调用 1.6 s），失败再回退导出 PDF 数页；新增 2 条单测。`server.spec` 默认不打包 TableFormer（改 `CONVERT_INCLUDE_TABLEFORMER=1` 显式开启）、排除主链路未用的 scipy/pandas、去掉 cv2 视频 ffmpeg DLL，产物 **710.7→332.9 MB**（距 300 MB 差 33 MB，保持离线 OCR/SLANet+ 完整）；打包 exe 冒烟：198 项能力、OCR 中文可检索 PDF、2 页 PDF→Word 2 页。性能单并发 6 基线：100 页切片 **23.79 s** 达标（旧 15.83 s），`arxiv_cs_lg_02` 54 页 74.22 s 超线（图册/矢量密集，固定版式回退）。详见 `docs/baselines/20261217_page_guard_fastcount_and_slim.md`；同步 README、DESIGN、SCALE_AUDIT、打包.md、build_server.py、docs/INDUSTRY_LEADER_GAP.md 与 baselines/README。
- [x] **固定版式落版提速（2026-12-17，遗留性能项）**：`pdf_fixed_layout` 用 `_ImageParts` 缓存图片 SHA1/partname、`_add_picture_run` 用递增 `order` 作为 `docPr` id 绕过 `//@id` 全文扫描、RGB/灰度 PNG 与 JPEG 经 python-docx 头校验后原样入库（无 JFIF 头的灰度 JPEG 自动回退 PNG 重编码）；`map_font` 增加 `lru_cache`。`arxiv_cs_lg_02` 固定版式落版本体 **47.15→12.31 s**，端到端（workers=6）**74.22→42.93–44.05 s**（降约 41%），产物 38.4→33.3 MB，文字/公式/坐标落版不变，页数仍 54 页；100 页切片复测 **25.32 s**（仍 ≤30 s）；定向 71 项、全量 **1474 passed / 2 skipped**（373.95 s），ruff/format/mypy 通过。详见 `docs/baselines/20261217_fixed_layout_fastpath.md`；同步 `docs/baselines/README.md`、`docs/ARCHITECTURE.md`、`docs/INDUSTRY_LEADER_GAP.md`。
- [x] **测试与文档**：定向 `test_layout_mode + test_pdf_fixed_layout` 28 passed；全量 `pytest` **1455 passed / 2 skipped**，Ruff 通过。新增 `docs/baselines/20261217_single_page_multicolumn_fallback.md`，刷新 `layout_iou_flow.json/.md`，同步 `docs/baselines/README.md`、`docs/INDUSTRY_LEADER_GAP.md`、README API 说明与 `todolist.md`。

### 2026-12-17 第五十一轮：数学单栏论文分页治理（精度优先回退强压缩）

- [x] **问题定位与回退**：强压缩（公式碎片行高 6pt、数学段前距清零、行高 1.05 倍封顶）虽把 `math_pr` 73→40 页，但把纵向位置分从 0.330→0.302、多个数学样本块 IoU 拉低 0.05–0.09；整体基线下滑，已停用并删除死代码；公式碎片合并同样导致 `cs_cv_02` 页匹配 1.00→0.92、位置分 0.428→0.409，已停用删除。
- [x] **保留的通用修复**：页内 `nextColumn`/同页空 `nextPage` 分节符降级为 `continuous` 而非删除，保留分节页面属性；仅对数学密集单栏文档启用该治理；缩进放宽仅作用于含数学符号段落，避免普通报告大缩进卡片被拉成负缩进；旋转水印按关键词白名单剥离；相邻重复脚注去重。
- [x] **全量基线**：flow **0.4801 / 0.1692**（上一轮 0.4807 / 0.1707），块 IoU **0.4912**、块召回 **0.4143**、τ 0.9878、页匹配 0.9615；位置分基本持平，块 IoU/召回微升。页数收敛：`math_pr` 73→67、`math_ap` 53→51、`deepseekmath` 47→43、`gpt4` 56→52、`zephyr` 59→56、`mistral` 12→11。
- [x] **测试与文档**：`pytest` **1453 passed / 2 skipped**（341.27 s），Ruff format/check 通过；新增 `docs/baselines/20261217_math_flow_page_guard.md`，刷新 `docs/baselines/layout_iou_flow.json/.md` 并同步 README / GAP / 本文件。

### 2026-12-17 第四十九轮：流式源行锁定通用化（中文报告页）

- [x] **节边距修正**：`flow_lines.py` 缩进改为 `源 x - 所属节左边距`（此前固定减 7.6pt，普通 A4 报告多右移 72pt、行宽溢出多分页）。
- [x] **页首基线对齐**：页首首段之前到分节符全为无文字段落时，复用/插入 1pt 占位空段精确对齐源首行基线（保留图形锚点段，只调 after）；行块级单栏判定改用合并前原始行块，多栏页保持原样。
- [x] **允许重写已有换行段**：通用路径可处理 pdf2docx 已写普通 `w:br` 的段；封面型严格路径保持原策略，`每日时政-12.11` 仍为 **0.8504 / 0.7240 / 3 页**。
- [x] **实测提升（3 页口径）**：`云计算白皮书2024` 0.544→**0.8402**（严格对齐 0.01→0.68）、`数字中国发展报告2024` 0.769→**0.8791**（0.70）、`全国数据资源调查报告2024` 0.330→**0.4486**、`可信数据空间发展报告` 0.903→**0.9073**。
- [x] **全量基线刷新（36 份/31 成功/前 40 页）**：flow **0.4580 / 0.1392**（0.4563/0.1356 → 本次），块 IoU 0.4857、块召回 0.4169、τ 0.9886、页匹配 0.9574；`可信数据空间发展行动计划` 0.864/0.77、`云计算白皮书` 0.726、`数字中国` 0.587。
- [x] **测试/文档**：`tests/test_fidelity_flow_lines.py` 扩为 4 项（节边距、通用路径、已有换行、多栏判定）；同步 `docs/DESIGN.md`、`docs/baselines/README.md`、`docs/INDUSTRY_LEADER_GAP.md`、`docs/baselines/20261216_flow_fidelity_fixes.md`、`docs/baselines/layout_iou_flow.md/.json`。

### 2026-12-17 第四十八轮：全量流式版式基线刷新

- [x] **全量 flow 基线刷新**：36 份公开样本（31 份成功、5 份扫描件跳过，前 40 页）行位置分 **0.4563**、严格对齐 **0.1356**（旧 0.3426 / 0.0716），块 IoU 0.4768、块召回 0.4241、τ 0.9883、页匹配 0.9543；产出 `docs/baselines/layout_iou_flow.json/.md`。
- [x] **文档同步**：`docs/baselines/README.md` §12、`docs/INDUSTRY_LEADER_GAP.md` 当前指标与验收表、`docs/baselines/20261216_flow_fidelity_fixes.md`、本文件。
- [x] **提交**：`decce2c 完善流式版式与公式结构保真`（含公式矩阵/上下叠标、英文空格恢复、字体兜底、受控源行锁定 pass、测试与文档），已推送 `origin/main`。

### 2026-12-16 第四十七轮（进行中）：流式保真确定性修复 + 公式矩阵/上下叠标

- [x] **英文空格恢复**：新增 `fidelity/spaces.py` pass（排在 `text_rescue`/`formula` 前），从源 PDF 文本流恢复 pdf2docx 丢弃的单词间空格；只对去空白后唯一匹配的段落改 `w:t`、保留 run 格式；`tests/test_fidelity_font_spaces.py` 覆盖多 run、歧义跳过、中文不受影响。
- [x] **字体保真兜底**：`fidelity/font.py` 将多行段落残留的 PDF 内部字体名（`CMR10` 等）统一按 `map_font` 重映射，`_KEEP_FONTS` 保护 `Segoe UI Symbol` 等已落成 Word 字体的名字；实测 `公开-arxiv_math_st_01` 3 页片段 0.354→0.4095、页数 6→5；`每日时政` 0.7609 保持不变（中文无空格）。
- [x] **公式结构**：`omml.py` 支持 `array/matrix/pmatrix/bmatrix/Bmatrix/vmatrix/Vmatrix` 矩阵与 `\overset/\underset/\stackrel`；修复 `\\ ` 被间距清洗误删行分隔；5 份 arXiv math 同口径可编辑率 **0.7277→0.7360**，全量 18 份 3189 行 **0.7375**（保留率 1.0000），基线 `docs/baselines/formula_retention.md/.json` 已刷新。
- [x] **流式源行锁定（受控上线）**：新增 `fidelity/flow_lines.py` pass（16 个 pass，排在 `font` 后），按源 PDF 行强制断行 + 字距补偿 + 段前距/缩进重算 + 封面表压缩 + 内嵌图形文本段位置修正；为避免回归，仅对「封面 ≥3 表 + 存在 tab 拼接跨字号段落」的文档启用。`每日时政` 3 页片段 **0.7609/0.4491/3→4 页 → 0.8504/0.7240/3 页**（块召回 0.9836、τ=1.0）；公开样本前 3 页 30 份回归均值 0.4841→0.4843 无退化；新增 `tests/test_fidelity_flow_lines.py`。全量 26 份（40 页）flow 基线待刷新。

### 2026-12-16 第四十六轮（进行中）：P1-1 低成本格式第一批至第三批

- [x] **TSV 互通**：新增 `xlsx→tsv`、`json→tsv`、`tsv→xlsx`、`tsv→json` 四条高保真能力；CSV/TSV 转换器按上下文切换逗号/制表符，JSON 反向生成保留表头。
- [x] **OOXML 别名**：DOCM/DOTX 归一 DOCX，XLSM/XLTX 归一 XLSX，PPTM/PPSX/POTX 归一 PPTX；复用现有转换/Office 链路，不执行宏，输出无宏标准格式。
- [x] **YAML 互通**：新增 `json→yaml`、`yaml→json/csv/xlsx` 四条能力；PyYAML 作为核心依赖，`safe_load` 拒绝任意 Python 对象标签，支持对象数组/二维数组/键值对象表格化。
- [x] **通用 XML 输入**：新增 `xml→json/yaml` 两条能力；属性加 `@`、文本加 `#text`、重复子元素聚合为数组、保留命名空间，并拒绝 DTD 展开放大。
- [x] **计数与文档**：转换能力 164→174、总能力 188→198、源格式 28→31、目标格式 22→24，`high 110→120`；README、能力清单、转换矩阵、架构/测试/目标/差距文档、打包说明、内置使用说明、前端排序与别名同步。
- [x] **回归**：TSV/YAML 批次全量 **1400 passed / 2 skipped**；XML 批次后全量 **1403 passed / 2 skipped**（270.85 s），Ruff format/check 通过。

### 2026-12-16 第四十五轮（进行中）：基准刷新、Office 提示、公式结构修复（1392 passed）

- [x] **B0 基准第一轮**：专利样本 16/16 页、字符召回 0.9954、3-gram 0.9759、τ=1.0；18 份公开 flow 样本行位置分 0.3136、τ=0.9735；表格冒烟 CER 0.14%、结构一致率 100%；911 页全量 228.54s/180.18MB。报告：`docs/baselines/20261216_editable_flow_refresh.md`。
- [x] **B1 Office 提示**：新增统一安装引导，覆盖 Office→PDF/图片、混合合并、Word/PPT 真合并；README、打包说明、内置使用说明和测试同步。
- [x] **B2 公式修复第一批**：公式 OMML pass 移到文字兜底之后；公式遍历正文+表格单元格；新增 pass 顺序和表格公式回归测试。
- [x] **B2 表注归属第一批**：文字兜底保留源行字号/坐标；末单元格后的明显小字或“注/Source”标记按表后正文插入并恢复字号，同字号单元格续行仍留在格内；新增 2 条回归，合成“图—图注—表—表注”探针顺序正确。
- [x] **B2 跨页表头引擎覆盖**：`table_header` 从仅 pdf2docx 改为双引擎适用；3 页 42 行规则长表拆出的两张续表均标记 `tblHeader`，新增保真架构契约测试。
- [x] **B2 评测同页口径**：`eval_layout_iou --max-pages` 改为转换前物理截断，JSON 记录 `original_pages`；3 页冒烟不再转换几十页全文，新增截断单测。
- [x] **B2 公式保留率指标**：新增 `tools/eval_formula_retention.py`（数学字体/`looks_like_formula` 候选、字符 bigram 覆盖、OMML 可编辑判定）与 5 条单测；5 份 arXiv 数学论文全文 2534 条公式行保留率 1.0000、可编辑率 0.6275，基线写入 `docs/baselines/formula_retention.md/.json`。
- [x] **B2 公开 flow 基线刷新**：评测同页截断后复跑 18 份、前 15 页：行位置分 0.3087、严格对齐 0.0238、块 IoU 0.4584、块召回 0.3673、τ 0.9665、页匹配 1.0000；2 份样本触发 pdf2docx 表格 `IndexError` 后由逐页兜底成功。
- [x] **B2 公式 OCR 兜底（pix2tex）**：新增 `formula_ocr` pass（排在 `formula` 之后）：整段签名一致的公式段整段转 OMML；pdf2docx 把正文+公式并段时按去空白文本精确匹配只把公式片段转行内 `m:oMath`、正文保留普通 run。精度门禁：命令白名单、OMML 可见文本 bigram 覆盖 ≥ 0.6、长度膨胀上限 max(3×,+12)、`\leftarrow` 负号纠错、正文行不送 OCR、同一行框只 OCR 一次、单文档上限 300 次、pix2tex 未装跳过。`omml.py` 新增 `sanitize_latex`（清理样式/重音/定界符命令、`\sp`/`\sb` 与转义花括号、嵌套花括号折叠）、上下标递归解析、约 60 个符号命令映射。5 份 arXiv 数学论文可编辑率 **0.6275 → 0.7277**（ap/na/ph/pr/st 全部提升），保留率仍 1.0000；新增 `tests/test_formula_ocr_pass.py` 与 `test_omml`/`test_fidelity_architecture` 回归。
- [ ] **B2 继续**：双栏公式碎片、OCR 支持矩阵/`\stackrel` 等结构与 PDF 字号/基线信息辅助公式还原；单页相邻多图共享图注组合图已于 2026-12-18 落地；真正文字环绕进一步攻坚。（续页无重复表头回填、浮动图与图注成组归位、正文段落里的行内数学片段拆分已于 2026-12-18 落地，见上）
- [ ] **P1-1～P1-5**：按当前执行批次清单推进。
- [x] **回归**：表注归属后全量 **1405 passed / 2 skipped**（253.64 s）；表头引擎范围修复后 **1406 passed / 2 skipped**（269.51 s）；评测同页截断后 **1407 passed / 2 skipped**（272.72 s）；公式保留率指标后 **1412 passed / 2 skipped**（261.31 s）；公式 OCR 兜底后 **1428 passed / 2 skipped**（289.36 s）；专利样本仍为 16/16 页、字符召回 0.9954、τ=1.000。

### 2026-12-16 第四十四轮：打包说明同步门禁（1388 passed）

- [x] **问题收口**：针对打包内置 `使用说明.txt`、README 与本地 `打包.md` 未随 RAW/P2 收口同步的问题，补齐可选 `.[raw]` 安装命令、RAW 打包条件、JXL/CMYK/HDR 不做口径。
- [x] **自动门禁**：`tests/test_docs_consistency.py` 新增打包说明断言，要求 README 与 `build_server.INSTRUCTIONS` 同步可选依赖和明确不做的格式范围；`docs/TEST_DESIGN.md` 增加 QC-06 交付文档一致性节点。
- [x] **回归**：全量 **1388 passed / 2 skipped**（296.36 s），ruff 通过。

### 2026-12-16 第四十三轮：P2 收口（JXL/CMYK/HDR 明确不做）

- [x] **范围收口**：所有者确认 P2 剩余项 JXL、CMYK 印刷链路、HDR 不再实施，不再保留待评估/暂缓项。
- [x] **残留检查**：全仓检查代码/配置/锁文件，未发现 JXL、CMYK、HDR 的部分实现、依赖或能力注册；`color_mode=cmyk` 仍被参数校验明确拒绝。
- [x] **文档同步**：PROJECT_GOALS/FORMAT_EXPANSION_PLAN/CAPABILITY_INVENTORY/DESIGN/todolist 统一标记为明确不做并移除待评估表述；能力矩阵保持 164 转换 / 188 总能力不变。

### 2026-12-16 第四十二轮：P2 第二批 相机 RAW 只读解码（1387 passed）

- [x] **RAW 读取**：`image_support.py` 统一入口按扩展名识别 CR2/CR3/NRW/ARW/DNG/ORF/RW2/RAF/PEF/SRW/X3F 等相机 RAW，用可选依赖 `rawpy`/LibRaw 解码为全尺寸 sRGB 8-bit（相机白平衡 + 去马赛克，`half_size=False`）；缺 rawpy 时报明确安装提示。
- [x] **能力矩阵**：扩展名归一为 `raw`；RAW → PNG/JPG/BMP/TIFF/WEBP/GIF/ICO/AVIF/HEIC/PDF 共 10 条（全部高保真，非无损）；转换能力 154→164，总能力 178→188，源格式 27→28，目标格式保持 22；质量 `high 110 / lossless 37 / best_effort 17`。
- [x] **打包/许可**：`pyproject.toml` 新增可选 `raw = ["rawpy>=0.28,<0.29"]`；`server.spec` 仅在已安装 rawpy 时 `collect_all("rawpy")`，默认绿色版不强制纳入；文档注明 rawpy MIT + LibRaw LGPL-2.1 再分发义务。
- [x] **测试**：新增 3 条（RAW 注册与别名、缺失依赖提示、真实公开样本 PNG 逐字节一致 + JPG/TIFF/AVIF/HEIC/PDF 输出）；公开样本 kodak_dc50.kdc / iss030e122639.NEF 实测；全量 **1387 passed / 2 skipped**。
- [x] **文档**：README/ARCHITECTURE/PROJECT_GOALS/FORMAT_EXPANSION_PLAN/CAPABILITY_INVENTORY/CONVERSION_MATRIX/TEST_DESIGN/INDUSTRY_LEADER_GAP/打包.md/build_server 说明同步；前端 core.js 别名与图片源集合加入 RAW。

### 2026-12-16 第四十一轮：P2 第一批 AVIF/HEIC 编解码与 PSD 合并图（1382 passed）

- [x] **AVIF**：Pillow 13.0.0 内置 libavif 1.4.2（要求 Pillow >= 11.3），零新增依赖；AVIF ↔ 8 种栅格 + PDF，支持质量/目标体积/透明/ICC/EXIF/动图/色度采样。
- [x] **HEIC 写出**：复用已打包的 pillow-heif 1.8.1 + x265 编码器；`heic_encode` 探针在缺编码器时标不可用给原因；HEIC ↔ 8 种栅格 + PDF。
- [x] **PSD 合并图**：Pillow 原生读取合成图，PSD → 9 种栅格 + PDF；`PillowImageConverter` 与 `ImageToPdfConverter` 对 PSD 单帧处理，不解析图层、不触发 `ImageSequence` seek 图层。
- [x] **格式矩阵**：9 种栅格格式两两互转 72 方向 + PSD 10 方向；转换能力 120→154，总能力 144→178，源格式 25→27，目标格式 20→22；质量 `high 100 / lossless 37 / best_effort 17`。
- [x] **评估记录（已由后续轮次收口）**：RAW 已于第四十二轮以可选 `raw` extra 落地；JXL（GPL-3.0 阻塞）、CMYK 印刷链路（无可再分发 ICC）、HDR 已于第四十三轮明确不做；见 `docs/FORMAT_EXPANSION_PLAN.md` §8.4。
- [x] **测试**：新增 6 条（AVIF/HEIC 透明/ICC/EXIF/动图/体积、PSD 合并图/PDF、文件头校验、注册表完整性）；全量 **1382 passed / 2 skipped**（314.22 s），ruff/mypy 全绿。
- [x] **文档**：PROJECT_GOALS/FORMAT_EXPANSION_PLAN/ARCHITECTURE/DESIGN/TEST_DESIGN/CAPABILITY_INVENTORY/CONVERSION_MATRIX/README/INDUSTRY_LEADER_GAP/打包.md/build_server 说明同步；前端 core.js v7。

### 2026-12-16 第四十轮：图片导出与像素格式 P1（1374 passed）

- [x] **像素格式**：黑白二值（1-bit）、调色板颜色数与抖动（先建调色板再量化，抖动开关输出可区分）。
- [x] **编码与位深**：TIFF none/LZW/ZIP/CCITT G4；16-bit PNG/TIFF（内置纯 Python 16-bit 编码器；灰度保留真实 16-bit，RGB/RGBA 由 8-bit 提升，其他目标降级 8-bit）。
- [x] **多帧与图标**：多页 TIFF、GIF/WebP 动图保留或首帧、ICO 多尺寸（16–256）。
- [x] **ICC 色彩管理**：内嵌 sRGB / Display P3 / Adobe RGB ICC v2 profile（纯 Python 生成，不依赖系统文件），支持 keep/strip/转换；仅 JPG/PNG/WebP/TIFF 的 RGB/RGBA 输出生效。
- [x] **全链路**：`ImageExportOptions` 新字段 + 校验、API Form 参数、任务 JSON/SQLite 持久化、前端高级面板（app 49 / style 49 / core 6）。
- [x] **测试**：新增 19 条（P1 像素/编码/多帧/ICC/校验/API 端到端）；全量 **1374 passed / 2 skipped**（293.26 s）。
- [x] **文档**：PROJECT_GOALS/FORMAT_EXPANSION_PLAN/ARCHITECTURE/TEST_DESIGN/CAPABILITY_INVENTORY/CONVERSION_MATRIX/README/INDUSTRY_LEADER_GAP/build_server 说明同步。

### 2026-12-16 第三十九轮：图片导出与像素格式 P0（1355 passed）

- [x] **格式矩阵**：GIF/ICO 加入图片互转，7 种格式 42 个方向 + HEIC → 7 种栅格图；转换能力 96→120，总能力 120→144。
- [x] **像素格式与导出选项**：`ImageExportOptions` 全链路（任务持久化 / API Form / 转换器），支持质量/目标体积、
      最大宽高、DPI、旋转翻转、透明与背景色、RGB/RGBA/灰度/索引色、JPG 色度采样、元数据 strip/safe/keep、6 个场景预设。
- [x] **前端**：「图片导出与像素格式」高级面板（折叠、批量生效、预设联动、自定义底色）；缓存版本 app 48/core 6/style 48。
- [x] **测试**：新增 19 条（GIF/ICO、像素选项、目标体积、EXIF/GPS、API 校验与端到端、前端接线）；全量 **1355 passed / 2 skipped**（284.40 s）。
- [x] **文档**：PROJECT_GOALS/FORMAT_EXPANSION_PLAN/TEST_DESIGN/CAPABILITY_INVENTORY/CONVERSION_MATRIX/ARCHITECTURE/DESIGN/INDUSTRY_LEADER_GAP/build_server 说明同步；能力门禁更新为 120 转换 / 144 总 / 25→20。

### 2026-12-16 第三十八轮：移除安装版，仅保留绿色版（1336 passed）

- [x] **删除安装版代码与产物**：`build_installer.ps1`、`installer/convert-tool.iss`、`installer/ChineseSimplified.isl`、本地 `dist/installer/`。
- [x] **Release 流程**：`.github/workflows/release.yml` 去掉 Inno Setup 安装/构建与安装包产物，只发布绿色版 zip + SHA256，Release 文案改为绿色免安装说明。
- [x] **说明与文档**：`build_server.py` 生成的 `使用说明.txt` 标明「绿色免安装版」并移除安装包建议；README 与 `打包.md` 删除安装包章节；
      `docs/INDUSTRY_LEADER_GAP.md` 改为仅绿色版规划，顺带修正质量分布 63/16/17、三个 Tab；零散「安装包」措辞改为绿色版分发包；历史记录标注已移除。
- [x] **自动门禁**：`test_docs_consistency.py` 新增安装版彻底移除断言，并把 24 源/18 目标格式数纳入能力数量门禁。
- [x] **验证**：全量 **1336 passed / 2 skipped**（285.70 s）；ruff check/format、mypy 162 源文件全绿。

### 2026-12-16 第三十七轮：系统性一致性审计 + 文档门禁（1335 passed）

- [x] **新增自动门禁** `tests/test_docs_consistency.py`（4 条）：能力数量与质量分布对照实测、README/ARCHITECTURE
      端点表对照 `routers.py`、运行时环境变量对照 DESIGN 完整参考、活跃文档无已下线功能残留。
- [x] **修复漂移**：README 端点表改为与路由一致的 15 行（`{task_id}`），去掉重复句，OCR 依赖补 Windows OCR；
      DESIGN OCR 优先级补 Windows OCR 并补齐 22 个缺失环境变量 + `LIBREOFFICE_PATH`；
      CONVERSION_MATRIX §6.1 由 77 条改写为 96 条分组，修正 HTML→PDF、Office 导出、PDF 大纲、块级编辑、旧格式等过时状态；
      CAPABILITY_INVENTORY 质量分布 64/16/16 → 63/16/17，§5.3 改为块级编辑已落地，删除“未提交 GitHub”错误说明；
      ARCHITECTURE 去掉易漂移的源码行数。
- [x] **验证**：门禁 4 passed；全量 **1335 passed / 2 skipped**（269.85 s）；ruff check/format、mypy 162 源文件全绿。

### 2026-12-16 第三十六轮：下线「文档解析」前后端（可恢复，1331 passed）

- [x] **决定**：用户确认「文档解析」输出质量差（表格占位、扫描件不 OCR、公式/图片仅标记）
      且与「格式转换」的可编辑输出重复，要求连同代码整体下线，后续需要时经 git 恢复。
- [x] **后端下线**：删除 `ParseDocumentUseCase`、`ExportUnderstandingDocxUseCase`、
      `infrastructure/understanding/`（启发式 / DOCX / HTTP provider）与领域 `InsightKind` /
      `DocumentInsight` / `DocumentUnderstanding` / `DocumentUnderstandingProvider`；清理 DTO、
      Schema、`/api/understand` 与 `/api/understand/export` 路由、依赖视图、组合根装配、
      `Settings.understanding_*` 配置与 `kind="understanding"` 能力项。保留 `DocumentAnalysis`
      与 `/api/ocr/analyze`；`validate_external_endpoint` 继续用于公式模型端点校验。
- [x] **前端下线**：移除「文档解析」页签与面板、`web/app.js` 解析/导出逻辑与事件、
      `core.js` 的 `understanding` 标签、对应样式；缓存版本 46→47（core 4→5）。
- [x] **测试**：删除 `test_understanding*.py`、`test_http_understanding.py`、`test_http_transport.py`；
      更新 ASGI / 端点依赖 / 前端渲染与能力契约测试；新增「无解析入口残留」「路由不存在」回归断言。
      能力矩阵 121→120（96 转换 + 23 操作 + 1 OCR），HTTP 端点 17→15。
      全量 **1331 passed / 2 skipped**（303.96 s），ruff check/format、mypy 162 源文件全绿。
- [x] **文档同步**：README、ARCHITECTURE、DESIGN、CAPABILITY_INVENTORY、CONVERSION_MATRIX、
      TEST_DESIGN、PRODUCT_ROADMAP、PROJECT_GOALS、INDUSTRY_LEADER_GAP、LAYOUT_FEASIBILITY、
      FORMAT_EXPANSION_PLAN、baselines §21.10、本文件；FORMAT_EXPANSION_PLAN 保留历史定位并标注已下线。
      打包配套的 `使用说明.txt`（`build_server.py` 生成）同步为 **120 项能力 / 三个页签 / 14 条 Office 依赖说明 /
      打包版不含公式模型**，README 打包产物列表补 `使用说明.txt`，并加回归断言。
- [x] **恢复方式**：`git revert <本次提交>` 或从 `37f758d` 及更早历史取回完整实现与测试。

### 2026-12-15 第二十六轮：表格结构指标落地 + 界面标题纠偏

- [x] **指标 4 的后半句补齐**：`tools/eval_table_cer.py` 除 cell CER 外，新出「单元格 F1」
  （precision / recall / F1，两侧只数有信息格：≥2 字且非纯数字）与「结构一致率」
  （真值取该页贡献单元格最多的表的 `(行数, 列数)`，完全相等才算对；**一页多表不计入**，
  避免拿单张预测去比其中一张）。实测 5 份文档 / 10 页 / 3 档劣化：
  **CER 0.49% / 0.45% / 0.48%，F1 0.9607 / 0.9627 / 0.9607，结构一致率 77.78%（7/9）**。
- [x] **结构短板的成因逐页查清**：p38 表带带进正文尾巴与表题（12×4 vs 真值 10×4）、
  全国 p17 是两层表头（真值把分组格算一列，13×3 vs 13×2）。
- [x] **两处口径修正（别拿检测噪声当结构误差）**：真值与预测的**全空行/全空列**先去掉
  再比行列数——`find_tables` 会把版面留白认成「最左一列空列」（云计算 p60 真值 2×4，
  第 0 列整列空，我们 2×3 内容一格不差），此前白扣一页；一页多表的页不计入。
- [x] **三个规则侧改法试过并回退（都留了实测数字）**：
  ① 把窄短单块也当段落尾巴剥（结构 12×4 → 10×4 对了，但多行格框与 OCR 逐行块错位，
  「射电望远镜…」拼进上一行，该页 CER 0.35% → 5.24%，全表 0.49% → 1.39%，回退）；
  ② 格内换行合并（10 页零触发，无证据的复杂度，删）；
  ③ 按行列边界分配文字（单行表等价，p38 仍 5.24%，说明是模型行框错一行，不是分配算法）。
  结论写进 `docs/baselines/README.md` §16：结构要涨只能换更强结构模型（TableFormer
  TEDS 93.6 / 177 MB 或 SLANet 更强变体），规则侧调阈值只会得到「结构对、字错」的假达标。
- [x] **界面标题纠偏（用户指出）**：「文档操作」页签的卡片标题还写着「PDF 文档操作」，
  与实际能力（Word/PPT/Excel/图片混合合并、Word/PPT 真合并、多图合成）不符。改成
  「文档操作」并把副标题写清混排与出图两种出口；顶部副标题补 Markdown。
- [x] **同类过时文案一并修**：`README.md` 里重复的一条「文档操作（17 项 / 6 类）」删除并合并为
  「22 项 / 7 类」（补上「图片处理」类）；`docs/ARCHITECTURE.md` 的「17 项操作」「21 项文档操作」
  「17 项，按 6 类分组」改为 22 项 / 7 类，并在 §4.5 表补 `merge_documents` /
  `merge_documents_images` / `merge_word` / `merge_presentations` / `image_collage` 五行；
  `INDUSTRY_LEADER_GAP.md` 的「119 项能力 / 1226 测试 / 17 项复合」改为 120 / 1240 / 22 项复合。
- [x] **测试**：`tests/test_table_cer_metrics.py` 7 → 9 条（数值噪声不计假阳性、
  `informative_cell` 边界、拆分格 precision 0.5 且 F1 落在 0.6–0.7）；
  `tests/test_learned_table.py` 新增一条「段落尾巴**刻意不剥**」的反向护栏，
  把上面第 ① 条的教训钉住，防止以后有人再把它当 bug 修掉。
- [x] 文档：`docs/baselines/README.md` 新增 §16（口径 + 三档数字 + 三页成因 + 三条回退记录）、
  `table_cer.json` / `table_cer.md` 重跑覆盖。

### 2026-12-16 第三十五轮：文档容器坏输入 + 缺失源文件 + CSV/JSON 控制字符（1382 passed）

- [x] **继续探测坏输入暴露的问题**：
      ① docx→txt 直接抛 `PackageNotFoundError`（带临时路径），docx→md/html 的中文
      `ConversionError` 里仍夹着临时路径；
      ② xlsx→csv/json/html/xml 抛英文 `BadZipFile: File is not a zip file`；
      ③ 缺失源文件时 md/html/txt/csv/json/epub/cbz/docx/xlsx 等转换器直接抛带服务器
      路径的 `FileNotFoundError` / `PackageNotFoundError`；
      ④ CSV/JSON 含 NUL 等控制字符时 `csv→xlsx` 抛 `IllegalCharacterError`。
- [x] **修法**：
      ① `input_guard.py` 增加 `container_error`、`load_docx_document`、`load_spreadsheet`
      （缺失/空/损坏统一成带文件名的中文 `ConversionError`，不回显临时路径），
      docx_markup、text（docx→txt）、docx_pdf 内置渲染与 spreadsheet 系列全部改走；
      ② 新增 `SourceCheckedConverter` 并在 `factory.register()` 统一包装所有 96 条能力：
      进入转换器前检查源文件存在；对 docx/xlsx/pptx 额外校验非空且是合法 ZIP，
      坏容器不送进 WPS/Office COM（避免弹窗、超时与英文 COM 报错）；runner 保留原始
      上传文件名用于缺失提示；
      ③ `text.py` 的 `xml_compatible` 公开复用，csv→xlsx 与 json→xlsx 写单元格前
      剔除 XML 1.0 非法控制字符（保留 tab/换行/回车）。
- [x] **测试**：`tests/test_corrupt_inputs.py` 36 → 65 条（新增 docx/xlsx 空与垃圾输入、
      docx/xlsx/pptx→pdf/png 坏容器拦截、CSV/JSON 控制字符净化、runner 缺失源文件）。
      全量 **1382 passed / 2 skipped**（258.8 s）；ruff check/format、mypy 168 源文件全过。
- [x] **文档**：`docs/baselines/README.md` §21.9、`ARCHITECTURE.md`、`INDUSTRY_LEADER_GAP.md`、
      `FORMAT_EXPANSION_PLAN.md`、`todolist.md` 同步。

### 2026-12-16 第三十四轮：损坏/空输入的错误契约（1353 passed）

- [x] **抓出的问题**：非 Office 转换器对损坏/空文件直接抛第三方原生异常——
      图片抛 Pillow 的英文 `UnidentifiedImageError`/`OSError`，PDF 抛 PyMuPDF 的
      `EmptyFileError`/`FileDataError`，且异常文本里带服务器临时路径；
      截断 PNG 走 `png→pdf` 原图直嵌时还会在 PyMuPDF 绑定层抛 `FzErrorFormat`
      （`FzErrorBase` 继承链独立于高层 `RuntimeError`，容易漏网）。
- [x] **统一守卫**（新增 `converters/input_guard.py`）：`image_errors(path)` /
      `pdf_errors(path)` 上下文管理器与 `guard_image` / `guard_pdf` 装饰器，
      把文件/解码类异常翻译成带源文件名的中文 `ConversionError`：
      空 PDF「PDF 文件为空」、损坏 PDF「无法打开 PDF：文件可能已损坏或不是有效的 PDF」、
      损坏图片「无法读取图片：文件为空、已损坏或不是有效的图片」；
      `DomainError`（含取消信号）原样放行；只捕获 `OSError/ValueError/RuntimeError/
      EOFError/SyntaxError/PIL.DecompressionBombError/PyMuPDF FzErrorBase`，
      不吞 `KeyError/AttributeError/NameError` 等编程错误；PDF 兜底消息把源路径脱敏并截断。
- [x] **落点**：`image_support.open_image` 同步改抛中文 `ConversionError`（保留 HEIF 缺依赖的
      专属提示）；`image.py`、`image_formats.py`、`image_table.py`、`pdf.py`、
      `pdf_markdown.py`、`pdf_html.py`、`pdf_xml.py`、`pdf_rtf.py`、`pdf_pptx.py`、
      `table.py::PdfToXlsxConverter` 的 `convert` 全部加装饰器。
- [x] **测试**：新增 `tests/test_corrupt_inputs.py` 36 条——5 种图片能力 × 空/垃圾、
      11 种 PDF 能力 × 空/垃圾、截断 PNG→PDF、取消信号保留、缺文件提示、
      编程错误不被伪装；消息均校验不含临时目录路径。
- [x] **边界**：纯文本类输入（html/md/txt/eml）对垃圾字节按普通文本宽松处理，不报错，
      属预期行为。
- [x] **回归与文档**：全量 **1353 passed / 2 skipped**（251.3 s），ruff check/format、
      mypy 168 源文件全过；`docs/baselines/README.md` §21.8、`ARCHITECTURE.md`、
      `INDUSTRY_LEADER_GAP.md`、`FORMAT_EXPANSION_PLAN.md`、`todolist.md` 同步。

### 2026-12-16 第三十三轮：矩阵加结构断言 + 表格截图双遍 OCR（1317 passed）

- [x] **矩阵补强**（`tools/eval_format_matrix.py`）：
      ① 结构断言：`pdf→png/jpg/tiff/jp2` 输出页/帧数须等于源 PDF 页数（ZIP 图片数或多帧 TIFF
      帧数）、`image→pdf` 页数须等于源图帧数、`表格截图→xlsx` 须至少 2 行×2 列；
      ② 表格截图真值 `TABLE_SHOT_CELLS`（25 格）按字符召回计分，不再只校验 xlsx 能打开。
      复跑结果：**96 条 pass 95 / warn 1 / fail 0**，84 条可比样本均值 **0.9989**、最低 0.9828。
- [x] **抓出并修复的精度缺陷**：1x OCR 在 PNG/BMP/TIFF/HEIC 表格截图上漏掉单字序号格「3」
      （24/25 格，召回 0.989；JPG/WebP 因压缩差异反而检出）。
      修法：`converters/image_table.py` 增加 1.5x 二次识别（`_upscaled_png`，放大后最长边
      >6000 放弃补漏）+ `merge_ocr_lines` 按框重叠合并（同格取更完整文本、一个二次框压多个
      主框时保守跳过、坐标除回原图尺度）；`tables/image_table.py` 的 `normalize_text` 同时
      去除「数字/字母 ↔ 中文」OCR 空隙（`100 页`→`100页`，纯英文空格保留）。
      效果：6 种截图格式 0.989 → **全部 1.0000**（25/25 格），单张耗时约 1.4–3.4 s。
- [x] **单测**：`tests/test_eval_format_matrix.py`（11 条：RTF GBK 解码与 fonttbl 剔除、
      Markdown 真值规则、docx 只取正文、CSV/HTML/EPUB 口径、validate、页/帧结构断言、
      表格尺寸断言、基线 JSON/MD 一致且 fail=0）；`tests/test_image_table.py` 增
      normalize 边界、合并补漏/去重/多框跳过、识别双遍放大（假引擎按图宽缩放坐标）。
- [x] **回归与文档**：全量 **1317 passed / 2 skipped**（251.6 s），ruff check/format、mypy
      167 源文件全过；`docs/baselines/README.md` §21.2–21.7、`format_matrix.json/.md`、
      `INDUSTRY_LEADER_GAP.md` §11、`ARCHITECTURE.md` 4.1、`todolist.md` 同步。

### 2026-12-16 第三十二轮：全能力格式矩阵 + 非 PDF 语料 56 份（96 条 pass 95 / fail 0）

- [x] **补非 PDF 语料**（`tools/fetch_format_corpus.py`，落在 `tests/测试文件/`，已 gitignore 不入库）：
      公开下载 28 份（15 份 gov.cn 预算/决算/许可证式样、10 份 Apache POI test-data、Gutenberg
      epub/txt、交通部网页）+ 合成 28 份（md/csv/json/xml/txt/html/rtf/odt/eml/epub/cbz、
      docx/xlsx/pptx、7 种图片样张、6 张表格截图），共 **56 份**；清单与 sha256 记
      `format_corpus.local.json`。
- [x] **全能力端到端矩阵**（`tools/eval_format_matrix.py`）：遍历 96 条能力、每对最多 3 份样本，
      校验输出有效性 + 字符多重集召回。最终 **96 条：pass 95 / warn 1 / fail 0 / 无样本 0**，
      78 条可比召回样本均值 **0.9988**、最低 **0.9828**；唯一 warn 是 `pdf→xlsx`（目标只承载表格，
      标题/图注 20 字天然不在 XLSX 里）；`pptx→pdf` POI 页脚演示为本机 WPS 把文字栅格化的
      环境行为（JSON 标 `note`，不计召回）。
- [x] **修掉的真实缺陷**：
      ①`webp→pdf` FzErrorFormat → 非直嵌容器先 Pillow 转 PNG 位流；
      ②`odt→pdf` 被本机 WPS COM 打开 `.odt` 挂起（180 s 超时）→ 新建 `converters/odt_pdf.py`
      （LibreOffice → 仅真 Microsoft Word COM，`office_com._progid_is_wps` 读 `CLSID\LocalServer32`
      路径 → `content.xml` 转 python-docx 内置排版），`merge.py` 真合并 `.odt` 分支同改；
      ③`xlsx→html` 首行合并区 `MergedCell` 无 `column_letter` 崩溃 → `get_column_letter`；
      ④整站 HTML→PDF 被 `<link>/<style>/<script>` 截断（0.2821）→ Story 前 `_sanitize_html` 变 1.0；
      ⑤`html_to_text` 计入 `display:none` 重复附件列表与 `<title>` → 跳过隐藏块、评测去 `<head>`；
      ⑥`xlsx→json` 多表静默丢表 → 单表数组 / 多表 `{表名: 二维数组}`（CSV 仍单表并写进文档）；
      ⑦仅页眉 docx 转出空文件 → `docx→txt` 带页眉页脚，正文为空时 md/html 兜底。
- [x] **评测口径修正**：docx 真值只取正文；CSV 按单元格；Markdown 真值只留字母数字+汉字
      （去语法/链接/围栏语言名）；EPUB 跳 `nav/toc` 与 `<head><title>`；RTF 按 `\ansicpg`
      解码 `\'xx`（936→GBK）并删 `\fonttbl` 等组（`pdf→rtf` 0.6392→1.0）；图片表格只取
      「表格」截图并补 heic。
- [x] **测试**：新增 `tests/test_odt_pdf.py` 5 条，扩展 `test_html_text_pdf` / `test_image_formats` /
      `test_office_com` / `test_converters`；全量 **1303 passed / 2 skipped**（258.9 s），
      ruff check/format 全绿、mypy **167 源文件**无问题。
- [x] **文档同步**：`docs/baselines/README.md` 新增 §21（语料/矩阵/结果/缺陷前后数字/口径/边界）；
      `format_matrix.json/.md` 产物；`INDUSTRY_LEADER_GAP.md` 指标 1 改实测口径
      （无套件 84/96=87.5%，12 条依赖外部引擎，`odt→pdf` 已移出；装 WPS 96/96）并新增 §11；
      `docs/ARCHITECTURE.md` 4.1/4.2/4.3 映射与 §8 计数；`docs/DESIGN.md` 减少依赖段；
      `README.md` 能力概览补 ODT 例外与 JSON/CSV 口径。

### 2026-12-16 第三十一轮：竖排表头 pass + 语料扩到 52 份（指标 3 达标）

- [x] **新增保真链 pass `vertical_text`**（第 14 个 pass，`fidelity/vertical_text.py`）：表格里
      90° 竖排的表头（「组织考生入场」「检查条形码粘贴情况」）在文本层是逐字成行（`dir=(0,1)`），
      pdf2docx 只排行 → 整块丢失。按同列 x（<4 pt）与纵向间隙（≤4 pt）把单字拼回词，
      只认 4–30 字纯中文块，已在产物里的不补，锚点取该页竖排块上方最近一行，
      在锚点段落后插 1×1 表格 + `w:textDirection=tbRlV`（Word 里渲染成竖排条）。
      不限页型（标注为 form 的页也可能走正文引擎），产物无正文段落时自动跳过。
- [x] **效果**：四/六级监考规程 0.9852/0.9859 → **0.9979/0.9986**；全量 52 份文本层
      均值 **0.9989 → 0.9995**、最低 **0.9852 → 0.9936**，正文口径 **0.9996 / 0.9941**。
- [x] **语料扩容**：新增 4 篇 arXiv 论文（`公开-arxiv_mistral7b_01` 9 页、`gpt4_01` 100 页、
      `deepseekmath_01` 30 页、`zephyr_01` 48 页）+ 国家统计局《2025年国民经济和社会发展统计公报》
      → 文本层样本 **52 份 ≥ 50 份目标达成**；均值 0.9995 ≥ 0.999 目标达成。
      4 篇新论文中 3 篇 1.0、gpt4_01 0.9999（之前没见过的文档均未掉分）。
- [x] **测试**：`tests/test_vertical_text.py` 6 条（恢复为旋转单元格、不重复、短列忽略、
      无正文段落不动、两种表头参数化）。全量 **1290 passed / 2 skipped**，mypy 166 源文件。
- [x] **文档同步**：`docs/baselines/README.md` §3（52 份/0.9995）+ §20.5 竖排表头；
      `docs/DESIGN.md` 新增 `vertical_text` 规则表；`INDUSTRY_LEADER_GAP.md` 指标 3 → 达标。

### 2026-12-16 第三十轮：页眉页脚提升 + 重复句补齐（召回 0.9989 / 正文口径 0.9990）

- [x] **逐字核对最差 4 份样本，发现两个此前没识别的失败模式**（都不是引擎丢字）：
      ①每页重复画的页眉页脚被 pdf2docx 要么留一堆、要么去重成一句突兀地插在文档中间；
      ②「同一句话源里出现两次、产物只剩一次」——12-gram 命中率永远是 1.0，兜底 pass 天生看不见。
- [x] **新增保真链 pass `page_header`**（第 13 个 pass，`fidelity/page_header.py`）：每页取首行/末行
      做候选（不按顶部 15% 带区切，正文首行常在 70–100 pt 会误判成页眉），同一文本（数字归一成 `#`）
      覆盖 ≥60% 页面且 ≥3 页才算重复带，纯页码不搬，正文同文段落数须 2 ≤ n ≤ 页数+1，
      搬进 `w:hdr`/`w:ftr` 第一段并沿用原字号，只处理单分节。顺序排在 `text_rescue` 之后。
- [x] **`text_rescue` 增补第二相 `_restore_copies`**：16–60 字符整行按子串统计源/产物出现次数，
      少几份补几份（同句最多 3 份），位置取该行最后一次出现的上下文；页眉页脚键不参与。
- [x] **评测口径对齐**（否则「整理干净了」会被记成「丢字了」）：`pdf_pages_and_text` 对重复页眉页脚
      只计一次；`docx_text` 一并读 `header*.xml`/`footer*.xml`；新增「正文召回」列（剔图内标注，
      判据是「小字号 + ≥8 条矢量笔画压着」），因为图作为整张图片保留时刻度就在图里。
- [x] **效果**：`每日时政-12.11` 0.9862 → **1.0**；`统计服务成效回顾2025` 0.9896 → **0.9936**；
      `arxiv_cs_cl_01` 0.9942 → **0.9971 / 正文 0.9995**；全量 47 份
      均值 **0.9981 → 0.9989**、正文口径 **0.9990**、最低仍 0.9852。
- [x] **剩余缺口定性**：四/六级监考规程（0.9852/0.9859）是**旋转竖排表头**（`dir=(0,1)`，单字各行），
      pdf2docx 不落这类文字，要修得在 Word 里放旋转文本框；其余为图内标注与单字符级折损。
- [x] **测试**：`tests/test_page_header.py` 9 条 + `tests/test_text_rescue.py` 加 2 条
      （重复句少一份要补、两份齐全不动），全量 **1284 passed / 2 skipped**（274 s），
      mypy 165 源文件、ruff check/format 全绿。
- [x] **文档同步**：`docs/baselines/README.md` §3 口径改写 + 新增 §20（问题/做法/效果/复现）、
      `docs/DESIGN.md` 新增两节（重复句第二相 + `page_header` 规则表）、
      `INDUSTRY_LEADER_GAP.md` 指标 3 → 0.9989/正文 0.9990，测试数 1284。

### 2026-12-16 第二十九轮：文字兜底 pass（英文论文召回 0.903 → 0.996）

- [x] **把语料从 21 份扩到全部 47 份文本层样本**（63 份全量），一跑就露馅：
      均值只有 **0.9939**、最低 **0.9032**，而不是文档里写的 0.9979。掉的不是零星错字，
      是**整段没进产物**（英文 arXiv 的图注、图内标签、附录段落）。
- [x] **定位到引擎行为**：单独把 `arxiv_cs_cv_01` 第 19 页交给 pdf2docx，
      `from the very cameras of the test views` 这段正文照样消失——被并进「图形区域」只留一张图。
      顺手排除了两个错误猜测：并行合并没有丢页（1 进程同样 0.9042）；
      `line_overlap_threshold` 0.9 → 0.99 只抬到 0.9042，不是重叠删除导致的。
- [x] **新增保真链 pass `text_rescue`**（`fidelity/text_rescue.py`，第 12 个 pass）：
      源页逐行按 12-gram 查产物命中率，≥0.7 判「已有」、≤0.3 判「整行缺失」、中间区间一律跳过；
      连续缺失行合段（<40 实义字符不补），按前后文锚定插入到对应段落之后/之前，
      样式复制锚点段落的 `pPr` 与首个 run 的 `rPr`，不复制分页符/书签。
      **判不准就不补**——多补一段比少补更伤信任。
- [x] **效果**：`arxiv_cs_cv_01` 0.9032 → **0.9959**、`arxiv_cs_cv_02` 与 `cs_lg_01`
      0.9460 → **0.9943**、`cs_cl_01` 0.9892 → **0.9942**；全量 47 份
      均值 **0.9939 → 0.9981**、最低 **0.9032 → 0.9852**。中文报告类零变化
      （`统计服务成效回顾2025` 0.9896 不变），说明不会在本来就完整的文档上乱插。
- [x] **代价（按「精度优先」接受）**：100 页文本层 13.0 s → **15.8 s**、911 页整份
      109.9 s → **133.5 s**、图册型 30.1 s → **65.5 s**（仍全部满足「100 页 ≤30 s」）。
- [x] **测试**：`tests/test_text_rescue.py` 5 条（补回位置、不重复、短片段跳过、
      改写区间不动、不复制分页符）。全量 **1273 passed / 2 skipped**（245 s）。
- [x] **文档同步**：`docs/baselines/README.md` 新增 §19（问题/做法/前后对比/复现代价）、
      §3 与 §17 口径更新；`INDUSTRY_LEADER_GAP.md` 指标 3（0.9981/47 份）与指标 7（15.8 s）；
      `README.md` 性能表；`docs/ARCHITECTURE.md` 静态检查与基线；`docs/CAPABILITY_INVENTORY.md`
      耗时链；`docs/CONVERSION_MATRIX.md` 计数；`docs/PROJECT_GOALS.md` / `docs/TEST_DESIGN.md`。

### 2026-12-15 第二十八轮：块级编辑 5/5（指标 5 收口）

- [x] **缺口**：七条硬指标里指标 5 一直是 **0/5**——只有 `pdf_edit_text` 的「近似等长替换」，
      换图、贴图、批注完全没有入口。
- [x] **实现**：新增操作 `pdf_edit_content`（「块级编辑」），一个 `action` 分流五件事——
      改字 / 删字 / 换图 / 贴图 / 批注。参数对象 `EditContentParams`（`params.py`）在边界一次性
      解析校验；实现在 `infrastructure/operations/edit_content.py`（约 290 行）。
- [x] **两处精度护栏（真样本暴露）**：
      ① 擦除统一传 `graphics=PDF_REDACT_LINE_ART_NONE`。默认 `REMOVE_IF_TOUCHED` 会把与目标框
      相交的表格框线、底纹一起删掉——改一个单元格就打穿表框。真样本改字前后 `get_drawings()`
      均 **22** 条，整页变化像素 **0.0245%**（110 DPI 渲染对比，287/1,171,200）。
      ② `_find_rects()` 在 `search_for` 失配后走 `rawdict` 字形级（去空白）匹配。Office/OCR 导出的
      中文常是「张 三」这类带定位空格的碎片，`search_for("张三")` 直接返空；字形级命中取字形联合
      外框，擦除不扩到邻居。跨行命中不处理（无回流会错行），未命中报错点名文字与检索页数。
- [x] **长文本策略**：`fit=shrink`（默认）用 `pymupdf.Font.text_length` 等比缩字号塞回原框，
      下限 4 pt；`keep` / `overflow` 保留原字号。不做「重排后文」，与「保留原始版式」一致。
- [x] **注册与界面**：枚举 `PDF_EDIT_CONTENT`、`operations/factory.py` 四处（分类 / 能力 / 处理器 / 探针）、
      路由 8 个 `Form` 字段、`web/operation-fields.js` 12 个字段。操作数 **22 → 23**、
      能力矩阵 **120 → 121**。
- [x] **测试**：`tests/test_edit_content.py` 13 条（改字继承样式与位置、长文本缩字号、删字、
      带空格字形的中文定位、框线保留、贴图落位、换图、换图缺 rect、按文字高亮、freetext 带内容、
      批注无目标、未命中报错文案、未知 action）。全量 **1268 passed / 2 skipped**（237 s）。
- [x] **文档同步**：`INDUSTRY_LEADER_GAP.md` 指标 5 → 5/5 并新增「块级编辑收口」表；
      `README.md` 操作清单；`docs/ARCHITECTURE.md` §4.5 新增一行并把 22 → 23；
      `docs/DESIGN.md` 新增实现小节；`docs/CAPABILITY_INVENTORY.md` 能力行与「未做」列表；
      `docs/CONVERSION_MATRIX.md` / `docs/PROJECT_GOALS.md` / `docs/TEST_DESIGN.md` 计数纠偏。

### 2026-12-15 第二十七轮：PDF→Word 性能（911 页 151.5 s → 110 s，100 页 13.0 s）

- [x] **指标 7 从「外推值」变成「实测值」**：新增 `tools/bench_perf.py`（4 份公开样本 + 2 份
  100/77 页切片 × 1/3/6 三档并发，输出 `docs/baselines/perf.json` + `perf.md`）。
  100 页文本层 **13.0 s**（目标 ≤30 s）、911 页整份 **109.9 s**（原 830 s）。
- [x] **保真链一次加载、一次落盘**：11 个 pass 原先各自 `Document(path)` → `save(path)`，
  25 MB 产物的 zip 解包重打包就要 7.34 s（911 页 180 MB 产物占 40 s 以上）。新增
  `docx_session.py`（`load_docx` / `commit_docx` / `DocxTarget`），pass 同时支持
  「收路径」与「收已打开的 Document」，`FidelityChain` 统一加载、全部跑完再保存一次。
  100 页保真链 7.34 s → **3.5 s**，整份 18.9 s → 14.6 s；911 页 151.5 s → 109.9 s。
  **产物指纹（字符 SHA / 表数 / 图数）与改前逐字节一致**。
- [x] **并发默认值从写死 3 改为推导**：`default_chunk_workers()` 按 CPU 核数与物理内存
  （每进程 0.85 GB、最多占 40%）取小，上限 6（实测 8 进程 19.9 s 无收益）；
  `CONVERT_CHUNK_WORKERS` 仍可覆盖。新增 `CONVERT_CHUNK_PAGES` 覆盖切片粒度。
- [x] **切片粒度自适应**：中等篇幅默认 10 页/块；`has_dense_pages()` 检出「重页」
  （单页 ≥200 图或 ≥400 条矢量路径）改 5 页/块。图册型论文 41.7 s → **30.1 s**，
  100 页报告只多 0.7 s。定位到根因是**单页尖峰**：`arxiv_cs_lg_02` 第 26 页 4955 条矢量路径，
  单页 20.6 s——切片只能避免它拖累整块，不能让它本身变快（栅格化会牺牲精度，未做）。
- [x] **测试**：`tests/test_chunk_workers.py` 6 条（环境变量优先、上限 6、2 GB 机器降到 1、
  非法值回退、`CONVERT_CHUNK_PAGES` 覆盖、内存探测）；`test_fidelity_architecture.py` +2
  （多 pass 只落盘一次且改动都在产物里、无改动不写盘）。全量 **1253 passed / 2 skipped**。
- [x] **文档同步**：`docs/baselines/README.md` 新增 §17（口径 / 三档数字 / 三项改动 / 单页尖峰结论）、
  §11 的 911 页进度链补到 110 s；`INDUSTRY_LEADER_GAP.md` 指标 7 与性能评分（2.0 → 3.5）、
  测试数 1240 → 1253；`README.md` 环境变量与性能基线表；`docs/DESIGN.md` 的「并行化无效」
  结论纠正为「pdf2docx 自带多进程无效、按页切片多进程有效」；`ARCHITECTURE.md`
  同步转换路径与性能基线；`CAPABILITY_INVENTORY.md` 的 830 s 与 P0-6 标记完成。

### 2026-12-15 第二十五轮：补齐「混合合并 → 图片」，并把过时数字全部纠偏

- [x] **缺口**：格式扩展清单要求「混合合并默认输出 PDF，但也要支持图片格式」，此前只做了
  PDF 版（`merge_documents`），图片输出没有入口。
- [x] **实现**：新增操作 `merge_documents_images`（「混合合并 → 图片」），与 PDF 版共用
  `_merge_to_pdf()` 的规范化/页序/书签逻辑，只在落盘换成逐页栅格化：每页一张 PNG（默认无损）
  或 JPG，打包 ZIP（`page_001.png`）；参数 `format` / `dpi`（72–600，默认 150）/ `quality`（默认 88，仅 JPG）。
- [x] **实测**：两份 PDF（各 2 页）+ 一张 PNG → PDF 版 5 页、书签 3 条；图片版 ZIP 5 张
  `page_001..005.png`/`.jpg`，页面尺寸与 PDF 版一致。
- [x] **注册与界面**：枚举 `MERGE_DOCUMENTS_IMAGES`、`operations/factory.py` 三处（分类 / 能力 / 处理器 / 探针）、
  `web/operation-fields.js` 三个参数。操作数 **22**、能力矩阵 **120**。
- [x] **测试**：`tests/test_merge_operations.py` +2（ZIP 页数与命名、DPI 生效），
  `test_p0_operations.py` / `test_watermark_auto.py` 的操作集合与计数同步到 22。
- [x] **文档纠偏（发现即改）**：`INDUSTRY_LEADER_GAP.md` 里「无安装包 / 无 LICENSE / 1226 测试 /
  24→15、89 对 / 119 项能力 / 944 测试」等过时数字全部改成实测值（安装包 141.6 MB v1.0.3 带 SHA256、
  LICENSE + tag `v1.0.0–v1.0.3` 已有、1240 测试、24→18、96 对、120 项）；
  `CONVERSION_MATRIX.md` 的「Excel → JSON/XML：XML ❌」「无 XML」改为实际已支持；
  `CAPABILITY_INVENTORY.md` / `README.md` / `PROJECT_GOALS.md` / `TEST_DESIGN.md` /
  `FORMAT_EXPANSION_PLAN.md` 的操作数与测试数同步。

### 2026-12-15 第二十四轮：短行行宽按绝对容差判，版面指标达标（0.944/0.878 → 0.9526/0.9169）

- [x] **问题定位**：`arxiv_math_pr_01` 前 10 页 688 个匹配行里 138 行（20.1%）不满足严格对齐，
  其中 **134 行只差 `dw`（行宽）**，且 79 行是行宽 <30 pt 的公式碎片（`∥2`、`rk⟩`、单字符 `i`）。
  5% 相对阈值在这些行上只有 0.3–0.5 pt，低于 PDF 文本提取的 bearing 噪声。
- [x] **改法**：严格对齐的 `dw` 判据改成「相对 5% **或** 绝对 1.5 pt」，分项给分同样按绝对宽差
  归一（`max(0.10×行宽, 3 pt)` 为满分跨度）。长行仍只认 5%，转换产物一行未改。
- [x] **试过并回退**：① 把源页同一基线上的碎片并成一条视觉行（`merge_baseline_fragments`）——
  arXiv 全样本 +0.001~+0.009，但中文报告类整对丢失，`妇女发展纲要` 0.9113→0.8695、
  严格对齐 0.8146→0.6168，全量 0.9423/0.8698；只并西文也在 `统计指标解释` 掉 0.017。
  ② 字距按 run 字号再夹一次：防护留在 `_segment_xml`，本批样本实测零变化。
- [x] **实测（单样本 fixed）**：`arxiv_math_pr_01` 0.8974/0.7017 → 0.9198/0.7917；
  `arxiv_cs_ai_01` 0.9455/0.9138 → 0.9652/0.9909；`统计公报75周年` 0.9171/0.7914 → 0.9357/0.9032；
  `统计指标解释2023` 0.9266/0.8500 → 0.9330/0.8500；`妇女发展纲要` 0.9115/0.8146 不变。
- [x] **全量（26 份公开语料）**：fixed **0.9526 / 0.9169**（原 0.9436 / 0.8775），
  块 IoU 0.8054、块召回 0.9358、τ 0.9919、页匹配 0.9846 不变；
  flow **0.3426 / 0.0716**（原 0.3284 / 0.0771）。**全量目标 ≥0.95 / ≥0.88 已达成。**
- [x] **测试**：`tests/test_layout_metrics.py` 11 → 12 条（新增短行绝对容差、长行仍按相对判）。
- [x] 文档同步：`docs/baselines/README.md` §12（含两条回退记录）、`docs/INDUSTRY_LEADER_GAP.md`
  验收表与 P0 摘要、本文件。

### 2026-12-15 第二十三轮：PDF→RTF 兜底路径的版面收敛（页数 77 → 44）

- [x] **问题**：没有 Office 时走内置 RTF 写出器，arXiv 样本源 34 页转出 **77 页**（文本无丢失），
  且中间夹着大量近空白页。
- [x] **表格**：兜底路径补 `\trowd` / `\cellx`（列宽取真实格宽 `(x1-left)*20` twips），
  合并单元格 / 行宽不齐直接拒绝。
- [x] **误判护栏**：`find_tables()` 在插图与多栏版面上大面积误判（arXiv p1 出 2×2、含 725 字单元格），
  加「列数 ≤10 / 单元格 ≤80 字 / 表宽 ≥120 pt / 空单元格 ≤60%」后表格数 206 → 21。
- [x] **行距**：按相邻行 y 差写 `\sl{twips}\slmult0` 精确行距，夹在 [1.05×, 2.5×] 字号。
- [x] **定位真因**：膨胀不是字体（YaHei ↔ Times 页数 81→81）、也不是页边距（360→180 twips 只 75→74），
  而是「一行一段 + 每页硬分页」——单页 pitch 合计 967–1291 pt，源页文字只占 677 pt，
  图里并排短标签被竖着摊满一页。
- [x] **标签同行合并**：同一 y、每段 ≤20 字的标签并成一段；`sum_pitch/extent` 1.90 → 1.25。
- [x] **纸面设置**：按源页尺寸写 `\paperw/\paperh`，页边距 0.5 英寸。
- [x] **默认连续排版**（`CONVERT_PDF_RTF_PAGE_BREAKS=1` 可恢复硬分页）：34 页 → **44–46 页**，
  文本 140629 字符完整，最小页 146 字符（无近空白页）；硬分页模式仍为 63–65 页。
- [x] **测试**：`tests/test_pdf_xml_rtf.py` 6 → 10 条（标签同行合并、行距band、表格三道护栏、分页开关、纸面设置）。
- [x] 全量回归 **1237 passed / 2 skipped**，ruff / mypy 全绿；文档同步 `docs/baselines/README.md` §13.2。

### 2026-12-15 第二十二轮：OCR 结果接栏级阅读顺序（双栏扫描件不再左右交错）

- [x] **问题**：OCR 引擎返回的是物理识别顺序，双栏扫描件出来是「左1 右1 左2 右2」，
  转成 Word / 文本后读者要来回跳；PDF 侧早有 `reading_order.order_blocks`，但 OCR 链路没接。
- [x] **接法**：`scanned_pdf.ordered_page_boxes()` 把 OCR 行（`OcrLine` + `geometry.to_pdf_point`）
  喂给同一个 `order_blocks`，三个写出器（→ Word / → 文本·Markdown / → PPT）统一走它，
  `recognize_lines` 也跟着改成按阅读顺序返回。
- [x] **三道护栏**：① 该页非空行 <4 或存在无 bbox 的行 → 保留引擎顺序（缺坐标无法判栏位）；
  ② 纯文本页（引擎只给 `lines`）→ 合成 `OcrLine` 原样输出；
  ③ **排序不得增加左边缘回跳**（`_left_backtracks`，x 左移超过页宽 15% 的次数）——
  两栏模型天生吃不下 4–5 栏报纸：`公开-统计公报75周年` 实测回跳 115 → 255，这条直接保留引擎顺序。
- [x] **实测**：同一份报纸版面 652 行，加护栏后行序与引擎一致（零变化）；
  合成的双栏页从「左1 右1 左2 右2」变为「左1 左2 左3 右1 右2 右3」。
- [x] **测试**：新增 `tests/test_ocr_reading_order.py`（7 条：双栏重排、单栏保序、行数过少、
  缺 bbox、空行过滤、像素坐标归一化、五栏报纸保序）。
- [x] 全量回归 **1233 passed / 2 skipped**，ruff / mypy 全绿。

### 2026-12-15 第二十一轮：P2 四项（PDF→XML / PDF→RTF / Excel→XML / Word、PPT 真合并）

- [x] **块模型抽出**：`pdf_html.py` 新增 `page_semantic_blocks(page, body)`，返回
  `heading/paragraph/list/table` 块 dict（text/items/rows/bbox/size/level）；HTML 与 XML 共用同一套判定，
  避免「同一 PDF 导 HTML 与导 XML 段落切分不同」。`test_pdf_html.py` 5 条仍通过。
- [x] **PDF → XML**：`converters/pdf_xml.py`，`<pdf><page number width height><heading level size>/
  <paragraph>/<list><item>/<table><row><cell>`，块级 pt 坐标（x/y/w/h），`ET.indent` 美化；无文本层明确报错。
  真实样本：统计指标解释 24 块 / 0.14 s；军队文职招考 3 块。
- [x] **PDF → RTF**：`converters/pdf_rtf.py`。优先 `pdf→docx` + Word COM `SaveAs2(...,6)`（版式保真，
  实测 4.0 s / 135 KB，Word 回读 5 页文本完整）；无套件时内置 RTF 1.9 写出器（保留字号/粗斜体/颜色，
  页间 `\page`，中文 `\uN?` 编码，头部标 `degraded=text-only`，不重建表格以免错行）。
  为此给 `OfficeComRunner` 加了通用 `save_as(source, target, family, format_id)` 与 `_run_script`（复用产物判定与超时处理）。
- [x] **Excel → XML**：`converters/spreadsheet_xml.py`，两种形态由 `CONVERT_SPREADSHEET_XML_MODE` 选：
  `spreadsheetml`（默认，Excel 2003 XML，带 `ss:Index/MergeAcross/MergeDown/Format`）与
  `structure`（`cell ref/type/rowspan/colspan`）。**实测 Excel COM 打开生成的 XML**：表名「发票台账」、
  `B2=1234.56`、合并区 `A4=合计 1333.56` 全部还原。
- [x] **Word 真合并**：`merge_word_documents`，复用 `docx_chunks.merge_docx` 的 OPC 拼装（rids 重写 + 分页符）；
  `.doc/.rtf/.odt` 先经 Word `wdFormatXMLDocument` 转 docx，缺套件明确报错。实测两份 docx 合并后段落顺序正确。
- [x] **PPT 真合并**：`merge_presentations`，PowerPoint `Slides.InsertFromFile`。踩到两个坑并修掉：
  ① `Application.Visible=$false` 在 PowerPoint 必抛 HRESULT → 改为 `Visible=$true` + `WindowState=2`（最小化）
  且用 `WithWindow=$false` 打开；② `InsertFromFile` 的 `SlideStart/SlideEnd` 传 `-1` 报 E_INVALIDARG →
  先打开源文件读 `Slides.Count` 再显式传 `1..N`。实测两份 2 页 pptx 合并为 4 页且顺序正确。
- [x] **注册与前端**：`factory` 注册 pdf→xml、pdf→rtf、xlsx→xml；新操作枚举 `MERGE_WORD`/`MERGE_PRESENTATION`
  进 `operations/factory.py`（分类「页面与版面」）；`web/operation-fields.js` 补两个空参数集；
  `Settings.spreadsheet_xml_mode` 贯通 `container`。
- [x] **测试**：新增 `test_pdf_xml_rtf.py`(6)、`test_office_merge.py`(5)；`test_p0_operations.py` 计数 19→21 并补两个新操作名。
- [x] **文档同步**：能力 **93 → 96 条**（high 64 / lossless 16 / best_effort 16）、操作 **19 → 21 项**、
  能力矩阵 **114 → 119 项**；README / CAPABILITY_INVENTORY / CONVERSION_MATRIX / ARCHITECTURE /
  PROJECT_GOALS / TEST_DESIGN / INDUSTRY_LEADER_GAP / FORMAT_EXPANSION_PLAN / todolist 全部更新。
- [x] 全量回归 1226 passed / 2 skipped。

### 2026-12-15 格式扩展 P1：HTML / JSON / LaTeX 与合并

- [x] **Markdown → JSON**：`converters/markdown_ast.py` 先解析成块级 AST（标题/段落/列表/代码/表格/公式/
      引用/分隔线，带 1 起的源码行号），再导 JSON；行内样式拆成 `text/strong/em/code/link/math` 片段
- [x] **Markdown → LaTeX**：同一份 AST 出 `.tex`——标题→`\section`（一级标题只出 `\title`，不重复成 `\section`）、
      列表→`itemize/enumerate`、表格→`tabular{lr}+booktabs`、代码→`verbatim`、公式原样透传；
      有中文自动用 `ctexart`；`& % # _ $ { } ~ ^ \` 全量转义
- [x] **目标格式后缀**：`latex` 落盘用 `.tex`（新增 `_EXTENSIONS` 映射），别名 `tex/ltx`
- [x] **Excel → HTML**：`converters/spreadsheet_html.py`——合并区 rowspan/colspan、列宽行高、
      字体/填充/边框、数字格式与百分比、多 sheet 导航；空单元格不刷无意义样式
- [x] **PDF → HTML 双模式**：`converters/pdf_html.py`
      · 语义模式（默认）：按「同栏 + 同字号 + 行距 < 0.65 倍字号 + 无缩进」把相邻行并成段落，
      同基线的碎片（公式上下标、拆开的英文词）先并成一行；标题按字号分层，表格真 `<table>`，
      页脚纯数字页码不进正文
      · 保真模式（`CONVERT_PDF_HTML_MODE=fixed`）：逐 span 绝对定位 + 字体/字号/颜色 + `@page` 页尺寸
- [x] **阅读顺序补强**：双栏文档栏间距常只有 10–20 pt（远小于页宽 5%），x 区间法漏判 →
      `order_blocks` 在 `detect_columns` 失败时用左边缘双峰（`looks_multi_column`）兜底切栏
- [x] **混合合并**：`operations/merge.py`——Word / PPT / Excel / 图片 / PDF 按传入顺序并成一份 PDF，
      每个来源一个一级书签；Office 来源只走 WPS / Office / LibreOffice 真实排版，缺套件明确报错
- [x] **多图合成一张**：网格（默认按张数开方）/ 纵向长图 / 横向长图，可设列数、间距、底色、最大宽度；
      等比居中不裁剪，输出 PNG / JPG / WebP 按目标后缀
- [x] 测试：新增 `tests/test_markdown_ast.py`（9 条）、`tests/test_pdf_html.py`（5 条）、
      `tests/test_merge_operations.py`（8 条）；全量 **1215 passed / 2 skipped**
- [x] 真实样本：docx + 2 张 jpg + 1 份 PDF 合并得 4 页 4 书签、顺序正确；两张证件照 2×2 合成目视确认无错位
- [x] 文档：同步 `CAPABILITY_INVENTORY` / `CONVERSION_MATRIX` / `ARCHITECTURE` / `FEATURE_GAP` /
      `INDUSTRY_LEADER_GAP` / `TEST_DESIGN` / `PROJECT_GOALS` / README（96 转换 / 21 操作 / 119 项）
- [ ] **待办（P2）**：PDF→RTF、PDF→XML（通用结构 XML）、Excel→XML、DOCX/PPTX 真合并

### 2026-12-15 格式扩展 P0：图片目标打通 + 解析串内容修复

- [x] **Word / Excel / PPT → PNG / JPG 一条龙**：新增 `converters/office_image.py`，
      `OfficeToImageConverter` 两段式（先排版成 PDF，再逐页渲染，进度 60%/40%），
      `SpreadsheetToImageConverter` 在套件缺失时明确报错而不产错版图。
      注册 docx→png/jpg（内置兜底）、pptx/ppt/xlsx/xls→png/jpg（需 WPS/Office/LibreOffice），
      转换能力 77 → **89 条**
- [x] **PDF → JPG / JPEG 2000**：`PdfToImageConverter` 重构出 `_encode_page()`，
      JPEG `quality=90, subsampling=0` 避免黑字彩边，JP2 默认无损（`CONVERT_IMAGE_JP2_LOSSLESS`），
      另增 `CONVERT_IMAGE_JPEG_QUALITY`；多页 ZIP 文件名按目标格式加后缀（`_jpg` / `_jp2`），
      同源同时导出三种图片不再互相覆盖
- [x] **别名补全**：`jpe→jpg`、`jpeg2000→jp2`、`j2k→jp2`
- [x] **文档解析下载串内容修复**（用户报的 `_解析.docx` 里是别的文档）：
      根因不在转换，而在前端 `addFiles()` 只追加、解析取 `state.files[0]`（历史最老那份）。
      改为独立文件选择器 `#understand-pick` + 结果绑定文件指纹（`source_key`），
      换文件即清空、导出前三处统一校验，解析期间换文件丢弃结果
- [x] 测试：新增 `tests/test_office_image.py`（4 条，含"无套件时不留临时 PDF"与"缺套件报错文案"），
      `tests/test_converters.py` +3 条（jpg/jp2 识别、多页 ZIP 后缀、别名），
      前端探针加 `parseClearedOnSwitch` / `parseExportDisabledAfterSwitch` / `parseUsesDedicatedPicker`；
      全量 **1193 passed / 2 skipped**
- [x] 真实样本验证：docx→png 经 Word COM 渲染（标题/段落/表格逐项目视确认）、
      xlsx→png、pptx→png、PDF→jpg/jp2（单页 953×1348、20 页 ZIP）全部正确
- [x] 文档：新增 `docs/FORMAT_EXPANSION_PLAN.md`（验收口径 + P0/P1/P2 分批 + 已确认决策），
      同步 `docs/CAPABILITY_INVENTORY.md`、`docs/CONVERSION_MATRIX.md`、`docs/ARCHITECTURE.md`、本文件
- [ ] **待办（P1）**：PDF→HTML 双模式、Excel→HTML、Markdown→JSON/LaTeX、混合合并支持 PDF/图片两种输出
- [ ] **待办（P2）**：PDF→RTF、PDF→XML、Excel→XML、DOCX/PPTX 真合并、多图合成一张

### 2026-12-14 对标业界顶尖方案：固定版式重构

- [x] **框架 → 浮动文本框**：每行一个 `wp:anchor` + `w:txbxContent`，正文流只留 1 磅空段落。
      页数从「爆炸」变严格 1:1（arXiv 15 页出 34–54 页 → 34 进 34 出；1 页回执出 2 页 → 1 页），
      块 IoU 0.6928 → **0.7064**（26 份公开语料）
- [x] **字体名落回系统字体**：新增 `pdf_font_map.py`。内嵌子集名 `SFRM1000` 原样写进 DOCX 会被 Word
      换成 Segoe Print（字宽 +20%、行框高 +74%），映射后同一页块 IoU 0.70 → **0.82**
- [x] **基线反推框顶**：`框顶 = 基线 − 行高 + 0.24×字号`，基线偏差中位数 −1.3~−3.4 pt → −0.3~−0.6 pt
- [x] **竖排文字裁图落版**：`a:xfrm rot` 在 Word 里不显示、`bodyPr vert` 会把框挪到页中，改用 300 dpi 透明 PNG
- [x] **显式模式优先于引擎启发式**：「保留原版式」不再被票据引擎抢走（军队回执 0.573 → **0.754**）
- [x] 文档：新增 `docs/LAYOUT_FIDELITY_BENCHMARK.md`（Acrobat / WPS / ABBYY / Docling / PaddleOCR 做法与指标），
      `docs/baselines/README.md` §12 与 `docs/INDUSTRY_LEADER_GAP.md` 数字同步
- [x] 测试：`tests/test_pdf_fixed_layout.py` 改判浮动框、新增 `tests/test_pdf_font_map.py`；当时全量 **1099 passed / 2 skipped**（本轮表格模型后 **1107 passed / 2 skipped**）

### 2026-12-14 无框线表格上结构模型（离线）

- [x] **SLANet+ 离线结构识别**：`tables/learned_table.py` + 随包权重 `slanet-plus.onnx`（7.4 MB），
      零网络请求、CPU 0.15–0.25 s/表；不引入 `rapid_table`（它会拖进 40–90 MB 的 OpenCV），
      预处理/解码/单元格匹配自实现
- [x] **三条路径串行**：框线几何 → 投影聚类 → 结构模型，前两条能给表就不动模型（有框线的表一格未变）
- [x] **两道门禁**：表带判据（≥2 排多列、短语文本、总格 6–160）挡「整页散文被当表」；
      覆盖率（≥45%）、置信度（≥0.55）挡「模型没看懂」
- [x] **Word 真合并**：结构模型给出的 rowspan/colspan 走 `cell.merge`，不再是空格子
- [x] 数字：可信数据空间发展报告 cell CER 63.98% → **28.87%**，加权 42.84% → **30.43%**（clean-200）
- [x] 打包：`server.spec` 收权重与 onnxruntime 原生库；`py -3.12 build_server.py` 出来的包自带模型
- [x] **二期试 TableFormer（Docling，185 MB，TEDS 93.6）**：`tables/tableformer.py` 跑通
      （归一化 `255*mean`、tag 前缀+cache 同喂、预处理转置要还原），结构行列与真值一致
- [ ] **TableFormer 格内文本落位**（卡在这里）：bbox 头输出被转置再翻一次，两种解释都对不上
      OCR 框（偏移 20–50 px 且非线性），现在只能一维聚类回推，官方口径反而变差
      （clean-200 38.46%、jpeg-50 38.17%、rotate-0.7 41.25%），因此默认关闭，等算对 bbox 再开
- [x] 文档：新增 `docs/TABLE_STRUCTURE_MODEL.md`，同步 `docs/baselines/README.md` §14、`docs/INDUSTRY_LEADER_GAP.md`
- [x] 测试：新增 `tests/test_learned_table.py`（8 条，含离线端到端）

### 2026-12-14 框线表格行边界修对（本轮的真正大头）

- [x] **行边界不能只认全宽横线**：`detect_grid` 改成「竖线定列与纵向范围 → 收该范围内
      所有长过半格的横线」，因为跨行合并区的行线只覆盖部分列。云计算白皮书 p59
      （22 行 4 列，一级指标跨 5–9 行）原来只剩 8 行、4 列被压成 2 列，现在 22×4 逐格对齐
- [x] **网格失效门禁**：矩阵内部空行超 30% 判网格无效（倾斜摆正后横线被插值糊断，
      行数不足一半时硬填比不填更差）
- [x] 数字：加权 cell CER 30.43% → **14.45%**（clean-200）、31.89% → **14.65%**（jpeg-50）、
      32.56% → **16.39%**（rotate-0.7）；云计算白皮书 83.95% → **13.32%**、
      病历模板 jpeg 59.81% → **23.36%**，15 个「样本 × 条件」格子**零变差**
- [x] 基线文件重生成：`docs/baselines/table_cer.json` / `table_cer.md`
- [x] 文档：`docs/baselines/README.md` §14、`docs/INDUSTRY_LEADER_GAP.md` 指标 4、
      `docs/LAYOUT_FIDELITY_BENCHMARK.md` §4 全部同步

### 2026-12-14 表带顶部正文剥离

- [x] **表带顶上粘着正文**：报告类 PDF 表格上方那段正文被 OCR 切成整段长块、与表体行距
      相连，`table_band` 会把它一起并进同一条带。可信数据空间发展报告 p38 因此把 12×4 的
      前两行喂成正文。新增 `_trim_band`：只剥「顶部、单块、宽过带宽一半、≥12 字」的行
- [x] **只剥顶部、不剥底部**：病历模板底部的「注：」说明行剥掉后，整页表单反而凑够
      「像表格」的条件被误接管（jpeg-50 从 23.36% 恶化到 81.31%）
- [x] 数字：加权 cell CER 14.45% → **14.06%**（clean-200）、rotate-0.7 16.39% → **14.58%**，
      jpeg-50 持平 14.65%；可信数据空间 clean 28.87% → **27.77%**、rotate 32.81% → **27.68%**，
      15 个「样本 × 条件」格子**零变差**
- [x] 单测：`tests/test_learned_table.py` 新增 2 条（剥顶部正文行、表单字段行与「注：」行不被误剥）
- [x] 基线文件与文档同步（`docs/baselines/README.md` §14、`INDUSTRY_LEADER_GAP.md` 指标 4、
      `LAYOUT_FIDELITY_BENCHMARK.md` §4、`TABLE_STRUCTURE_MODEL.md` §3）

### 2026-12-14 逐格重认 + 矢量重渲（空白表单不再被 OCR 连块）

- [x] **空白表单的误差是 OCR 按行聚合**：`开始服用时间停止服用时间备注` 三格被认成一块、
      `HBA1C UA GLU` 三格被认成一块。按网格裁格 → 拼长图 → 重认，用真值 bbox 当理想网格时
      11/11、8/8 全对
- [x] `ruling_grid.refine_matrix`：逐格裁图拼一条长图重认，按中心点落回格子；再对拼图里
      没认到的窄格（`备注`、`商品名`）逐格补认，上限 `MAX_CELL_RETRY=8`
- [x] **每格从 PDF 矢量层按 6× 重出图**（`eval_table_cer.make_rerender`）：在 200 dpi 整页
      位图上裁只能拿到被 q50 糊掉的像素，重出是干净的 8 pt 字
- [x] 三条配套：段内按中位列宽补被压断的列线（11 列只检出 9 条）；补出的线必须同时进
      `v_lines`（否则并查集把三格判成合并格）；占用判定按「块与格相交」而不是「块中心落入」
- [x] 一页多表 `detect_grids`：沿 y 扫「活跃竖线集合」，重合度 <0.5 断成新表；病历 11 列 +
      8 列不再并成 15 列
- [x] 四条护栏：只在矩阵为空时重认（p59 重认 5.60% → 82%；另外拼图 ≤24 格）；只在能矢量
      重渲时重认（倾斜图坐标错开，p17 rotate 4.39% → 60%）；多表也要矢量 + 真切出两张以上
      有效表（行动计划 0.21% → 71.41%）；重认字数不低于原块 60%
- [x] 数字：加权 cell CER 4.37% → **4.11%**（clean-200），jpeg-50 5.83% 与 rotate-0.7 4.08%
      持平；病历模板 24.30% → **16.82%**，p9 该页 25.30% → 16.82%；15 个格子零变差
- [x] 剩余：药师建议区 3 格（2×2）仍缺——那一片只扫到 1 条竖线，`MIN_COLUMNS=3` 挡掉
- [x] 测试：全量 1122 passed / 2 skipped

### 2026-12-14 第二轮：干净整页图扫线 + 空格补认 + 表格页 200 dpi（4.11% → 3.04%）

- [x] **线检测改在干净整页图上做**：JPEG q50 把 1 px 细线糊掉，`_segments` 会把相邻两张表
      并成一张（病历 p9 jpeg-50 一度 62.65%）。`matrix_from_image_bytes` 新增 `page_image`
      参数，PDF 矢量层按同 dpi 重渲整页（`eval_table_cer.make_page_rerender`）只用于扫线，
      文本块坐标仍取自位图；像素尺寸不一致（旋转条件）自动退回原位图
- [x] **空格补认** `matrix_from_grid(blank_reader=...)`：整页 OCR 会丢孤立小字（200 dpi 下
      Windows OCR 把单个 `7` 判成非文本），对空格逐格重渲单独 OCR，只填不覆盖；重渲认不到
      再从位图裁格缩 0.7 倍补一次（多尺度）。补空必须在去掉空行/空列之前做
- [x] 竖线检不出时用文本块 x 分布兜底切列（`_column_gap_from_cells`），救回病历 2 列 2 行签章表
- [x] 段顶/段底并入行边界；`MAX_CELL_RETRY` 8 → 32（精度优先，允许多花 OCR 调用）
- [x] 产品链路：`converters/scanned_table.py` 打开源 PDF，按同一 `zoom` 构造 `rerender` 与
      `page_image`（`tables/pdf_rerender.make_renderers`）后传给 `build_table_with_image`；
      表格页改用 200 dpi 渲染（`TABLE_RENDER_ZOOM`），144 dpi 下病历 p9 实测崩到 77.11%
- [x] 数字：加权 cell CER 4.11% → **3.04%**（clean-200）、5.83% → **3.86%**（jpeg-50）、
      4.08% → **3.27%**（rotate-0.7）；云计算白皮书 8.45% → **4.15%**（rotate 5.30% → 1.72%）、
      病历 p9 jpeg-50 62.65% → **12.05%**、全国数据资源 jpeg-50 13.16% → **4.39%**；
      15 个格子零变差
- [x] 倾斜页解禁多表分段：摆正后的 straightened + rotated cells 就是可信坐标系
      （原先的坑是拿未摆正的图配原 cells 去分段，p17 rotate 4.39% → 55%）
- [x] 仍未解决（第三轮已解决）：药师建议区把「药师建议：」「药师签名：」判成一格（2 格）

### 2026-12-14 第三轮：浅灰行线（软阈值补行）——病历 14.02% → 4.67%

- [x] 根因：签章小格那条上边线**不是黑的**。200 dpi 下 `<160` 只有 4 个像素、`<200` 有 1163 个，
      `INK_THRESHOLD=160` 整条扫不到 → 「药师建议：」「药师签名：」落在同一个 324 px 行带里
- [x] `_add_soft_rows`：按 `SOFT_INK_THRESHOLD=200` 只扫横线（`horizontal_only`，省掉转置），
      只在「行高 > 基准 1.5 倍」的行带里采信，软线要够长（≥ 段宽 60%）且离上下沿有余量
- [x] 补出的线**必须同时进 `h_lines`**，否则并查集把刚切开的格子又并回一个合并格
      （第一次就踩了：ys 里多了边界、roots 仍是 `[0,1,2,3,2,3]`）
- [x] 数字：加权 cell CER 3.04% → **2.72%**（clean-200）、3.86% → **3.53%**（jpeg-50）、
      rotate 3.27% 持平；病历模板 14.02% → **4.67%**、13.08% → **3.74%**，p9 三张表 22 格全对
      （CER 归零），其余 13 个格子逐格不变
- [x] 仍未解决：p13 罗马数字 `II`→`11`、`III`→`IV`（7 格里 2 格）；病历 rotate 仍 22.43%
      （倾斜下拿不到矢量层，用不上软阈值补行线）

### 2026-12-15 第十四轮：中文标点按全角计宽（0.933 → 0.936，对齐 0.854 → 0.868）

- [x] **中文报告类的最后一块**：原来 `natural` 里中文只认 `U+4E00–U+9FFF`，其余字符一律当
      拉丁查 Helvetica 表。但 `“ ” — … ·` 落在通用标点区（U+2000–U+206F），在中文字体里是
      **全角 1 em**，Helvetica 表给的是 0.33 em——一行 20 字里两个引号就差 6.7%，
      正好对上实测的 dw 0.06–0.09（`统计服务成效` 未对齐行的前三名全是带“”的句子）
- [x] **改法**：`_is_wide_char(char, cjk_font)`——汉字区、CJK 标点、全角 ASCII 恒为宽；
      通用标点与间隔号 `·` **只在 CJK 字体下**算宽（西文 span 里它们仍是半角，不能一刀切）。
      新增 `_is_cjk_font()` 与 `_wide_char_count()`
- [x] **单份实测（统计服务成效）**：位置分 0.9165 → **0.9375**，严格对齐 0.8237 → **0.9509**
      （+0.127），块 IoU 0.8834 → **0.9010**
- [x] 其他中文样本：统计工作会议 0.924/0.86 → **0.939/0.95**、数字中国 0.929/0.86 →
      **0.947/0.92**、公共云 0.925/0.88 → 0.937/0.89、云计算 0.950/0.89 → 0.956/0.90
- [x] **数字**：fixed **0.9360 / 0.8675**（块 IoU 0.8007、τ 0.9922、页匹配 0.9856）
- [x] **已查清但不修的两类**（都属源测量噪声，改了反而错）：
      ① 表格单元格内的两字短词（`指标`/`能耗`/`连续`）dw 6–20%——同一字体同一字号下每字步进
      从 1.016 到 1.092 不等，是 span bbox 首末 bearing 在短词上的放大，不是真缩放；
      ② 5 pt 图内标签。`统计公报75周年`（表格密集）就卡在这两类上，0.909/0.77
- [x] 测试：`test_pdf_fixed_layout.py` 新增 `test_wide_char_count` 参数化 7 例，
      覆盖「中文语境引号算宽 / 西文语境半角」两种口径，共 16 例

### 2026-12-15 第二十轮：跨页表头通用化（长列名 + 两层分组表头，多来源零误标）

- [x] **不按单一样本调参，先做通用性体检**：脚本对发票、准考证、评审表、统计指标解释、
      全国数据资源、云计算/数字中国/可信数据空间报告、入院记录、试卷分析等 11 类样本各抽
      25 页走完整 flow 链，逐表打印列数/gridSpan/同构行数/首行文本。规则命中的全是真明细表，
      报告类无框/段落表与发票键值区、准考证标签区均未误标；扫描件（入院记录、试卷分析）
      被正确识别为无文本层并报「需 OCR」，不进入文本表格 pass
- [x] **修两个通用漏标**：
      1. 列名长度阈值 12 太死——评审 T3「在何处参加何种形式（脱产/在职）学习」18 字被误杀，
         而它有 6 行同构（空白模板空行也算）。阈值放宽到 **20**（仍短于意见栏整句标签，
         且有单段/无句读/同构行多重闸门）；
      2. 支持**两层表头**：`合并分组标题（更粗、≤30 字）+ 多列列名行 + ≥1 行同构数据`，
         前两行都写 `w:tblHeader`（评审 T11 获奖表）。列名后数据被整行合并、无同构行的
         叙述块（T9 论文表）与混合键值行（T10）**刻意不标**，避免把表单小节标题当列名重复
- [x] **真实验证**：评审 25 页标记表 **5 → 7**（新增长列名 T3、两层 T11 `[0,1]`），
      全国数据资源报告 `序号|调查对象|调查主体` 明细表同样命中；所有命中表表内/正文文本逐字不变
- [x] **测试**：`tests/test_pdf_table_rebuild.py` 新增 4 例（长列名、两层表头、无同构不标、
      两层幂等），表格与跨页门禁 23 例通过；全量 **1185 passed / 2 skipped**
- [ ] **下一独立方向**：扫描/拍照表单（病历、试卷分析、证件）默认 flow 直接判无文本层，
      需走 OCR + 表单线/键值结构，是差距最大但需本地真实样本的一块；双行以上多级表头（≥3 层）
      暂不支持，真实样本极少

### 2026-12-15 第十九轮：flow 表格结构化收尾（网格副作用加固 + 跨页重复表头）

- [x] **方向 A（flow 原生可编辑表格）先量化缺口，不重复造轮子**：PyMuPDF 三策略探针确认规则网格只覆盖
      发票/准考证/检验单等小表，报纸多栏正文、下划线表单、定义列表会被 `text` 策略大面积误检；
      flow 实测发票 9×12、准考证 13×5、25 页评审表 23 个原生 `w:tbl`，常规线框表已由
      pdf2docx + `restore_merged_columns`（gridSpan 还原）+ 覆盖守卫 + OCR 结构模型覆盖
- [x] **A/B 证实无实际破坏，但修掉潜在顺序隐患**：评审表前 8 页与全 25 页，
      `restore_degenerate_tables` 开/关转出的表数、gridCol、每行 gridSpan、表内字数**完全一致**
      （覆盖守卫拦截全部误判，且仅在 `replaced>0` 时存盘）。原实现却在覆盖校验**之前**就按
      所有页拍平 band 的全局最大列 `_expand_grid`/`_rescale_spans`，且目标列跨表共用；
      改为先逐行覆盖校验收集候选，**无一行可替换就绝不改网格**，目标列只取本表实际采用矩阵，
      并清理两处遗留 `[DEBUG]` 输出。+1 回归测试（单列叙述表覆盖不足时 gridSpan/gridCol 不变）
- [x] **新增跨页重复表头 pass `table_header`**（`restore_repeated_table_headers`，挂在
      borderless_table 之后，PDF2DOCX/全页面画像）：pdf2docx 不写 `w:tblHeader`，长表跨页后
      下一页无列名。保守门槛——首行 ≥2 个物理单元格、每格 ≤12 字且单段、无 `。！？；` 句读，
      且其后至少 2 行 gridSpan 结构与首行一致（键值/意见/竖排标签表单因此排除）；
      `w:tblHeader` 按 CT_TrPr 顺序插入。评审真实样本标记 **5 张明细表**（工作经历/授课×2/
      年度考核/考试），T1 复杂标签表与 T20–T23 意见栏零误标，表内与正文文本逐字不变。+4 单测
- [x] **测试**：`tests/test_pdf_table_rebuild.py` 17 例、跨页召回门禁（真实 25 页 ≥0.99）通过；
      全量 **1181 passed / 2 skipped**（较上轮 +5）
- [ ] **未做（无失败样本，不硬重构）**：`restore_degenerate_tables` 仍把各页 band 拍平成全局
      游标，跨页 band 与 DOCX 表的页/区域/列数签名对齐需真实错配样本驱动；当前守卫下为空转。
      双行分组表头（首行整行合并标题、第二行才是列名）暂不标记；扫描/图片表单走 OCR 表格链路

### 2026-12-15 第十八轮：行匹配改全局最优（评测口径，0.939/0.873 → 0.944/0.878）

- [x] **起因**：公式页人工对比仍显稀疏，先 A/B 验证字距补偿是否帮倒忙——`arxiv_math_pr_01`
      p6 关闭补偿后行宽均值偏差 0.051 → **0.143**、中文首页 0.023 → 0.039，补偿在两类页面都是
      大幅正收益，不能关。视觉稀疏是 Latin Modern→Times 度量差被 spacing 找平的固有表现
- [x] **逐行归因发现真问题在评测匹配器**：`line_position` 对同名 key 桶按出现顺序取第 n 个目标，
      目标不足时还让多个源行重复配同一目标。公式页满屏重复的 `t`/`0`/`2` 一旦中间缺行或上下标
      改变提取顺序就整体错位，`math_pr` 前 10 页 692 对里有 **13 对 dy>2 行高**（物理不可能，
      如 `dy=70、dx=274` 的单字符 `t`）；而匹配行 dy 中位数只有 0.003 行高
- [x] **改法**：`tools/eval_layout_iou.py` 新增零依赖纯 Python 匈牙利分配 `_hungarian` /
      `_assign_pairs`，每个同名 key 组内按 `dy/0.5 + dx/8 + dw/0.1` 代价做全局一一最优分配，
      目标不重复占用；前缀兜底保留「前 8 字唯一」并加全局占用去重。贪心最近邻仍残留 4 个荒谬
      配对，匈牙利清零；试把垂直锚点从「首 span」改成「最大字号 span 主基线」反而降到
      0.855/0.634（重复短 key 排序被改变后错配更多），已否决
- [x] **测试**：`tests/test_layout_metrics.py` +3 例（重复短行按几何配对、目标不足不重复占用、
      前缀兜底仍生效），共 11 例通过
- [x] **全量重跑（转换产物未变，仅评分口径变）**：**0.9436 / 0.8775**，块 IoU 0.8054、
      块召回 0.9358、τ 0.9919、页匹配 0.9846 与上轮完全一致；数学类普涨
      （pr 0.876/0.68→0.897/0.70、ap 0.906/0.74→0.914/0.75、st→0.931/0.80），中文报告持平微升
- [x] **诚实结论**：这是校准失真的尺子，不是 Word 版面又变好；公式纵向已准，残余是短行 bearing
      噪声、少量 dx 边缘与分式/矩阵二维结构，逐行浮动框架构接近上限，再上台阶需表格/公式结构化

### 2026-12-15 第十七轮：并排对比图验收 + 两个负结果（0.939 / 0.873 守住）

- [x] **新增人工验收素材** `docs/compare/`：4 组「源 PDF ｜ 转换后」并排图（中文报告、双栏论文、
      表格密集、公式页，110 dpi）。指标看不出来的问题，放大到局部才现形
- [x] **发现 1：中文行看起来「字间有空隙」**。原因是我们用 `w:spacing`（字间距）去补
      `Tz` 带来的行宽差，而 `Tz` 是让**每个字变宽**，补成字间距就成了「字与字散开」
      （`亿元` → `亿 元 `）
- [x] **试了改法：中文行改用字符缩放 `w:w`**（`ratio = 源宽 / 自然宽`，85–115% 区间）。
      单份看没变化甚至微升，但**全量退步**：严格对齐 0.8734 → **0.8562**，位置分
      0.9388 → 0.9351。原因：`w:w` 的效果依赖目标字体的精确宽度，而渲染时 SimSun 会被
      替换成本机同族字体，缩放把这个替换偏差一起放大；`w:spacing` 只补差额、不依赖字体宽度
- [x] **已回退**，代码保留 `_line_compensation()` 这个入口（返回 `(字间距, 缩放)` 二元组，
      缩放恒为 0），并把「阈值必须按每字符偏差 vs 字号判、不能按整体比例判」写进注释
      ——回退途中我一度把阈值写成整体 20%，公式行整行差 20% 以上很常见，被整批放过，
      严格对齐掉到 0.854
- [x] **发现 2：中文的字面差异改不了**。放大对比里源用的是方正报宋（`FZBSK`，字面更满、
      笔画更粗），系统里只有宋体（字面约 0.9 em）。这是字体缺失，不是排版问题——
      要彻底还原得随包分发报宋，涉及字体授权，暂不做
- [x] **结构诊断**（源行 vs 目标行的 span 数与字号）：`数字中国` 21/21 行 span 结构完全一致；
      `统计公报` 456/472 行匹配、差的都是 +1/+2（我们把缺字形的符号与中文切成了不同 run）；
      `cs_cl_01` 只匹配 107/155，差的 48 行全是图表页多标签行被重新切分（提取差异，非转换错误）
- [x] 全量 **0.9388 / 0.8734**（块 IoU 0.8054、块召回 0.9358、τ 0.9919），**1173 passed / 2 skipped**

### 2026-12-15 第十六轮：上下标按基线偏移抬升（0.936 → 0.939，对齐 0.868 → 0.873）

- [x] **问题**：PDF 里的上标就是一个「字号 0.73 倍、基线抬高 0.18 em」的 span。我们一直把它
      当普通字排在同一个基线上，`E=mc²` 的 `2` 就落在 `c` 旁边——行宽对得上，但字的位置是错的
- [x] **量了规律**（4 份样本前 6 页）：数学论文 723 个小字 span，字号比峰值 **0.73**（LaTeX
      的 `\scriptsize`），基线偏移中位 **+0.18 em**、p10 −0.24 em，上标 370 / 下标 270；
      `cs_ai` 只有 121 个（脚注标记）；《数字中国》正文 0 个、《统计公报》16 个（都是 0.5 倍 +0.43 em）
- [x] **改法**：`_line_baseline()` 取行内最大字号 span 的 `origin.y` 当行基线；
      `_span_position()` 返回 `round((行基线 − span 基线) × 2)` 写进 `w:position`（half-points）。
      触发条件：span 字号 < 主字号 0.95 倍，且偏移 > 0.08 em
- [x] **为什么不用 `w:vertAlign`**：它只有「上标/下标」两档固定规格，抬升量由 Word 定，
      而 PDF 里每种公式的偏移都不一样（0.18 / 0.30 / 0.43 em 都有）。`w:position` 是任意值
- [x] **验证 Word 精确照做**：构造 position=12 的 8.5 pt 数字，导出 PDF 后基线 118.01、
      正文 124.01——正好高 6.00 pt，与 12 half-points 一致；不写 position 的对照组同基线（163.97）
- [x] **不会误判整行小字**：脚注行、图内标签行的 `main_size` 就是那个小字号，比值不触发
- [x] **数字**：数学类 5 份 0.8972/0.7308 → **0.9056/0.7440**；全量 **0.9388 / 0.8734**，
      块 IoU 0.8007 → **0.8054**，**块召回 0.8653 → 0.9358**（上标归位后块的 bbox 才对得上源）
- [x] 测试：`test_pdf_fixed_layout.py` 新增 `test_span_position_reads_superscript_offset`、
      `test_span_position_reads_subscript_and_ignores_noise`（含「偏移不足 0.08 em」与
      「本行就是小字第」两种不该触发的情形），共 18 例

### 2026-12-15 第十五轮：dy 归一化改按行字号（评测口径）

- [x] **页级 pitch 在公式页失真**：`pitch = 中位字号 × 1.2`，而公式页有成片的 5–8 pt
      上下标，中位字号被压到 4–5 pt。10 pt 正文行只要错 1 pt，`dy` 一除就成了「半行」，
      测出来的是「这一页小字多」而不是「这行排错了」（探针在 `math_pr_01` p3 跑出 6.19
      这种不可能的位置分）
- [x] **改法**：`page_lines` 的行字号从「首个 span」改成「**行内最大 span**」（公式行开头
      常是 5 pt 上标）；`line_position` 的 `dy` 改成逐行用「该行字号 × 1.2」归一
- [x] **数字几乎不动**：全量 0.9360/0.8675 → **0.9361/0.8679**；数学类 5 份 0.8972/0.7308、
      统计服务成效 0.9375/0.9509 → **0.9397/0.9595**。说明数学类的对齐缺口不是口径问题，
      是真实误差（`R`/`E`/`i=1` 这类单字母短行，源 bbox 并入相邻符号）
- [x] 口径更正确（dy 的物理意义就是「这一行的字错了多少」），保留

### 2026-12-15 第十三轮：缺字形的数学符号切 run（0.932 → 0.933，对齐 0.850 → 0.854）

- [x] **真因**：`∥ ∈ ↦ ⊂ ∪ ∇ ∗` 在 Times New Roman 里没有字形——`has_glyph` 对
      `∥ ↦ ∇ ∗` 直接返回 0，对 `∈ ⊂ ∪` 返回非 0 但宽度一律报 1 em（明显是缺省值）。
      Word/LibreOffice 于是自行 fallback（本机实测落日文字体 `MS-UIGothic`），
      实际字宽与字距补偿按 Times 量出来的不一致
- [x] **改法**：新增 `_span_segments(span)`，逐字符查目标字体的 `has_glyph`（按「字体+字符」
      缓存），缺字形的字符单独切成 Cambria Math 的 run；`_run_xml` 按切片产出多 run，
      `_line_tracking` 也按切片量自然宽。实测 `arxiv_math_pr_01` p6 dw 均值 0.047 → **0.020**、
      p90 0.121 → **0.070**
- [x] **踩坑：切分口径太粗**。第一版规则是「非 CJK 的高于 U+00FF 字符」，结果
      `_measure_font("SimSun")` 内部借的是 Helvetica 度量表，`has_glyph` 查不到汉字，
      整段中文被判缺字形全切进 Cambria Math；把 CJK 排除后仍不行——中文样本里 6 个装饰
      方块 `■` 被切走，块 IoU 就从 0.883 掉到 0.866。最终收窄到**数学符号区块**
      （0x2100–0x214F、0x2190–0x21FF、0x2200–0x22FF、0x27C0–0x27EF、0x2A00–0x2AFF、
      0x1D400–0x1D7FF），中文样本回到 0.8834
- [x] **数字**：fixed **0.9330 / 0.8536**；块 IoU **0.7987**（比上一轮 0.8047 退 0.006，
      见下）、块召回 0.8653、τ 0.9922、页匹配 0.9856
- [x] **块 IoU 与位置分分道**：切 run 让行宽更准（位置分 +0.001、对齐 +0.004），但块的
      归一化 bbox 跟着动，块 IoU 退 0.006。保留的判断依据是符号字形从「fallback 到日文字体」
      变成确定落 Cambria Math——Word 里肉眼可见的差别，而块 IoU 在样本间本来就有 ±0.02 波动
- [x] 测试：`test_pdf_fixed_layout.py` 新增 3 条（数学符号切分、中文与装饰方块不切、
      全覆盖文本不切），共 50 例；`test_pdf_font_map.py` 41 例

### 2026-12-15 第十二轮：数学字体改落 Times（0.926 → 0.932，对齐 0.824 → 0.850）

- [x] **先试「公式行转 OMML」，判定这条路不通**：`omml.py` 已有的 `latex_to_omml` 能把
      `f(x)=x^2+1` 生成 `m:sSup`，塞进浮动文本框也能渲染（探针从 972 字节 0 文本修到正常出图，
      根因是框的 `<w:r>` 上没声明 `xmlns:m`）。但导出 PDF 后**字符提不出来**——Cambria Math
      缺 ToUnicode，`f(x)=x2+1` 变成 `() = 2 + 1`。版面指标按文本匹配，公式行会整体失效；
      而且它换来的是「可编辑性」不是「版面精度」，与这条产品线的承诺不符。已记录不再投入
- [x] **真因：数学字体一律落 Cambria Math**。`LMMathItalic10`/`LMMathSymbols10`/
      `LMMathExtension10`/`CMMI`/`CMSY`/`EUFM` 的名字里含 `math`，被最早的 hint 全部吃走。
      但 Computer Modern / Latin Modern 的数学字宽本来就**按 Times 设计**，Cambria Math 的
      字符表普遍更宽
- [x] **改法**：新增 `_DEFAULT_MATH_TEXT = "Times New Roman"`，`_MATH_HINTS` 从「纯子串列表」
      改成「(子串, 目标) 列表」，`lmmat`/`eufm`/`cmmi`/`cmsy`/`cmsl`/`cmex`/`mtmi`/`mtsy`
      落 Times，`msam`/`msbm`/`symbol`（AMS 与 Adobe 私有字形，Times 里没有）留 Cambria Math。
      顺序要紧：`lmmat` 必须在 `math` 之前
- [x] **单页实测**：`arxiv_math_pr_01` p6 dw 均值 0.108 → **0.047**、p90 0.251 → **0.121**，
      命中行 39 → 46；`arxiv_math_ap_01` p3 0.203 → **0.032**、p90 0.514 → **0.059**
- [x] **连带把块 IoU 也拉起来了**：0.7579 → **0.8047**，块召回 0.8242 → **0.8708**
      （公式块原来宽出去 10%，归一化后 IoU 只有 0.5 上下）
- [x] 全量 **0.9318 / 0.8498**（块 IoU 0.8047、τ 0.9926、页匹配 0.9856），
      12228 行里 **85% 严格对齐**
- [x] **新增的已知副作用**：`∥`/`∈`/`↦`/`⊂`/`∪`/`∇` 在 Times 里没字形，会 fallback 到
      系统字体（本机落 `MS-UIGothic`），这几类字符的字宽与字距补偿用的度量表不一致。
      每页只牵扯个位数行，暂不为此做 span 级字体分流
- [x] 测试：`test_pdf_font_map.py` 参数化补 `CMSY10`/`LMMathItalic10`/`LMMathSymbols10`/
      `LMMathExtension10`/`EUFM10` → Times、`MSAM10` → Cambria Math，共 41 例；
      全量 **1161 passed / 2 skipped**

### 2026-12-15 第十一轮：字距基准按目标字体量（0.896 → 0.926，对齐 0.720 → 0.824）

- [x] **中文源有水平缩放 `Tz`**：微软雅黑 12 pt 字实际步进 12.56 pt（1.047 em），PDF 报的字号
      反映不出来。字距补偿原来跳过中文行，现在按「每字 1 em」算基准同样补（0.8961 → 0.8978）
- [x] **字距基准算错了（真正的大头）**：原来一律拿 Times 度量表量自然宽。标题字落 Arial Bold
      后，Times 算出来已接近源宽，`extra` 只剩 1 pt/字，而 Arial Bold 实际宽 13%——
      `w:spacing` 写进去了（docx 里能看到 `w:val="20"`），但补得远远不够。
      改成**按 span 各自的目标字体查度量表**（Arial↔Helvetica、Times、Courier，粗体各一份；
      作者行是「Times 正文 + Arial 上标」混排，整行按主导 span 量会错 14%）
- [x] `SFRM/SFTI/SFBX`（LaTeX 默认衬线族）原来落 Arial，行宽 +8–12%；`sfss`→Arial、`sftt`→Courier
- [x] 去掉 `distribute` 对齐：和字距补偿是同一件事的两个做法，distribute 强制撑满框宽，
      会把按度量算出来的字距抹掉
- [x] **验证过 Word 尊重 run 级 `w:spacing`**：构造 13 字符、字距 0/+20/+40/−20 twips 的 docx
      导回 PDF，宽度 100.7 / 112.5 / 124.5 / 88.8，与理论值吻合（±1 pt）
- [x] **数字**：fixed **0.9255 / 0.8240**（块 IoU 0.7579、τ 0.9901、页匹配 0.9856）；
      12228 行里 **84% 严格对齐**
- [x] **剩余 16% 的构成**（全量逐行拆解）：约 85% 是公式行（`CMMI10`→Cambria Math 字形本身
      宽度不同），换成 Cambria 度量表做基准全量无变化（0.8247 → 0.8240），确认是字形替换的
      固有误差，不是度量问题；其余是 5 pt 图内标签（+5% 刚过线）与 `'1'`/`':='` 单字符行
      （目标 bbox 并入相邻符号，测量噪声）
- [x] **arxiv_cs_ai_01 p1 单页**：未对齐 17 行 → 3 行
- [x] 全量 **1155 passed / 2 skipped**（提交前跑）

### 2026-12-15 第十轮：版面指标换基线锚（块 IoU 被字体描述符污染，改行位置分）

- [x] **查清块 IoU 为什么上不去**：同一行字源块 `h = 28.6 pt`、目标块 `h = 9.9 pt`，但两侧行距
      都是 18.0 pt。根因是源 PDF 的中文字体子集描述符坏掉（`SourceHanSansCN-Regular` 报
      `ascender 1.808 / descender −1.048`，2.86 em），10 pt 字撑出 28.6 pt 的 bbox；同宽不同高
      的框 IoU 上限只有 `9.9/28.6 ≈ 0.35`，量的是元数据差不是版面差
- [x] **新增 `line_position` / `line_aligned`**（`tools/eval_layout_iou.py`）：只用基线纵向偏差
      （按字号 ×1.2 归一，半行内线性给分，权重 0.5）、行首横向偏差（8 pt 内，0.25）、行宽相对
      偏差（10% 内，0.25）。严格对齐 = `dy ≤ 0.15 行距` 且 `dx ≤ 1.5 pt` 且 `dw ≤ 5%`
- [x] **归一化基准踩的坑**：pitch 取「相邻行距中位数」会被海报页的并排行压到 1–2 pt，`dy`
      一除就爆（统计类位置分 0.585、对齐率 0.00）；改成 `median(size) × 1.2` 后回到 0.775–0.854
- [x] **实测（26 份）**：fixed **0.7621 / 0.4639**（块 IoU 0.7064、τ 0.9896、页匹配 0.9762）；
      flow **0.3286 / 0.0771**（块 IoU 0.4345、τ 0.9833、页匹配 0.9085）。分层：中文报告类
      0.93–0.96（行动计划 0.947、发展报告 0.955、数字中国 0.929）、云计算/统计/表单 0.82–0.86、
      **arXiv 双栏论文 0.52–0.78（最大短板）**、全国数据资源 0.642（描述符最坏的一份）
- [x] **两条改法实测否掉，已回滚**：① `_ASCENT_TRIM` 0.24→0.564 能把基线偏移从 −3.4 pt 压到
      −0.1 pt，但整批块 IoU **0.706 → 0.643**（26 份中 12 份变差，最多 −0.244），框下移让密集页
      的框互相挤动；② 按 span `ascender` 自适应框高，`dy` 反而变 **+12.3 pt**——Word 的 exact
      行距下基线 = 框顶 + 行高 − 降部，降部取决于**渲染字体**而非 PDF 描述符
- [x] **结论**：对外口径改用行位置分，块 IoU 降级为历史对照
- [x] **同天续做：行框高度改由字号推（0.7621 → 0.8430，对齐 0.4639 → 0.5045）**。推导出
      `dy = 0.8 × 行距 − 行距 + 0.24 × 字号`，Word 的基线落在框顶下方 0.8 个行距处，所以
      行距 = 1.18 × 字号时 dy 精确归零。**这个规律与字体无关**：同字号下 Graphik（描述符
      正常 1.113/−0.22）与 SourceHanSans（2.86 em）实测 dy 都是 −3.3 pt，因为 bbox 撑到
      2.86 em 时 −0.2×2.86+0.24 = −0.33 em。关键约束是**框高与框内 exact 行距必须同值**，
      只改一处（之前的 ascender 方案）会让 dy 从 −3.4 变 +12.3
- [x] **同天续做：字体映射修三类误判（0.8430 → 0.8608，对齐 0.5045 → 0.5979）**。
      `NimbusRomNo9L`/`CharterBT`/`CMR·CMBX`（LaTeX 衬线）原来全落 Arial，而 Arial 比源
      Times 宽 9.4%（arXiv `dw` 中位 +0.094，修完 −0.003）；`FZBSK/FZSSJW/FZFSK/FZKTJW`
      （方正报宋/书宋/仿宋/楷体，两万多字符的中文主力正文）与 `å®‹ä½“` 这类「UTF-8 字节被
      当 Latin-1 塞进 PDF」的乱码名也全落 Arial。修完扫描 60 个高频字体名逐一核对映射
- [x] **现状**：fixed **0.8961 / 0.7201**（块 IoU 0.7452、τ 0.9900、页匹配 0.9856）；
      flow **0.3284 / 0.0771**。分层：中文报告类 0.94–0.98（行动计划 0.981·对齐 1.00）、
      arXiv 0.81–0.97、中文图表页 0.80–0.90
- [x] **字距补偿（0.8608 → 0.8891，对齐 0.5979 → 0.7201）**：源英文正文两端对齐，行宽含额外
      词间距，按单空格重排后短 6–9%。用 `w:spacing` 把 (源行宽 − Times 自然宽) 摊到每个字符；
      中文行跳过（全角字宽由字号定），差额 >0.15 em 视为字体判错不补。另 `NimbusMonL-Regu`
      （arXiv 代码块）原来落 Arial，等宽字用比例字体渲染让代码行短 20%，补映射到 Courier New
- [x] **评测口径两处修正（0.8891 → 0.8961，页匹配 0.9704 → 0.9856）**：① 页数 1:1 时按页号配，
      原来按文本区间模糊匹配会把 arXiv 第 19 页起整体错位一页（`src19→tgt20`），把对齐的页算成
      错位；② 整行对不上时退回行首 8 字前缀（目标页里相邻几行被合成一行），一个目标行只算一次
- [x] **arXiv 的失分点已精确到单项**：`dy` 中位 −0.00 pt、`dx` 0.02 pt 都归零，只差行宽——
      `CMMI10`/`CMSY` 换成 Cambria Math 后字宽与源不一致
- [x] **中文图表页的 4.5% 行宽差暂时无解**：公共云 p4 源行宽 414.5 pt、目标 396 pt，PDF 报的
      字号（9.1 pt）与实际排布（每字 12.6 pt）对不上，说明源有水平缩放（Tz），字号无法反推
      基准宽。要修得改用「字符 bbox 累加」定基准，未做
- [x] **目标改按类定**（0.90 这个从块 IoU 照搬来的门槛偏低，且行位置分给分宽松，真正该看
      严格对齐率）：单栏中文公文/报告 ≥0.98·对齐 ≥0.95；双栏论文 ≥0.90·≥0.85；
      表单/海报 ≥0.92·≥0.85；全量 ≥0.95·≥0.88。当前全量差 0.054 / 0.16
- [x] 单测：`tests/test_layout_metrics.py` 增 2 条（手算可验的满分/半行位移、缺行不记 0），
      并让 `page_spans` 容忍 2/3 元组。全量 **1135 passed / 2 skipped**
- [x] 文档：`docs/LAYOUT_FIDELITY_BENCHMARK.md` §4.1（根因 + 新指标 + 两条否掉的改法）、
      `docs/INDUSTRY_LEADER_GAP.md` 指标 2 改口径、`docs/baselines/README.md` §12 换表

### 2026-12-15 第九轮：罗马数字列的空格「加粗缩小」抢救（clean 0.58% → 0.49%，病历三档归零）

- [x] **`_roman_reader`**：p13 的 `III` 是真·认不出——整页 OCR 漏、0.35–3 倍八档重渲全空、
      6 倍也认不出裸竖笔。唯一可行组合是**先 5×5 最大值滤波加粗、再缩到 0.3 倍**，
      读出 `111` 后交给 `_fix_roman_column` 变回 `III`
- [x] **`_fill_roman_blanks` 的触发条件**（风险全在这里）：只在「该列已有一个多字母罗马数字
      （`IV`/`VI`）**并且**至少两个非空值全由 `IVX` 或竖笔字符组成」时动手；认出来的东西也必须
      全是这类字符才写回。加粗滤波即使把表格线认成一条也落不进矩阵。`ocr`/`rerender` 缺一不跑
- [x] 数字：官方口径 **0.49 / 0.45 / 0.48**，校对口径 **0.29 / 0.26 / 0.29**；
      病历 **0 / 0 / 0**（p9 22 格、p13 7 格逐格全对）
- [x] 单测：增到 11 条（罗马列空格补认，并锁住「普通列不补」「非法形状不补」）
- [x] 剩余误差构成：全国数据资源 4.39%（官方真值把表头并成两格，10 个字符，占残余 2/3）、
      发展报告 0.18/0.09/0.09、行动计划 0.21/0.21/0.31、云计算 0.14×3——都已到断行/碎片级

### 2026-12-15 第八轮：跨列块按平均字宽切分（clean 0.68% → 0.58%，rotate 0.68% → 0.48%）

- [x] **`_split_by_advance`**（`ruling_grid`）：病历 p9 rotate 的 `开始服用时间 / 停止服用时间 /
      备注` 三格被 OCR 读成一整块。网格 8 条列线都在，但逐列重渲在 190×36 px 格子里只读得出
      `服用时门`，前缀匹配失败，整块塞进第一列。中文印刷体等宽——块宽 454 px、14 字 →
      32.4 px/字，用竖线位置反推切点（1149 → 第 6 字、1343 → 第 12 字）= 6/6/2
- [x] **护栏四条**：纯汉字才用（混排字宽不等）；每段至少 2 字（`腹式呼吸：` 会被切成
      `腹`+`式呼吸：`）；块左右边缘要贴住首末列边界（跨列长句只压住列中一段）；
      字宽 6–90 px、切点严格递增。真合并格切开也无害——同一并查集根仍拼回一格
- [x] 数字：官方口径 **0.58 / 0.55 / 0.48**，校对口径 **0.39 / 0.36 / 0.29**；
      病历 2.80/2.80/**0**（p9、p13 rotate 逐格全对），云计算 0.57 → **0.14** ×3
- [x] 单测：`tests/test_table_structure_fixes.py` 从 8 条增到 10 条（字宽切分、边缘不贴合不切、
      单字段不切）

### 2026-12-15 第七轮：`|` 分隔符直切 + 校对真值口径（rotate 0.84% → 0.68%）

- [x] **`|` 直切**（`_split_spanning_cells`）：病历 p13 表头本来印着竖线（`药品名称|商品名`），
      OCR 整行读成一块但保留了 `|`。原先走「重渲左段 → 按字数切」，34 px 窄表头认不准就整块
      留在左列。现在先看有没有 `|`/`｜`，**切出段数正好等于跨过的列数**时按网格竖线直接分
      bbox，不调 reader。病历 p9 rotate 13.25% → 7.23%、整份 rotate 10.28% → **5.61%**
- [x] **校对真值口径**（`tools/eval_table_cer.py --truth-dir`）：`truth_cells()` 支持人工覆盖，
      读 `{文档名}#p{页号}.json`（`{"cells":[...]}` 或裸数组）。默认仍走 `find_tables()`，
      历史数字保持可比；`tests/表格真值校对/` 只放「官方真值本身错」的页
- [x] 全国数据资源 p18 真值校对：`find_tables()` 把表头并成两格，按图应为对角线角格 + 三列
      表头 + 31 省（35 格）。带 `--truth-dir` 该页 4.39% → **1.75%**
- [x] 数字：官方口径 **0.68 / 0.65 / 0.68**，校对口径 **0.48 / 0.45 / 0.48**；
      病历 2.80/2.80/**5.61**，其余文档不变
- [x] 仍未解决：病历 rotate 剩 `开始服用时间停止服用时间备注` 一块 3 窄表头粘连
      （左段重认读成 `服用时门`，前缀匹配失败），需要「表头行单独扫竖线」的两级表头能力

### 2026-12-15 第六轮：摆正图重认 + 罗马数字列修正（clean 0.74% → 0.68%，rotate 1.00% → 0.84%）

- [x] **文字在摆正图上重认**（`matrix_from_image_bytes`）：原来只把文本块坐标旋过去
      （`rotate_cells`），文字仍是斜 0.7° 那张图认的——`药品名称` 读成 `药品口名称`。
      现在摆正后整页再 OCR 一次，**且只在字数不掉 5% 以上时才换**（重采样会糊掉细笔画，
      行动计划 rotate 实测会从 0% 掉到 0.31%）
- [x] **罗马数字列修正**（`_fix_roman_column`）：OCR 对裸竖笔的 `I` 一律读成 `1`。判据是
      列内上下文——同列已出现 `IV`/`VI` 等多字母罗马数字，则该列全是 `1`/`l`/`|` 的格子
      只能是 `I` 的连写（`11`→`II`、`111`→`III`）。只看单字母 `V` 不做数，避免改坏真数字列
- [x] **行锚的同行判定换阈值**（`build_matrix_anchored`）：`pitch*0.6` 在 q50 下差 2 px 就判错
      （p54 的缝 57 px、阈值 55.2 px），改用 `max(pitch*0.6, min(行高*2, pitch*0.85))`
- [x] 数字：加权 cell CER 0.74% → **0.68%**（clean-200）、1.56% → **0.65%**（jpeg-50）、
      1.00% → **0.84%**（rotate-0.7），**三档全部进 1%**；病历 2.80/2.80/10.28、
      发展报告 0.18/0.09/0.09、云计算 0.57/0.57/0.14
- [x] 踩坑记录：给「行高均匀的网格」保留空行会让「矩阵已铺满网格」的判据失真，把该走
      逐格重认的病历 p9 挡在 refine 外面（0% → 14.02%）。单元格级 CER 与顺序无关，
      空行照删

### 2026-12-15 第五轮：小表解禁 + 跨列块按前缀切开 + 行锚不吃表外文字（clean 2.72% → 0.74%）

- [x] **两行小表解禁**：`detect_grid` 横线门槛 `MIN_ROWS+1` → `MIN_ROWS`、`_guarded_grid` 与
      `matrix_from_grid` 的行门槛放到 2。云计算白皮书 p60（2 行 4 列指标说明表）原来整张丢给
      结构模型，模型把「数据服务云化部署比例 | PolarDB、Snowflake 等…」当一格（p60 27.47%）
- [x] **跨列 OCR 块按前缀切开**（`ruling_grid._split_spanning_cells` + `_consume_prefix`）：
      逐列重渲左段、只用左段**字数**切原串，右段沿用整块 OCR 原文。右段重认会把换行读反
      （`Snowflake…PolarDB、S`），逐段拼回去过不了闸门
- [x] **行锚不再把表外文字塞进末行**（`image_table.build_matrix_anchored`）：锚列第一块以上的
      表标题一律丢，末行以下只在比一个行距更近时并入。可信数据空间 p54 的末格原是
      「附件2：…… + 正文 + 页码 45」38 字怪物，p54 6.94% → **0%**
- [x] **空行不再一律删**：行高均匀的网格里空行是「这格 OCR 没认出来」，删了会让后面整表错位
      （病历 p13 的 `III` 漏认，删行后 4 格连环错）
- [x] 数字：加权 cell CER 2.72% → **0.74%**（clean-200）、3.53% → **1.56%**（jpeg-50）、
      2.17% → **1.00%**（rotate-0.7）；发展报告 3.48/5.87/3.39 → **0.18/2.57/0.09**、
      云计算 4.15/4.15/0.57 → **0.57 ×3**
- [x] 病历 p13 罗马数字到顶：裸竖笔 `II`/`III` 逐格 6 倍重渲认不出（只有 0.45/0.6 倍能读出全角
      `Ⅱ`，`III` 只出 `川`），属 OCR 能力边界
- [x] 全国数据资源 4.39% 定性为**真值自身错误**：`find_tables()` 把表头并成两格
      （`指标样本企业数量地区` / `数据技术企业数据应用企业`），我们按图分成 4 格更准，
      却按「拼不回原串」计错

### 2026-12-14 第四轮：摆正图软阈值扫线——rotate 3.27% → 2.17%

- [x] 根因：倾斜页摆正用双三次插值重采样，1 px 细线被摊成两条浅线。病历 p9 摆正后
      `INK_THRESHOLD=160` 只剩 h=9 / v=3（真实表格 12 竖 / 21 横），一张表都建不出来，
      整页退化成 43 个 OCR 块
- [x] 摆正分支统一改 `SOFT_INK_THRESHOLD=200`（`_single_table` / `_multi_tables` 新增
      `threshold` 参数，透传给 `detect_grids`）：同一张图横线回到 21 条，三张表分段正确
- [x] `_merge_ghosts`：重采样把一条线摊成两条相邻浅线（581 → 573 与 596），列数会翻倍；
      间距不到中位列宽 30% 的取中点合并
- [x] 放宽三条「空白表单」门槛：`matrix_from_grid` 允许 2 列（签章区就是两列）、压缩后
      只剩 1 行也放行、空行超 30% 时改用行高均匀性判断（`_rows_uniform`）而非直接丢表
- [x] **回归修复**：refine 触发条件从「矩阵为空」改成「矩阵行数 < 网格行数一半」。
      否则 `matrix_from_grid` 一旦给非空矩阵就永不走逐格重认，clean 下 p9 反而 0% → 14%
- [x] 数字：加权 cell CER rotate 3.27% → **2.17%**；云计算白皮书 rotate 1.72% → **0.57%**、
      行动计划 rotate 1.87% → **0.00%**、病历 rotate 22.43% → **14.95%**；clean / jpeg 逐格不变
- [x] 仍未解决：病历 rotate 剩余误差是摆正重采样后的认字错（`药品名称|商品名`、
      `开始服用时间停止服用时间` 被连成一块），属 OCR 而非结构问题

### 2026-12-14 锚块合并（行数回到真值）

- [x] **行锚自己也会被拆**：「基于临床数据的创新药智能研 / 发」是两块、间距 52 px，正常行距
      132 px。把间距不到**行距中位数 0.6 倍**的相邻锚块并成一行（`ANCHOR_MERGE_RATIO`）
- [x] 数字：加权 cell CER 6.81% → **4.37%**（clean-200）、7.39% → **5.83%**（jpeg-50）、
      6.51% → **4.08%**（rotate-0.7）；可信数据空间 10.36% → **3.48%**（其 p54 页 21% → 7%），
      15 个「样本 × 条件」格子**零变差**
- [x] 单测：`tests/test_image_table.py` 新增 1 条（锚列被切开的格并回一行）
- [x] 基线文件与文档同步

### 2026-12-14 行锚重建表格（本轮最大一跃）

- [x] **投影的行不可靠**：y 中心聚类把段落型长格切成三四块就变成三四行，可信数据空间 p54
      的 9 行表拆成 28 行
- [x] `image_table.build_matrix_anchored`：挑块数接近各列**中位数**的列当行锚（真实表格每行
      恰好一块），用它切行边界，其余列的块按纵向中心落行；p54 回到 12 行 3 列
- [x] 启用条件：投影结果稀疏（非空率 <0.7）+ 行数变少 + 不比原来更空（否则全国数据资源 p17
      从 4.39% 掉到 35%）
- [x] 模型仲裁简化成一条：**覆盖率 ≥ 四成就用模型**（原来还要求行数不多于投影，会把模型
      挡在门外）
- [x] 数字：加权 cell CER 12.12% → **6.81%**（clean-200）、12.70% → **7.39%**（jpeg-50）、
      11.83% → **6.51%**（rotate-0.7）；可信数据空间 25.39% → **10.36%**，
      15 个「样本 × 条件」格子**零变差**
- [x] 单测：`tests/test_image_table.py` 新增 1 条（长格三块并回一格）
- [x] 基线文件与文档同步（`docs/baselines/README.md` §14、`INDUSTRY_LEADER_GAP.md` 指标 4、
      `LAYOUT_FIDELITY_BENCHMARK.md` §4、`TABLE_STRUCTURE_MODEL.md` §3）

### 2026-12-14 投影 / 结构模型按覆盖率仲裁

- [x] **两条路径各有所长**：投影聚类列整齐但把段落型长格拆成多行（可信数据空间 p38 的
      10 行表被拆成 34 行、73 个非空格铺在 136 格里）；结构模型行列对但彩色底纹表上会并列
      丢字（p54 只填出 7 格 / 37 块）
- [x] `image_table._sparse`：投影结果非空率 <0.7 时判「行被拆过头」，再请结构模型给一份
- [x] `image_table._prefer_structure`：模型非空格 ≥ 文本块四成才采信，否则保留投影结果
- [x] 修掉 `ruling_grid` 转置图行宽算错（`len//宽` 不能整除时差一个字节，竖线一条都扫不到）
- [x] 数字：加权 cell CER 14.06% → **12.12%**（clean-200）、14.65% → **12.70%**（jpeg-50）、
      14.58% → **11.83%**（rotate-0.7）；云计算白皮书 13.32% → **8.45%**（rotate 13.75% → 5.30%），
      可信数据空间 27.77% → **25.39%**，15 个「样本 × 条件」格子**零变差**
- [x] **列边界别被整行标题糊掉**：先按原样算列边界，再剔掉「独占一行、宽过整幅 40%」的块算
      一遍，只有新方案多拆出列且 ≥3 列时才采用（保护本来就没 3 列的表，全国数据资源 p17
      rotate 靠这条保住 4.39%）；可信数据空间 p54 的三列因此不再退化成两列
- [x] 单测：`tests/test_image_table.py` 新增 3 条（稀疏判定、模型覆盖率门槛、宽标题行不糊列缝）
- [x] 基线文件与文档同步（`docs/baselines/README.md` §14、`INDUSTRY_LEADER_GAP.md` 指标 4、
      `LAYOUT_FIDELITY_BENCHMARK.md` §4、`TABLE_STRUCTURE_MODEL.md` §3）

### 2026-12-14 表格结构模型二期（TableFormer，默认关闭）

### 对标清单补齐

- [x] PDF 转 Markdown：`PdfToMarkdownConverter`（标题/列表/表格 + 栏级阅读顺序）
- [x] PDF 转 PowerPoint：`PdfToPptxConverter`（文本层按坐标还原 + 扫描件 OCR 回退）
- [x] 扫描件 → 可编辑 Word：`OcrEditableDocxFallback`
- [x] 目标格式按上传类型动态过滤 + 说明区（UI 多轮迭代定稿）
- [x] 任务列表分页（每页 5 条）+ 删除 + 批量选中/删除/下载
- [x] 页面管理：`EDIT_PAGES`（删除 / 提取 / 重排，`1-3,5` 语法）
- [x] 加水印 / 去文字水印 / 加密 / 解锁 / 标记密文 / 填写表单
- [x] 精细压缩 / PDF/A 归档（Ghostscript，未安装时能力标不可用）
- [x] 扫描件增强 / 比较两个 PDF / 文档解析 + MD/Word/JSON 导出
- [x] 静态资源缓存破坏（`?v=N`）+ Tab 分区 UI 重构

### 产品路线图 P0（M1–M3 全部完成）

- [x] **A1 双层 PDF** — 核实已具备（OCR 写 `render_mode=3` 隐藏文本层 + 保留原图），无需重复开发
- [x] **A2 自动脱敏** — `SMART_REDACT`，身份证 MOD 11-2 / 银行卡 Luhn 校验防误报，黑条底层删除
- [x] **A3 质量评分** — `QUALITY_REPORT`，3-gram 文本召回 + 逐页渲染相似度 + 缺页/丢字检测
- [x] **A4 发票台账** — `INVOICE_LEDGER`，批量发票 → Excel（数值金额 + SUM 合计 + 未识别 sheet）
- [x] **A5 批量模板** — CLI `batch --template rules.json`，JSON 规则避免分隔符歧义
- [x] **A6 CLI** — `info` / `convert` / `ops` / `batch` 四命令，注册 `convert-tool` 入口
- [x] **A7 结构化抽取** — `EXTRACT_FIELDS`，发票/合同/简历模板 → 稳定 JSON（含 `missing`/`coverage`）
- [x] **A8 分类归档** — `CLASSIFY_ARCHIVE`，按模板命中数分类打包 ZIP + 清单 JSON
- [x] **B2 栏级阅读顺序** — `reading_order.py` 零依赖两阶段排序，已接入 PDF→Markdown

## 🎯 新增目标：图片导出与像素格式转换（2026-12-16 已确认，P0/P1 与 P2 第一批已实施）

> 目标口径见 `docs/PROJECT_GOALS.md` §6.3，技术方案与验收见 `docs/FORMAT_EXPANSION_PLAN.md` §8。
> 定位：图片导出中心（美图类易用性 + 专业工具完整性），**普通模式 + 高级像素格式面板**；
> 先分清文件格式转换、像素格式转换（颜色模型/通道/位深/Alpha/色度采样）、导出与光栅化。

- [x] **P0（第三十九轮已实施）**：JPG/PNG/WebP/BMP/GIF/TIFF/ICO 互转（42 方向）+ HEIC → 7 种栅格图；
      质量/目标体积压缩（JPG/WebP）；透明保留/转白/黑白/自定义底色；最大宽高缩放、DPI、旋转翻转、EXIF 摆正；
      元数据清除/去 GPS/保留；RGB/RGBA/灰度/索引色、Alpha 增删/拍平、JPEG 色度采样 4:4:4/4:2:2/4:2:0；
      API 参数 + 任务持久化 + 前端「图片导出与像素格式」高级面板；场景预设（网页/电商/证件照/打印/扫描/截图）。
- [x] **P1（第四十轮已实施）**：黑白二值 1-bit、TIFF CCITT G4/LZW/ZIP、16-bit PNG/TIFF、调色板量化+抖动；
      多页 TIFF、ICO 多尺寸、GIF/WebP 动图保留/首帧；ICC 色彩管理（保留/剥离/sRGB/Display P3/Adobe RGB）；
      指定文件大小压缩已在 P0 的 JPG/WebP 目标体积模式落地。
- [x] **P2 第一批（第四十一轮已实施）**：AVIF 编解码（Pillow 内置 libavif，零新增依赖）、HEIC 编码（复用 pillow-heif x265）、PSD 合并图 → 9 种栅格 + PDF；能力矩阵 154 转换 / 178 总能力。
- [x] ~~**P2 其余（已收口不做）**~~：JXL（插件 GPL-3.0 阻塞）；CMYK 印刷链路（缺少可再分发 ICC，拒绝假 CMYK）；HDR（浮点/EXR 编码与 tone mapping）；PDF→位图复用现有能力，SVG 输入仍不做（评估见 `docs/FORMAT_EXPANSION_PLAN.md` §8.4）。
- [x] **P2 第二批（第四十二轮已实施）**：相机 RAW 只读解码（可选 `raw` extra：rawpy/LibRaw），→ 9 种栅格 + PDF 10 条；能力矩阵 164 转换 / 188 总能力。
- **边界**：自动抠图/美颜不纳入；raw pixel/通道序不进主界面；全程本地离线、默认不覆盖原文件、有损与元数据清除明示。

## ⏸ 遗留：待材料 / 待决策后启动

> 每项都已做可行性验证，**不是没做，是缺启动条件**。拿到材料后按下面方案直接开发。

### L1. OFD 支持（需真实样本）

- **现状**：库方案已验证不可行（`docs/OFD_FEASIBILITY.md`）
  - `easyofd` 默认输出图片型 OFD（文本不可编辑）；开文本模式后库自己解析崩溃（`KeyError: '@Size'`）；硬编码 `./test` 临时目录，并发与二次调用必崩
  - 已卸载，未进入项目依赖
- **启动条件**：收集 ≥3 类真实 OFD 样本 —— ① 电子发票 OFD ② 带图片的政务公文 OFD ③ 多页 OFD
- **方案**：自研只读解析（OFD → PDF / TXT）
  1. `zipfile` 解容器，`xml.etree.ElementTree` 解析 `OFD.xml` / `Doc_0/Document.xml` / `Pages/*/Content.xml`
  2. `ofd:TextObject` / `ofd:ImageObject` 按 Boundary 坐标复用 PyMuPDF 重绘
  3. 写方向（PDF→OFD）需求弱、成本高，暂不做
- **预估**：4–6 周（字体映射与坐标换算为主要难点）
- **相关**：`docs/PRODUCT_ROADMAP.md` B1

### L2. 版式还原剩余部分（浮动图 / 公式定位，需真实复杂版面样本）

- **现状**：栏级阅读顺序**已完成**（`docs/LAYOUT_FEASIBILITY.md`）
  - 验证结论：`pymupdf_layout` 只给区域不给栏级顺序，且须锁 `PyMuPDF==1.28.2` + 93MB 依赖 → 未引入
  - 自研 `reading_order.py` 已解决双栏顺序（line 级分栏 + 跨栏元素定位）
- **进展（2026-12-11）**：真实样本门禁已建立并纳入含公式的真实论文
  - 新增 `tools/eval_real_fidelity.py` + `tests/test_real_fidelity_gate.py`，对 `tests/测试文件/` 真实样本跑 PDF→Word
  - **口径修正**：逐行 3-gram 在真实文档上严重失真（行边界差异导致重排被误判成丢字，样本上虚低 15%）；改用字符级召回（顺序无关）+ 去空白 3-gram（保序）
  - 样本 `利用正射影像立体像对的无人机测图系统.pdf`（双栏 + 跨栏浮动图 + 行内/行间公式）：字符级召回 **0.9995**，锚点 6/6，公式符号 `∆`/`tan`/`ln` 一字不差
  - **已知局限**：公式不是 OMML 可编辑公式（`oMath`=0），是碎片化普通文本；`line_overlap_threshold` 调参无效（内容并未丢失）
- **进展（2026-12-13）**：全量保真基线 + 跨页表格专项门禁完成
  - 新增 `tools/eval_fidelity_baseline.py`：32 份 PDF 全量跑，文本层用同源文本层当真值，扫描件冻结文本指纹；产物 `docs/baselines/`（README + JSON + Markdown）
  - 指标口径：只统计实义字符（中日韩/字母/数字），避免目录引导点造成假阳性
  - 结果：文本层 21 份，平均字符召回 **0.9979**，最低 0.9852；扫描件 9 份走 OCR 引擎跑通
  - **修掉一个真实丢字缺陷**：`restore_degenerate_tables()` 把整段叙述的合并单元格当退化行重建，导致 `申报评审信息_表格跨页.pdf` 召回仅 0.7666；加覆盖度守卫后 **0.9998**
  - 跨页表格专项门禁：`tests/test_table_fidelity_gate.py`（守卫单测 + 真实样本召回 ≥0.99）
  - 手写/拍照/扫描件 OCR 抽样基线：手写混排 1.0、水印件 1.0、公章遮挡拍照 0.9706、身份证 0.8947（真值含隐私，不入库）
  - 语料扩到 **52 份**：新增 `tools/fetch_public_corpus.py` + `tools/public_corpus.json`，一键下载公开语料（政府报告/统计局公报/arXiv）到 `tests/测试文件`，`公开-` 前缀区分；合并基线见 `docs/baselines/corpus_baseline.md`
  - 按类别出数：发票 7 份 1.0、普通文档 17 份 0.9965、中文公开报告 11 份 0.9982、arXiv 论文 7 份 0.9670；证件/扫描件走 OCR 无真值
  - 基线工具加 `--timeout` 子进程超时 + 逐份落盘，解决「一份卡死拖垮整表」；实测 2 份 arXiv 论文超 150 秒（一份 17 分钟未返回），**已修**（见下「慢页性能」）
  - **慢页性能（2026-12-13 续修）**：arXiv 图册论文 50 页 12 分钟，定位到单页 2850 个图片 XObject；
    新增 `image_flatten.py` 聚块栅格化（≥200 图/页 → 相邻图片并块、整块位图、原图 redact），
    第 5 页 >9 分钟未跑完 → **14.7 s**；分块并行的触发线从 200 页降到 **30 页**（15 页/块、默认 3 进程），
    50 页整份 12 分钟 → **70.9 s**，lg_02（54 页矢量密集）42.6 s、math_na 17.4 s、cv_02 42.3 s；
    进程池因内存被杀（`BrokenProcessPool`）时自动退回单进程，不再把提速手段变成失败原因
  - **静默丢页**：`公开-arxiv_cs_ai_01.pdf` 第 7 页被 pdf2docx 吞（默认 `ignore_page_error`，
    日志一行 `Ignore page 7`，用户拿到少一页的 Word）；改为 `raw_exceptions=True` + 逐页修复，
    解析失败的页用固定版式落版后合并，34 页全文无缺页（31.7 s），用例 `tests/test_pdf_page_repair.py`
  - **病例类目缺样本**：医疗分类规则已加（文件名含病例/病历/诊断/处方/检查报告），→ 2026-12-14 已补 3 份公开样本
  - **超大文档分块转换**：`docx_chunks.py` + `_convert_pdf2docx_chunked`，>200 页按 100 页切片、默认 3 进程并行、逐块进度、zip 级合并（body 片段直拼 + 图片按内容去重 + 扩展名声明补齐）；911 页 111 MB 样本从「4 分钟无响应」变为 **3.47 分钟跑完、字符召回 0.9996、产物 180 MB**；编号列表场景自动退回 python-docx 合并
  - 新增 `tests/test_docx_chunks.py`（合并文字/图片/分页、关系可解析、切片页数）
  - **规模体检**（`tools/audit_scale.py` + `docs/SCALE_AUDIT.md`）：911 页样本实测
    TXT 1.3 s、MD 66.8 s、PNG 29.2 s、PPTX 7.8 s、DOCX 3.47 min、180 MB DOCX→PDF 44.5 s；
    修掉「导图/导 PPT 被 200 页上限挡住」的自相矛盾（独立 `CONVERT_MAX_IMAGE_PAGES`、
    `CONVERT_MAX_PPTX_PAGES`，默认 2000，导图补逐页进度）
  - **未修：分页漂移**——pdf2docx 用段落间距表达绝对位置又叠加页边距，20 页转回 32 页、
    911 页转回 1410 页（1.55x）；边距归零能修页数但版面偏移 67 pt，需引擎级改造
  - **新增「原始版式」引擎**（`pdf_fixed_layout.py`，`CONVERT_PDF_FIXED_LAYOUT=1`）：文本行写成
    绝对定位文本框 + 位图按坐标入框 + 矢量图形渲染底图，页数严格等于源页数；
    实测 1 页→1 页（pdf2docx 是 2）、20 页→20 页（pdf2docx 33，像素差异 0.0353 vs 0.0410）、
    911 页→911 页（约 3.5 分钟、165 MB、召回 1.0）。代价是文本框不参与重排、表格退化为文字，
    因此票据仍走 `pdf_form_layout`
  - **已接 UI 二选一**：目标为 Word 且来源含 PDF 时，前端显示「可编辑（flow，默认）/ 保留原版式（fixed）」，
    逐任务持久化（老数据无该字段按默认），接口 `layout=flow|fixed` 非法值 400；
    引擎选择优先级 任务模式 > `CONVERT_PDF_FIXED_LAYOUT`；默认仍是可编辑，保留原版式由用户显式选
- **进展（2026-12-14）**：病例/证件类目补样本 + 稀薄文本层缺陷修复
  - 公开语料扩到 **31 份**（`tools/public_corpus.json` 新增 10 条，全量 63 份 PDF）：医疗 3 份
    （黑龙江省病历基础模板 77 页 50.7 MB、WS/T 500.34 入院记录 61 页、WS/T 500.4 西药处方 21 页）、
    证件 3 份（湖北政务居民身份证样证、护照样图、山东政务机动车行驶证样本，均为官方「样本/样证」，
    带水印、虚构或已遮挡信息；**不收真实个人证件与真实病历**）
  - 医疗类实测：病历模板 77 页字符召回 **0.9970**（保序 3-gram 0.9109，21 s）、入院记录 **1.0**、
    西药处方 **0.9999**，医疗表格与章节标题均完整
  - **行间公式样本 1 份 → 5 份**（新增 arXiv `math.AP`/`math.PR`/`math.ST`/`math-ph`，
    与既有 `math.NA` 合计）：字符召回 **0.9995**，`oMath` 数 370/658/174/90/62，保序 3-gram 0.95–0.98
  - **修掉「稀薄文本层」真缺陷**：证件扫描件常带 3–13 个字的文本层（`样图：`、`车辆行驶证（样本） 1`），
    旧判定「任意一页有非空文本即算文本层」让它们走坐标重建 → Word 里只剩那几个字 + 原图，
    证件正文根本没跑 OCR。新增 `converters/text_layer.py`：全文实义字符 < `max(50, 20×页数)`
    且图片平均覆盖率 > 30% 才降级为扫描件；空白矢量表单（只有表格线 + 标题）不受影响
  - 实测反转：行驶证 11 字 → **119 字**、护照样图 3 字 → **937 字**（含第二页护照资料页）；
    身份证样证 143 字（`样证` 水印被读成 `祥证`，属水印干扰）
  - 单测 `tests/test_thin_text_layer.py`（8 条：稀薄判定、空白表单不误判、DOCX/TXT 回退、无回退报错）
- **进展（2026-12-14 续）**：补上「版面相似度」与「扫描件 CER」两项长期缺指标
  - 新增 `tools/eval_layout_iou.py`：源 PDF → DOCX → Word/WPS 导回 PDF，归一化文本块
    IoU + 阅读顺序 Kendall τ + 页匹配率；页对齐按「实义字符全文偏移区间」而非页号/3-gram
  - 公开语料 31 份实测：**可编辑** 块 IoU **0.4346** / 块召回 **0.3795** / τ **0.9853** /
    页匹配 0.933；**保留原版式** 块 IoU **0.6751** / 块召回 **0.8407** / τ **0.9929** /
    页匹配 0.9827（扫描件 3 份跳过）
  - 结论：**阅读顺序已达标**（0.985/0.993），短板是块位置与块保留；表格类在固定版式下
    块召回仅 0.35（表格进文本框后无表格结构），与文字类 0.98 差距明显
  - 新增 `tools/eval_ocr_cer.py`：公开 PDF 文本层当真值，渲染后按 200/150 dpi、JPEG q50、
    0.7° 歪斜、弱光噪点五种条件合成扫描件，测字符召回/精确率 + 行级 CER
  - 首批结果：字符召回 **97.0–98.4%**；行级 CER 在表格/多栏页被「切分不同」污染
    （报纸样本字符召回 98.4%，同页 CER 却是 0.969），因此 **CER ≤1% 暂不能作为验收口径**
  - 指标函数单测 `tests/test_layout_metrics.py`（IoU、Kendall τ、页对齐、行级 CER 语义）
- **进展（2026-12-14 续二）：本轮三项按优先级做完**
  - **① 页数膨胀——根因不是缺「行级片段合并」，而是标题误拆**：`restore_title_center`
    原来「run ≥15 pt 即标题」+「整段都是标题 run 就整段居中」，而卫生标准正文本身
    17.2/20.2 pt，于是每行被拆成独立居中段落 → 61 页变 336 页。改为相对判定
    （`max(12, 1.5×本段正文字符加权中位字号)`、候选 run 2–40 字、只有段内确有更小正文 run
    才拆、整段标题字号≤40 字才居中、相邻标题 run 合并为一段）
  - 实测：住院记录 336→**123** 页、处方 108→**45**、黑龙江 95→**84**；发票标题仍居中（22 pt
    CENTER），`--only 发票` 7 份字符召回仍 1.0000；单测 +2 条（大字号公文不拆不居中、
    连续标题 run 合并）
  - **② 单元格级 CER 落地**：新增 `tools/eval_table_cer.py`（真值 `find_tables` 单元格，
    预测走区域识别 + 行列重建，逐格贪心匹配），结果落 `docs/baselines/table_cer.*`。
    规则网格表 **0.21%–4.39%**，电子表单 22%–60%，无框线报告表 **64%–84%**
  - **③ 表格结构保留**：新增 `tables/ruling_grid.py`——二值化后逐行扫连续黑段找横线、
    转置后找竖线，最长横线定边界，并查集把「边界没线」的相邻格子并成一格（合并单元格
    自动还原）；有框线优先走它，无框线回退投影聚类。门槛 3–12 列 / ≥3 行 / ≤200 格
    （21 列的表单硬套会掉分：0.2430→0.4579，已用门槛挡住）
  - 倾斜页先估角度摆正再扫（±3° 内 0.5° 步长，摆正后文本块坐标同步旋转）：
    `可信数据空间发展行动计划` rotate-0.7 从 0.8233 → **0.0187**
  - **顺带修掉「乱码文本层」**：字体缺 ToUnicode 的 WS/T 500 系列私用区占比 3.85%–5.28%
    （正常 0–0.30%），旧逻辑当可用文本层直接转出乱码；`text_layer` 加「私用区 >2% 即降级
    OCR」，代价是这两份文档转 Word 从约 1 分钟升到 4–5 分钟
  - **仍差**：无框线报告表的结构识别（需要 PP-Structure/TableMaster 一类模型，规则法补不上）；
    三线表分支试过会回退已撤掉
  - 新增单测 `tests/test_ruling_grid.py`（6 条：网格检出、跨行单元格合并、无框线回退、
    网格外文本忽略、倾斜摆正、正立页角度为 0）+ `tests/test_table_cer_metrics.py`（6 条 CER 口径）
  - **又修掉一个整份失败**：arXiv `math.ph` 文本层含 NUL/控制符，固定版式抛
    `ValueError: All strings must be XML compatible`；新增 `converters/xml_text.py`
    按 XML 1.0 合法字符集清理，用在固定版式、表单版式、版面修复 pass、PDF→PPTX 四处；
    该样本固定版式 2.8 s 成功（单测 `tests/test_xml_text.py` 6 条）
  - **基线口径同步**：两份乱码文本层的卫生标准不再计入版面 IoU 基线（无可信真值），
    参与样本 28 → 26；重跑后 **可编辑** 块 IoU **0.4410** / 召回 **0.3881** / τ 0.9849 /
    页匹配 0.9355，**保留原版式** 块 IoU **0.6928** / 召回 **0.8749** / τ 0.9928 / 页匹配 0.9821
- **仍缺样本**：
  - 浮动图**环绕文字**（现有样本的图1 是跨栏，非环绕排布）
  - ~~行间公式样本仅 1 份~~ → 2026-12-14 已补到 5 份（math.AP/PR/ST/ph/NA）
  - ~~跨页表格已有文本层样本但未做专项门禁~~ → 2026-12-13 已完成
- **启动条件**：真实复杂版面样本 —— 含浮动图环绕文字、跨页表格、行间公式的 PDF ≥5 份
- **方案**：
  1. 先扩展现有启发式（图片区域 bbox + 文本绕排判定），零依赖
  2. 若样本证明不足，再评估引入 `pymupdf_layout==1.28.2`（需同时锁定 `PyMuPDF==1.28.2`，README 注明版本耦合）
- **预估**：启发式 2–3 周；模型增强另评估
- **相关**：`docs/LAYOUT_FEASIBILITY.md`、`docs/PRODUCT_ROADMAP.md` B2

### L3. PDF 原地文字编辑（需明确产品边界）

- **现状**：页面级编辑已完成（删除/提取/重排）；文字/图片的原地改排未做
- **原因**：PDF 是绝对定位的绘制指令流，改字需擦除原内容 + 重建版面，实为自研排版引擎
- **启动条件**：明确哪些场景必须原地编辑（若只是"改内容"，现有替代路径已可用）
- **现有替代路径**：① 扫描件 → 可编辑 Word/PPT → 再转 PDF ② 标记密文/去水印删除旧内容 → 叠加新内容
- **预估**：完整编辑器 >16 周，不建议立项

### L4. PDF 签名 / 翻译（已决定不实施）

- [x] ~~**PDF 签名**~~ — 需 CA 证书与信任链，自签证书无法律效力；本地工具不应承担合规责任
- [x] ~~**PDF 翻译**~~ — 依赖翻译引擎 + 版面重排，语义精度无法保证；且"翻译保留版式"（路线图 B4）依赖 L2 完成
- **若未来重启**：签名走"对接签章服务"而非本地自签；翻译先做 L2 再评估

## 最终状态

```
对标清单 30 项：28 已实现 · 2 不实施（签名/翻译）
产品路线图：M1–M3 全完成 · M4/M5 前置验证完成，待材料
质量基线：1056 passed · 2 skipped · ruff/mypy/format 全绿（数字以实测为准）
能力：96 项 · 77 条转换 · 本机 0 条不可用（Office→PDF 走 WPS/Office COM）
发布：v1.0.0（tag 已推，Actions 产 Windows 绿色版 zip）
安装包产物：已随第三十八轮移除（现仅保留绿色版）
Git：origin/main 同步
```

### 1.0.0 收口（2026-12-12）

- [x] **Office → PDF 内置引擎**：`OfficeEngine`（LibreOffice → WPS / Microsoft Office COM → 内置排版），PowerShell 脚本 + 以产物为准，`doctor` 显示引擎
- [x] **打包断点①**：`server.spec` 用 `collect_all` 收 `rapidocr_onnxruntime` 的 `config.yaml` 与三个 ONNX 模型，否则扫描件 OCR 报 `No such file`
- [x] **打包断点②**：上传限额贯穿路由层与用例落盘层（`Container` 统一实例化，6 个用例透传），避免 `CONVERT_MAX_UPLOAD_MB` 被兜底默认 100 MB 压回
- [x] ~~**Inno Setup 安装包**~~（2026-12-16 第三十八轮移除，仅保留绿色版）
- [x] **LICENSE / tag / CI**：MIT、`v1.0.0`、`.github/workflows/release.yml`（tag 触发跑测试 + 打包 + 发布）
- [x] **38 份真实样本全量回归**：72 个任务，66 成功，6 例为策略拒绝（加密 PDF 需密码 / 超 100 MB 上传上限）
- [ ] **代码签名**：无 EV/OV 证书，exe 未签名，SmartScreen 会拦一次；仅保留绿色版，无安装器

## 备注

- 每项完成后：补测试 → 全量 `pytest` + `mypy` + `ruff` → 更新本文件状态 → 提交
- 提交信息控制在 20 字以内
- 遗留项启动前先确认"启动条件"已满足，避免无样本开发导致返工
