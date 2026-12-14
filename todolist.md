# 待办清单

对标 `docs/FEATURE_GAP.md`（30 项）与 `docs/PRODUCT_ROADMAP.md`（产品路线图）的执行记录。
状态：已完成项均已测试验证并提交推送；遗留项均已做可行性验证，写清了启动条件与方案。

## ✅ 已完成（对标清单 28 项 + 路线图 P0 八项）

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
发布：v1.0.0（tag 已推，Actions 产 Windows 免安装包）
安装包：dist/installer/convert-tool-1.0.0-setup.exe（141.6 MB，未签名）
Git：origin/main 同步
```

### 1.0.0 收口（2026-12-12）

- [x] **Office → PDF 内置引擎**：`OfficeEngine`（LibreOffice → WPS / Microsoft Office COM → 内置排版），PowerShell 脚本 + 以产物为准，`doctor` 显示引擎
- [x] **打包断点①**：`server.spec` 用 `collect_all` 收 `rapidocr_onnxruntime` 的 `config.yaml` 与三个 ONNX 模型，否则扫描件 OCR 报 `No such file`
- [x] **打包断点②**：上传限额贯穿路由层与用例落盘层（`Container` 统一实例化，6 个用例透传），避免 `CONVERT_MAX_UPLOAD_MB` 被兜底默认 100 MB 压回
- [x] **Inno Setup 安装包**：`installer/convert-tool.iss` + `build_installer.ps1`，`PrivilegesRequired=lowest` 免 UAC，自带简体中文语言文件
- [x] **LICENSE / tag / CI**：MIT、`v1.0.0`、`.github/workflows/release.yml`（tag 触发跑测试 + 打包 + 发布）
- [x] **38 份真实样本全量回归**：72 个任务，66 成功，6 例为策略拒绝（加密 PDF 需密码 / 超 100 MB 上传上限）
- [ ] **代码签名**：无 EV/OV 证书，安装包与 exe 均为未签名，SmartScreen 会拦一次；脚本已留 `-Sign` 位

## 备注

- 每项完成后：补测试 → 全量 `pytest` + `mypy` + `ruff` → 更新本文件状态 → 提交
- 提交信息控制在 20 字以内
- 遗留项启动前先确认"启动条件"已满足，避免无样本开发导致返工
