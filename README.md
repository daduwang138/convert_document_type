<div align="center">

# 文档格式转换器

**本地运行 · 文件不上传云端 · 一套工具处理 202 项文档任务**

[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com/)
[![Version](https://img.shields.io/badge/version-1.5.0-orange.svg)](pyproject.toml)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)](#快速开始)

[核心特性](#核心特性) · [支持范围](#支持范围) · [快速开始](#快速开始) · [使用方式](#使用方式) · [HTTP API](#http-api) · [性能与质量](#性能与质量) · [文档](#文档)

</div>

## 简介

面向日常办公的**离线文档处理工具**：Python 后端 + 单页 Web 界面 + 命令行 + HTTP API。转换、OCR、公式识别和文档操作都在本机完成，运行期可完全离线，并统一以保真度标签（`high` / `lossless` / `best_effort`）说明能力边界。

变更见 [CHANGELOG.md](CHANGELOG.md)，公开精度与性能看板见 [docs/BENCHMARK.md](docs/BENCHMARK.md)。

## 核心特性

- **本地优先**：默认绑定 `127.0.0.1`，无需任何外部 API key；任务与结果按 TTL 自动清理。
- **格式转换（177 条）**：覆盖图片、PDF、Office、表格数据、文本、Markdown、HTML、邮件、EPUB、漫画等 **33 种源格式 → 24 种目标格式**。
- **文档操作（24 项）**：合并、拆分、旋转、裁剪、页码、水印、压缩、加密、脱敏、表单、批注、差异比较、字段抽取、发票台账、分类归档，以及改字/删字/换图等块级编辑。
- **OCR 与版面分析**：扫描件转可搜索 PDF / TXT、版面分析、阶段化 OCR 流水线；引擎按 **RapidOCR > Tesseract > Windows OCR** 自动选择，拍照件支持透视与弯曲矫正，表格小字自适应放大，漏识别行可按证据补回。
- **PDF→Word 页数与版面双守护**：支持「可编辑 / 保留原版式」。自动模式先完成版面修复，再核验页数与版面：达标保留可编辑结果；页数/版面不达标时自动兜底优先改用 `document_ir` 可重排/混合渲染（正文、标题、列表、表格可重排，不再整份替换为文本框），仅当可重排渲染失败或超出自动兜底页数上限（>200 页）才退回固定版式，固定版式仍失败则整页原图落版；页数一致改为优化目标，显式选择「保留原版式」仍严格按固定版式页数对齐。≥800 页直接走固定版式。显式选择「可编辑」（`layout=flow`）时不做页数回退，页数可能多于源文件（单页高密度多栏保护改为先尝试可重排/混合，失败才固定版式）。固定版式与流式均支持公式转 OMML、跨页表头回填、多级表头与浮动图注归位。任务列表直接展示 PDF→Word 的**产物形态**（可编辑 / 部分定位 / 保留原版式 / 整页图片）、文本框占比、表格数与页数一致性（显式 `flow` 不额外启动 Office 数页数，未测得页数时如实显示「页数未核验」）；产物形态按最终 DOCX 实际结构判定（文本框段落占全部文字段落 ≥95% 或正文段为 0 记为保留原版式），未选保留原版式却得到文本框定位或整页图片时给出自动落版/回退提示。
- **绿色免安装版**：只保留绿色免安装版，目标电脑无需 Python；复制目录或 zip 后双击 exe 即可使用。

## 支持范围

### 格式转换（177 条）

| 类别 | 支持内容 |
|---|---|
| 图片与像素格式 | JPG / PNG / BMP / TIFF / WebP / GIF / ICO / AVIF / HEIC **九种栅格格式两两互转（72 个方向）**；PSD 合并图、相机 RAW（CR2/CR3/NEF/ARW/DNG 等，可选 `.[raw]`）可导出 9 种栅格图与 PDF。支持质量/体积压缩、DPI 与宽高、透明底、色彩模式、TIFF 压缩、多页与动图、ICO 多尺寸、ICC 转换、旋转翻转、元数据清理。 |
| 图片与其他 | 图片 → PDF、表格截图 → Excel、多图合成（网格 / 纵向 / 横向长图）。 |
| PDF 输出 | PDF → 图片（PNG / JPG / JPEG 2000 / TIFF）、文本、Markdown、HTML（语义 / 保真）、XML、RTF、Word、PPT、Excel（扫描件表格自动 OCR 重建）。 |
| Office | Word / Excel / PPT → PNG / JPG；Office / 文本 → PDF；Word → 文本 / Markdown / HTML；Excel → CSV / TSV / JSON / HTML / XML。自动按 **WPS / Microsoft Office COM → LibreOffice → 内置 Word 兜底** 选路。 |
| 表格与结构化数据 | CSV / TSV / JSON / YAML / XML / Excel 互通；支持多工作表、类型与合并单元格保留。 |
| Office 与开放格式 | DOCM / DOTX / XLSM / XLTX / PPTM / PPSX / POTX 按 OOXML 读取并输出去宏格式；ODS → XLSX / CSV；ODP → PPTX。 |
| 文本、网页与电子书 | Markdown → HTML / 文本 / Word / PDF / JSON / LaTeX；HTML / EML → 文本 / Markdown / HTML；EPUB → 文本 / Markdown / HTML（无 DRM）；CBZ → PDF。 |
| 加密 PDF | 格式转换在格式转换页输入打开密码，本地解密后转换；文档操作无统一密码入口，提交时直接拦截并提示先用「加密 / 解除密码」操作（`action=decrypt`）解锁；密码不写入任务元数据。 |

> Office → PDF / 图片、Office 混合合并和 Word/PPT 真合并依赖本机办公套件。干净 Windows 请安装 **WPS、Microsoft Office 或 LibreOffice**，否则相关能力标为不可用并提示安装；Word 转 PDF/图片有内置兜底，复杂版式仍建议安装真实 Office。`.odt` 不使用 WPS COM（会挂起），仅尝试 LibreOffice / 真 Word 或内置解析。

### 文档操作（24 项 / 7 类）

- **页面与版面**：合并、拆分、旋转、裁剪、页码、空白页、N-up 拼版、海报切瓦片、纠偏、书签目录、压缩。
- **安全与表单**：加密、脱敏、表单字段、批注扁平化、签名图。
- **内容编辑**：块级编辑（`pdf_edit_content`）统一处理改字、删字、换图、贴图、签名与批注；改字继承字号与颜色，擦除保留框线与底纹。
- **比较与分析**：批注导出（JSON）、差异比较、字段抽取、发票台账、分类归档。
- **合并**：Word / PPT / Excel / 图片与 PDF 混合合并为 PDF；可按页导出 PNG/JPG ZIP；支持 Word / PPT 真合并。

### OCR 与版面分析

- 扫描件 → 可搜索 PDF / TXT；支持阶段化 OCR 流水线、版面分析、公式候选识别（标注「需人工校对」）。
- 表格单元格自动放大与低置信重试，低清框线重建，坐标映射回原始裁剪图。
- 版面解析内部库（`document_ir`）：已具备逐字 `CharBox`（P1-03）与几何区域划分 + 递归 XY-cut 任意栏数阅读顺序（P1-04，含判定依据 `reasons`），作为后续段落合并/版面理解阶段的底层库提供；**默认转换链路未接入**（P1-08 的 `model` 引擎为可选灰度接入，见下），不改变默认转换输出或能力计数。当前基线：阅读顺序 Kendall τ 均值 0.9989（达标），300 区域 AI 看图核对类型/位置/双达标为 85.67%/85.33%/79.0%（未达 90%，失败台账与复现方式见 `docs/baselines/20261229_p104_region_layout.md` 与 `docs/DESIGN.md`）。
- 段落合并内部库（`document_ir/paragraphs.py`，P1-05）：`group_line_indices` / `group_lines_into_paragraphs` / `lines_to_paragraph` / `merge_page_paragraphs` / `merge_document_paragraphs` 把区域视觉行合并成 `Paragraph`（写入 `Region.block`），处理英文断词连字符与中西文空格，段内不输出 `\n`；供 P1-06 使用，**未接入现有转换路由**，能力计数与前端 `?v=` 不变。基线（用户确认的 Acrobat 导出 Word 交叉筛选 + AI 看图抽检伪真值子集替代完整 P1-07，存在选择偏差）：全池 103 页段落切分 F1 **0.9217**（heldout **0.9494**），写真实 `.docx` 正文段落强制换行占比 **0.0%**（均达标）。24 页 AI 看图抽检（非用户亲核）：评分边界标签准确率 **98.84%**、`page_ok` **21/24（87.5%）**，但彩色 `<w:p>` 外框与完整视觉段落严格一致仅 **2/24**（大量标题/跨表/条目边界未进入评分集，0.9217 不能外推为标题与跨块切分也达标）；详见 `docs/baselines/20261229_p105_paragraph_merge.md`。
- 标题层级与列表识别内部库（`document_ir/headings_lists.py`，P1-06）：`classify_page_headings_lists` / `classify_document_headings_lists` / `build_structure_context` / `list_blocks_on_page` / `extract_toc_entries` 识别标题（写入 `Paragraph.role=HEADING, level=k`，1 起）与列表项（`role=LIST_ITEM, list_level=k`，0 起）并推断层级，含目录页保护、页眉页脚/署名/刊头刊尾/数值贴片守卫与图形密集页守卫，供 P1-07 结构评测使用，**未接入现有转换路由**，能力计数（202）与前端 `?v=` 不变。基线（130 页 AI 看图核对、非用户亲核；分层抽样 + 40 页书签/粗体特征富集，非无偏随机样本）：文本域 GT 标题 242 个、列表 219 个，标题严格精确率 **0.9109**、严格层级准确率 `lvl(all GT)` **0.9050**、列表严格 F1 **0.9116**（角色口径列表 F1=0.9478），均 ≥0.90；含表域 `TABLE` 区域的列表严格 F1 为 0.8933（`pos 38` 表域 9 项按隔离约定不改写）。详见 `docs/baselines/20261230_p106_heading_list_recognition.md`。
- 结构评测与伪真值（P1-07，`tools/eval_structure.py` + `tools/structure_sources.py`）：本工程侧用 P1-04 版面 + P1-06 标题/列表 + 段落分组 + `find_tables()` 线框表算 **6 项结构指标**（标题 P/R/F1+层级、列表 P/R/F1、段落边界 F1、阅读顺序 Kendall τ、表格单元格 F1/CER、可编辑块占比沿用 `docs/baselines/docx_structure.json`）；伪真值 `docs/baselines/20261230_p107_structure_gt.json` 由 **Acrobat / Docling / MinerU 三方输出「至少两方一致」投票**得到（179 份切片三方各 179/179 采集成功，GT 覆盖 168 份 / 1107 页 / 54,705 行 / 22,485 条段落边界 / 11,062 个表格单元格；Docling 2.159.2 与 MinerU 4.5.7 只装在开发机、不入项目依赖；GT 内 ≥15 位连续数字已脱敏，评测两侧对称脱敏）。**基线**（`docs/baselines/structure_baseline.json`，schema `structure_baseline/v1`）：标题 P/R/F1 0.8793/0.6370/0.7388、列表 F1 0.3453、段落 F1 0.9198、阅读顺序 τ 1.0（口径近乎恒等，discordant=0，见失败台账）、表格单元格 F1 0.2904、可编辑块占比 0.0742/0.0727；**只作防回退下限，不是达标声明**。门禁：`py -3.12 -m tools.eval_structure --check` 已加入 `tools/dev.py` 静态门禁步骤 `structure gate`（实时重算约 190s，任一指标低于阈值 −0.002、GT 变化未更新基线或评测报错即拦截提交）。10% 抽检（101 页叠加图，AI 看图细看 8 页，非用户亲核）与失败台账见 `docs/baselines/20261230_p107_structure_eval.md`。
- 文档模型渲染 Markdown / HTML（P1-08，`document_ir/assemble.py` + `document_ir/render/{markdown,html}.py` + `tools/eval_render.py`）：从语义文档模型输出标题层级、嵌套列表、表格（含合并跨度；`find_tables` 漏检的无框三线表按源行几何重建）、内嵌图片与图注；**默认引擎 `model`**，PDF → Markdown 与语义 HTML 同步走新链路；`CONVERT_PDF_MARKUP_ENGINE=classic` 可整链回退旧实现。111 份公开语料对比（`docs/baselines/20261231_p108_render_compare.md`）：新 Markdown 字符召回 99.56% vs 旧 86.96%、标题 F1 0.7921 vs 0.3860、列表 F1 0.3094 vs 0.1393、表格 F1 0.5918 vs 0.2139；新 HTML 99.55% vs 86.18%、0.7921 vs 0.3567、0.3074 vs 0.0663、0.5918 vs 0.0000；四路 0 失败、双向 4/4 项达标；耗时约为旧链路 2.7–3.7 倍（精度优先接受）。稀疏短页（文本行 ≤20）的宽栏沟双栏阅读顺序与大字号主标题在模型路径启用 relaxed 判定，常规页与 P1-04/P1-06 冻结口径（及 `structure gate`）保持不变。另 PDF → HTML 语义模式新增扫描件/稀薄/乱码文本层 OCR 兜底（`OcrHtmlFallback`），与 PDF → Markdown 同口径判定文本层。能力计数（202）与前端 `?v=` 不变。
- 可重排 Word 渲染器（P2-01，**进行中**，`document_ir/render/docx_reflow.py`）：纯库 `render_docx(model) -> bytes` / `write_docx(model, path)`，从 `DocumentModel` 写出 Word 原生结构——`Heading 1–3` 样式（导航/自动目录可用）、`w:numbering` 多级列表（有序/无序独立定义、每组重新编号）、`Table Grid` 表格（`tblHeader` 表头行、`gridSpan`/`vMerge` 合并、`tblGrid` 列宽、`trHeight` 行高）、独立页眉/页脚区域、`Caption` 题注、字体映射与字号/粗斜体/颜色、LaTeX→OMML 公式（复用 `converters/omml.py`）、段前距/固定行距/首行缩进/对齐、data URI 图片；`Table` 模型新增 `column_widths`/`row_heights` 几何字段（旧 JSON 兼容）。**已接入自动兜底 PDF → Word 链路（P2-05，见下）**，显式 `fixed` 仍走固定版式，能力计数（202）与前端 `?v=` 不变。`tests/test_p201_docx_reflow.py` 12 项通过；8 份页数一致切片 8/8 生成成功（`docs/baselines/20261231_p201_reflow_slices.md`；#7 乱码文本层传入 OCR 页后可生成 2 个 Heading 2 与 4 张文字可读表格）；全量 168 份有 GT 页切片真实 `.docx` 结构评测 168/168 生成成功（`tools/eval_docx_reflow.py`，`docs/baselines/20261231_p201_reflow_eval.md`）：字符召回 95.81%、标题 F1 0.7771、层级命中准确率 0.6269、列表 F1 0.3528、段落 F1 0.9182、阅读顺序 τ 1.0、表格单元格 F1 0.8113（精确率 0.7055 / 召回率 0.9543）、表格检出率 100%（83/83 GT 含表切片）、表格 CER 0.2427（评测口径修正见下）、可编辑块占比 1.0，对照 P1-07 基线 **7/8 项达标**（段落边界 F1 0.9184 略低于基线 0.9198；修正参考文献作者续行误判为字母列表、同左缘/标记行字体切换误拆段、等宽字体代码块按短行拆段；P2-03 页面级无框线/三线表发现已接入 `assemble_document_model`：`document_ir/page_tables.py` 按原始 words 几何重建候选表带并调用 SLANet+，替换表带内 BODY/FOOTER 区域，收紧单元格长度/长句占比/填充率过滤以压误检；`assemble._table_from_raw` 将 PyMuPDF 压成单行的等行数换行表体拆回多行，修复三线统计表整表塌缩为 2 行；页面级发现排除版面 FIGURE 区域与双栏论文中与右栏表格同高的左栏正文长句，避免坐标轴刻度/图例和正文混入表带；新增 `page_tables.is_chart_like_table` 统计多色“填充+描边”窄条，同时接入页面级表带与 `assemble._raw_tables`，过滤矢量柱状图/条形图，文字单元 >80 的热力图保守放行，该轮 F1 0.7512→0.7507 属伪 GT 图内文字口径影响；`assemble.table_from_region_lines` 支持窄表头列同左缘扩展并把右半区换行续行并回上一逻辑行，修复 #74 三线表 29×5→13×4，全量 F1 0.7507→0.7513、CER 0.3701→0.3699；新增 `assemble._drop_figure_internal_tables` 删除占图框 ≤20% 的图内小表/图例检测框，全量 F1 0.7513→0.7523、精确率 0.6636→0.6658，#dc_08 0.775→0.9254；`page_tables` 单元格长句权重改计字母/汉字并拒绝公式密集带，恢复紧密数字列表带，全量 F1 0.7523→0.7568、召回率 0.8647→0.8758、CER 0.3704→0.3564；表带内支持多级表头续接与长行标签，全量 F1 0.7568→0.7634、召回率 0.8770→0.8919、CER 0.3561→0.3388，#129 0.5316→0.7669；表带确认后按表格专用紧间距切分词块再交结构模型，全量 F1 0.7634→0.7706、召回率 0.8919→0.9050、CER 0.3388→0.3236，#129 0.7669→0.8752；仅对 ≥12 行、≥4 列、填充率 ≥60% 且确有整列长标签（单格 >32 字或长格 ≥25%）的大表放宽到单格 ≤48 字、长格 ≤35%，#ir_06 0.3774→0.8182，全量 F1 0.7706→0.7734、召回率 0.9050→0.9120、CER 0.3236→0.2952；大表放宽档允许紧排表头合并长块到 64 字（仍限制字母/汉字权重 ≤48），#ro_06 0.6602→0.9326，全量 F1 0.7734→0.7750、召回率 0.9120→0.9171、CER 0.2952→0.2877；图表过滤不再要求柱体同时描边（`fill` 即可）并覆盖版面表格框与横向框线带，滤掉只填充多色柱状图形成的假表，#ro_06 0.9326→1.0、#cl_01 0.7755→0.9063 等 10 份提升、无回落，全量 F1 0.7750→0.7824、精确率 0.6711→0.6827、CER 0.2877→0.2890；结构模型/线框表列数偏少时由 `refine_with_geometry` 按表带内几何投影细化列结构（仅接受行数完全一致、列数至少 +2、填充率 ≥75%），#ai_08 0.6914→0.9392、#math_na_05 0.8125→1.0、#cr_07 0.8444→0.8964、#cv_08 0.9315→0.9681，全量 F1 0.7824→0.7888、精确率 0.6827→0.6858、召回率 0.9161→0.9282、CER 0.2890→0.2760；严格行数门槛避免 #ai_02 行数+1 被拆列回落；跨栏表带跳过水平不相交的单行长正文并保持连续，`_is_prose_column` 对 3 块侧栏要求全为长句，表带几何矩阵在原表 ≥4 列且恰多 1 列时也补列，#cv_05 0.8167→0.8869（p3 右栏 Table 3 恢复 5×5），全量 F1 0.7888→0.7897、精确率 0.6858→0.6860、召回率 0.9282→0.9302、CER 0.2760→0.2749；仅 #stat_me_06 轻微回落 0.8235→0.8140（GT 偏好合并格）；双栏页全局无表带时按竖直空白分侧做并排表重试（仅当左右两侧各有 ≥4 行且纵向重叠的表带才启用，避免图表刻度/局部表碎片误检），#cv_05 p5 并排 Table 7/8 恢复，#cv_05 0.8869→0.9026，全量 F1 0.7897→0.7901、精确率 0.6860→0.6853、召回率 0.9302→0.9327、CER 0.2749→0.2728（tp 10,290→10,317、pred 15,000→15,054）；公式碎片假表过滤（页面级表带按公式符号/希腊字母/数学排版括号判重，已建表发现公式为主时回退为公式段落），剔除公式方程假表，#math-ph_07、#econ_em_07 由 0→1.0，#ai_01 0.9362→0.9635，全量 F1 0.7901→0.7929、精确率 0.6853→0.6897、召回率 0.9327→0.9325、CER 0.2728→0.2729（tp 10,317→10,315、pred 15,054→14,956）；几何投影列缝紧阈值重试与全跨行膨胀合并（数值基线抬升导致 24×8 双行错位表恢复为 13×7 单行网格，覆盖 raw 与区域行两条重建路径），#math_st_08 0.1509→0.4889、CER 0.9207→0.0285，全量 F1 0.7929→0.7934、精确率 0.6897→0.6887、召回率 0.9325→0.9357、CER 0.2729→0.2677（tp 10,315→10,351、pred 14,956→15,030）；几何投影紧列缝阈值收紧至 0.45，并允许“结构模型漏表尾 1 行 + 宽表多 1 列”场景采用完整几何网格（#129 表8 恢复 18×7/12×7），#econ_em_08 0.8752→0.9261，全量 F1 0.7934→0.7946、精确率 0.6887→0.6891、召回率 0.9357→0.9383、CER 0.2677→0.2584（tp 10,351→10,380、pred 15,030→15,064）；检测并回退多栏正文宽假表（≥5 列、≥12 字且含中文句号/分号格跨 ≥3 列且占比 ≥50%，保留原区域行转回 BODY），#176/#39 统计公报正文假表 10×8/24 格清零、0.8946→0.9395，全量 F1 0.7946→0.7961、精确率 0.6891→0.6913、召回率 0.9383、CER 0.2584（tp 10,380、pred 15,064→15,040）；双色堆叠/分组条形图仅 2 种高饱和填充且柱体长边不一，对双色填充图同样过滤，灰度斑马纹/隔行底纹不误判（颜色饱和度 <0.15 或长边一致放行），#ai_07 0.3077→0.4444；收紧 `headings_lists._parse_marker` 裸数字英文候选（首词后须空白/行尾，避免“4 Argon)…”正文行触发列表），列表 F1 0.3517→0.3527、段落 F1 0.9179→0.9184，全量 F1 0.7961→0.7966、精确率 0.6913→0.6920、召回率 0.9383、CER 0.2584（tp 10,380、pred 15,000）；过滤极端稀疏布局假表（≥12 列且非空格 ≤8/填充率 ≤10% 回退正文）、图内整数刻度标签带（长宽比 ≥6、行 ≤5、整数刻度占比 ≥0.55 且邻域 ≥40 条绘图段，小数表格值明确不判刻度以保护 #dc_06 Table VII）并扩展希腊字母公式片段判定，#4/#104/#137 零 GT 假表清零、#math_st_08 0.4889→0.5057，全量 F1 0.7966→**0.7972**（精确率 **0.6929**、召回率 0.9383、CER 0.2584，tp 10,380、pred 14,980）；稀疏表格碎片整表重发现（仅对被排除的填充率 ≤0.85 薄表头/碎片盒，候选带同栏宽 ≤1.5 倍、完全包含且面积 ≥2 倍时才允许替换），#12 `local/公开-arxiv_cs_cv_01` p1 恢复 Table3/Table4 全表，0.9489→**0.9719**（tp 650→709 / pred 654→743），全量 F1 0.7972→0.7990（精确率 0.6927、召回率 0.9437、CER 0.2533，tp 10,439、pred 15,069）；连续色阶热力图过滤（>80 文字单元大矩阵默认保留，填充色 ≥64 且窄矩形占比达标才判图内假表，40 色以内条件格式表保留）后全量 F1 0.7990→**0.8057**（精确率 0.7029、召回率 0.9436、CER 0.2531，tp 10,438、pred 14,849），仅 #8 由 0.4864→0.8435，其余 167 份不变；紧排双栏兜底栏缝剔除被表格行切碎的左栏正文栏（仅当小侧为 2–3 条长句正文、另一侧 ≥6 块表格且常规 3% 栏缝无分割时启用），全量 F1 0.8057→**0.8065**（精确率 0.7033、召回率 0.9451、CER 0.2511，tp 10,455、pred 14,866），仅 `arxiv_cs_ro_08` 0.7361→0.8696，其余 167 份不变；三列“人名/标签 + 短数值”文本表（≥半数行有 ≤8 字数字格、单格 ≤22 字且 ≥半数行为 3 块）放宽行判定并保护姓名列不被当作双栏正文剔除，同时只对该类表吸收行分组标签；全量 F1 0.8065→**0.8066**（精确率 0.7028、召回率 0.9465、CER 0.2475，tp 10,470、pred 14,898），`arxiv_stat_me_06` 0.814→**0.847**、`arxiv_cs_lg_05` 0.8898→0.8907，其余 166 份不变；过滤参考文献被逐词拆块形成的伪表（≥3 个 `X.,` 缩写且 ≥4 个逗号尾词，或 ≥2 缩写 + ≥3 逗号词 + URL）后全量 F1 0.8066→**0.8070**（精确率 0.7034、召回率 0.9464、CER 0.2475，tp 10,469、pred 14,884），仅 `arxiv_eess_sp_07` 0.6479→**0.7719**，其余 167 份不变；严格双栏版面重试（整页正文区有通贯居中栏缝、两侧均有足够正文行且整页已有候选带时，左右栏各自聚行做表带检测，通栏图表/宽表自动回退整页）后全量 F1 0.8070→**0.8083**（精确率 0.7040、召回率 0.9487、CER 0.2514，tp 10,495、pred 14,907），`arxiv_cs_dc_05` 0.2439→**0.6333**、`arxiv_cs_cr_07` 0.8964→**0.9294**、`arxiv_cs_ir_06` 0.8213→**0.8465**，其余 165 份不变；新增正文栏旁窄边栏小表兜底（整页/分栏无候选时，左右半区分别聚行，窄侧多行多列表带宽 8%–35% 页宽且同纵向范围另一侧有 ≥3 条长正文行才接受，表带最小宽度阈值 15%→12% 页宽）后全量 F1 0.8083→**0.8089**（精确率 0.7040→0.7032、召回率 0.9487→0.9520、CER 0.2514→0.2487，tp 10495→10531、pred 14907→14975），`arxiv_mistral7b_01` 0.5714→**0.7414**、`cl_07` 0.5873→**0.6667**、`hc_05` 0.9451→**0.9494**，`cs_lg_01` 0.6572→0.6333（tp 保持 139，新检出真实附录表超出 old v1 覆盖），其余 164 份不变；新增流程图/协议图标签伪表过滤（`is_diagram_like_table`：表格存在 ≥60 字、无句末标点的超长标签串，且 ≥4 个短标签作为子串被它收纳时回退正文）后全量 F1 0.8089→**0.8111**（精确率 0.7032→**0.7069**、召回率 0.9520→0.9515、CER 0.2487→0.2518，tp 10531→10525、pred 14975→14889），`arxiv_cs_dc_05` 0.6333→**1.0**（pred 41→19，tp 19 全保留），4 份电子病历标准样本微升 0.0023–0.0092，其余 163 份不变，`tests/test_p203_page_tables.py` 44 项通过；另新增两列分节标题 label/value 参数表发现（2027-01-02）：`_is_section_label` 严格识别表内小节标题并排除表题/图题/折行续词，`_sectioned_label_value_row` 仅在已有小节标题的表带内接受模型名/路径/含数字或符号的值行，`_band_is_table` 仅对带小节标题的两列表压列数并豁免长格占比；`replace_with_page_tables` 重写为密集旧表覆盖需候选面积 ≥1.5 倍、宽 ≤1.35 倍且旧表文本覆盖 ≥90%，否则保留旧表并拒绝重叠候选，旧表内候选仅满足拆分条件才拆分且未覆盖区域保留正文，`assemble._table_exclude_boxes` 不再预先排除 TABLE 区域而由替换判断统一处理；同时修正单元格评测口径（`tools/structure_sources.normalize_cell` 统一 Unicode 连字符/负号，`eval_structure._cell_counts` 预测格按 informative 计、tp≤预测匹配格，`eval_docx_reflow.parse_docx` 同步规范化），旧公式存在非 informative 预测格致精确率虚高/负 fp；本轮全量 168/168 成功、表格单元格 F1 **0.8113**（精确率 0.7055 / 召回率 0.9543 / CER 0.2427，tp 10557 / pred 14963），同口径旧 p204d 为 0.7987（+0.0126）；GT v2 草案排除待 OCR 样本 F1 **0.9465**（tp 13441 / gt 14189 / pred 14211，仍低于 0.95 约 0.0035，待用户 10% 抽查后冻结）；`tests/test_p203_page_tables.py` 49 项 + `tests/test_eval_structure.py` 12 项共 61 项通过；验收 1 的 #5/#6 大纲覆盖与自动 OCR 兜底仍未完成，表格单元格 F1 尚未达到 P2-03 的 0.95 验收线，失败台账见 `docs/baselines/20261231_p203_table_ledger.md`。P2-04 页眉页脚/图注/脚注（2027-01-01）：渲染前按跨页频次（≥3 页且 ≥60%）复核页眉页脚，排除逐页变化的数字文本，首页缺失时写 `titlePg` 不同首页，未通过复核的孤立页底行按普通正文保留；题注按“图/Figure”“表/Table”前缀限定只配图片或表格；`document_ir/footnotes.py` 写出 Word 原生脚注（`word/footnotes.xml`，全量 9 份 15 条）。`tools/audit_p204_notes.py` 规则化核对见 `docs/baselines/20270101_p204_audit.{json,md}`：页眉页脚 35 条/233 页次命中 231 处（99.1%），相邻对象题注 201 对正确 195 对（97.0%），另有 111 条独立题注；全量 168 份 p204d 成功、列表 F1 0.3528、段落 F1 0.9182、字符召回 95.79%、表格 F1 0.7990 不变。规则化自动核对（非人工逐条看图签核）。P2-05 自动兜底接入可重排/混合渲染：`page_guard` 在页数/版面质量不达标时优先调用 `document_ir` 渲染（`_try_mixed_fallback`），不再整份落版为文本框；>200 页或渲染失败才退回固定版式，显式 `LayoutMode.FIXED` 仍固定版式并严格对齐页数；`docx_structure.classify` 将文本框段落占全部文字段落 ≥95%（或正文段为 0）判为 `fixed`，修正旧版 30 份整份文本框产物被误报 `mixed` 的问题。`tools/audit_p205_mixed.py` 对 69 份测试文件自动模式审计：67/69 成功（`加密的pdf.pdf` 需先解密；`超大pdf-229页.pdf` 229 页扫描 OCR 超过 35 分钟未在本次窗口完成，旧基准为 `reflow`），成功项形态字段与实际 67/67 一致，整份文本框 1 份（`AI系统：原理与架构--911页.pdf`，固定版式保留原样，1/69=1.4%），混合 5 份、可重排 61 份；台账见 `docs/baselines/20270101_p205_audit.{json,md}`。P2-05 混合渲染按区域降级：`docx_reflow` 支持 `mixed=True` 与 `needs_mixed_layout`（模型含图片/展示公式/SEAL/UNDETERMINED/无块 FIGURE，或源页存在装饰矢量时启用），按源页分节保持页面尺寸/边距，图片、展示公式、未定区域文字用 `wp:anchor` 相对页面坐标浮动定位（公式写 OMML/文本局部文本框，背景图 `behindDoc=1`），无表页装饰矢量复用 `pdf_fixed_layout.render_vector_graphics` 整页背景、有表页按 SEAL/FIGURE 裁剪矢量，纯图形未定区域/无块 FIGURE/缺失位图用 `render_page_region` 裁剪原图浮动兜底；纯文本或仅水平分隔线页面仍走单栏连续流（保持既有评测口径稳定）。`tests/test_p205_mixed_render.py` 4 项通过；审计复测 26 份自动兜底受影响样本全部成功且形态一致，全量 69 份口径：成功项形态一致 67/67，整份文本框 1/69（`AI系统：原理与架构--911页.pdf` ≥800 页固定版式），形态分布 reflow 40 / mixed 26 / fixed 1，台账见 `docs/baselines/20270101_p205_audit.{json,md}`。
- 公式识别提速（P2-06，已完成）：保真链公式 OCR pass 先走文本层确定性转换，`to_latex` 经 OMML 往返后可见 ASCII 字母数字签名与源公式完全一致才采用，命中时不渲染裁剪图、不加载 pix2tex；需模型时使用轻量 `Pix2TexEngine`（绕开 `pix2tex.cli` 重型导入），按行/裁剪图哈希做有界缓存，并用 `decode_cap()` 按源文本长度限制最大解码步数，避免畸变公式重复输出拖慢整链；自动兜底的混合/可重排产物在写盘后以 `allow_model=False` 补回确定性 OMML，不增加模型耗时。`arxiv_cs_ai_01.pdf` 第 4–6 页显式 FLOW 完整保真链 31.83s→6.65s（`formula_ocr` 29.84s→0.28s，验收线 ≤15s），切片公式可编辑率 0.3043→0.9130（可评估 21/21=1.0），基准见 `docs/baselines/20270101_p206_formula_perf.md`。
- 扫描件识别提速（P2-07，已完成）：`超大pdf-229页.pdf` 全量 229 页转换实测 **827.44 s（13 分 47 秒，验收线 900 s）**，较 P2-07 前历史基线 51 分 43 秒约提速 3.75 倍；DirectML（Windows + `DmlExecutionProvider`）自动加速 RapidOCR 的检测/方向分类/识别，`CONVERT_OCR_DISABLE_DML=1` 可强制 CPU，无 DirectML 或会话创建失败自动回退 CPU；PDF 扫描件改按页流式渲染、4 路页面流水线（OCR 推理串行，渲染/框线扫描/表结构重建与 OCR 重叠），按源页顺序写 Word；倾斜页优先旋转框建表、字数不降时摆正重认，扫描线结果按图像缓存，仅占 ≤1 个文本块的假网格不再白跑整页重认，宽度超过 4096 的拼图直接放弃逐格重认。15 页切片 DirectML 与 CPU 输出的 `word/document.xml` 完全一致，229 页全量各优化阶段产物 `document.xml` 也完全一致（见 `docs/baselines/20270101_p207_scan_speed.md`）；新增 `tests/test_p207_scan_speed.py` 6 项。
- Windows 可用内置 OCR（`.[ocr-windows]`）；非 Windows 或用更高精度时安装 `.[ocr-rapid]` 或系统 Tesseract。绿色版默认保留 RapidOCR 与 SLANet+，不打包可选的 TableFormer 权重（默认关闭）。Windows 且 onnxruntime 带 DirectML 时 RapidOCR 自动走 DirectML，`CONVERT_OCR_DISABLE_DML=1` 强制 CPU。

完整清单见 [docs/CAPABILITY_INVENTORY.md](docs/CAPABILITY_INVENTORY.md) 与 [docs/CONVERSION_MATRIX.md](docs/CONVERSION_MATRIX.md)，实时可用性以 `GET /api/transformations` 为准。

## 快速开始

**环境要求**：Windows / Linux / macOS，Python **3.12**；最低 2 核 / 4 GB 内存 / 2 GB 磁盘（公式模型建议 8 GB）；首次安装或下载模型需联网。

### 绿色免安装版（目标电脑无需 Python）

构建机执行：

```powershell
py -3.12 -m pip install -e .
py -3.12 -m pip install pyinstaller
py -3.12 build_server.py
```

产物在 `dist/文档转换服务/`。复制整个目录或 zip 到目标电脑，双击 `文档转换服务.exe` 即可启动；不需要安装、不写注册表、不进入「卸载程序」，关闭控制台或用 `stop.bat` 停止。

- 端口被占用时自动顺延到 8000–8009，以控制台输出为准；非 Windows 用 `python3.12 build_server.py`，运行 `start.sh` / `stop.sh`。
- 默认产物约 **333 MB**，已排除 TableFormer、scipy/pandas 与非必要视频 DLL；裁剪体积不得牺牲默认精度模型。
- OCR 需在构建机安装 `.[ocr-rapid]`、Tesseract 或 `.[ocr-windows]`；相机 RAW 需先装 `.[raw]`（rawpy）。
- **JXL、CMYK 印刷链路与 HDR 明确不做**，不提供入口，也不引入相关依赖。
- 打 `v*` tag 推送后，GitHub Actions 会跑测试、打包并发布绿色版 zip 与 SHA256。

### 源码运行

```bash
# Windows 也可直接双击 run.bat
py -3.12 -m pip install -e .
py -3.12 main.py

# Linux / macOS
python3.12 -m pip install -e .
python3.12 main.py
```

可选依赖按需安装：`py -3.12 -m pip install -e ".[formula,ocr-rapid,ocr-windows,pdf2docx,heic,raw]"`。开发测试使用 `.[dev]`。

启动后浏览器会自动打开 `http://127.0.0.1:8000`（以控制台地址为准），**不要直接双击 `web/index.html`**（`file://` 无法调用本地 API）。冷启动加载依赖时显示「正在等待本地服务启动…」属正常现象；Windows 首次启动可能弹出防火墙放行提示，拒绝不影响服务启动。

### 可选依赖

| 安装项 | 作用 | 缺失时 |
|---|---|---|
| `.[pdf2docx]` | PDF → Word | 标为不可用 |
| `.[heic]` | HEIC/HEIF 解码 | 标为不可用 |
| `.[raw]` | 相机 RAW 解码（rawpy） | RAW 源格式标为不可用 |
| `.[ocr-rapid]` | RapidOCR，跨平台，扫描件表格首选 | 回退 Tesseract / Windows OCR |
| `.[ocr-windows]` | Windows 内置 OCR | OCR 可能不可用 |
| `.[formula]` | pix2tex 公式识别 | 回退启发式 + OCR |
| `.[table-structure]` | SLANet+ 表格结构识别 | 表格结构能力受限 |
| WPS / Microsoft Office / LibreOffice | Office → PDF 高保真 | 标为不可用并提示安装 |

## 使用方式

### Web 界面

顶部三个页签：**格式转换**（拖拽多文件、按文档/文本/表格/图片分组的输出格式卡片、PDF→Word 落版方式与打开密码、分段折叠的图片导出参数）、**文档操作**（24 项工具按 7 类筛选并支持搜索，提交后与格式转换共用任务列表与进度）、**能力中心**（202 项能力按类型筛选、搜索、可用状态、保真标签与不可用原因）。支持 `?tab=convert|caps|ops` 直达；顶栏可切换浅色 / 深色主题（首次跟随系统配色，手动选择后记忆到本地，页面加载前即应用避免闪烁）。

### 命令行

```powershell
convert-tool info                                   # 列出可用能力
convert-tool convert a.pdf --to md -o out           # 格式转换（可多文件）
convert-tool ops add_page_numbers a.pdf -p start=1  # 文档操作，-p KEY=VALUE
convert-tool batch a.pdf b.pdf --template rules.json -o out
```

退出码：`0` 成功、`1` 执行失败、`2` 参数或操作名错误。批量模板见 [docs/DESIGN.md](docs/DESIGN.md)。

### 安全与存储

- 默认绑定 `127.0.0.1` 免认证；绑定非回环地址时**必须**设置 `CONVERT_API_TOKEN`，否则启动失败。`/api/health` 始终免鉴权；`/api/metrics` 仅在未配置 token 时免鉴权。
- 回环绑定下只接受本机 `Host` 头（阻断 DNS 重绑定读取本机数据）；未配置 token 时，其它网页发起的写请求（按 `Origin` 判定）返回 403，只放行与本服务同 scheme/host/port 的来源。若在本机反向代理后访问，上游请求的 `Host` 需改写为回环地址并配置 `CONVERT_API_TOKEN`。
- 上传限额按实际接收字节数强制（`Content-Length` 预检 + ASGI 层分块计数），超过单文件 / 单批上限在解析前返回 413；文档操作参数在提交时同步校验，非法参数返回 400 且不落盘文件。前端传入的 `X-Request-ID` 仅复用 `[A-Za-z0-9._-]{1,64}` 合法值，否则重新生成。
- 文档操作 / 转换失败任务保留原始 blob 至 TTL 以支持续传（删除与续传通过条件删除互斥，避免误删）；OCR 流水线失败或取消后同样可续传，成功后回收源文件。
- CSV / TSV 与 Excel 导出对以 `=`、`+`、`-`、`@`、制表符或回车开头的文本自动加 `'` 前缀防公式注入（数值单元格保持原样）。
- 任务默认存于 `storage/tasks.sqlite3`（`CONVERT_TASK_STORE=json` 已弃用，仅为兼容旧配置保留；切回默认 `sqlite` 启动时会自动把 `tasks.json` 迁移到 SQLite），上传与结果按 TTL 清理，重启不丢任务。`/api/health` 只读取仓储级状态计数，不加载任务明细。

## HTTP API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查与任务计数（仓储级状态统计） |
| GET | `/api/metrics` | Prometheus 指标 |
| GET | `/api/transformations` | 统一能力表（Web / CLI 唯一数据源） |
| POST | `/api/conversions` | 多文件转换；可传 `target_format`、`password`、`layout=flow\|fixed`；省略 `layout` 为自动模式（做页数与版面回退），显式 `flow` 不做页数回退 |
| GET | `/api/tasks` | 批量查询进度（`?ids=a,b`、`limit`、`X-Total-Count`）；PDF→Word 任务含 `artifact_kind` / `textbox_ratio` / `table_count` / `page_count_match` / `source_pages` / `output_pages` / `layout` |
| GET | `/api/tasks/{task_id}/result` | 下载结果 |
| POST | `/api/tasks/{task_id}/cancel` | 协作式取消 |
| POST | `/api/tasks/{task_id}/resume` | 断点续传（转换 / 文档操作 / OCR 流水线） |
| POST | `/api/tasks/archive` | 打包下载（≤50 个 / 200 MB） |
| DELETE | `/api/tasks/{task_id}` | 删除单个任务 |
| DELETE | `/api/tasks` | 批量删除（`?ids=a,b`） |
| POST | `/api/operations` | 文档操作：提交时校验参数（非法返回 400 且不落盘），返回 `task_ids` |
| POST | `/api/ocr/analyze` | 文本层与版面分析 |
| POST | `/api/ocr` | 扫描件转可搜索 PDF / TXT |
| POST | `/api/ocr/pipeline` | 阶段化 OCR 流水线（失败 / 取消后可续传） |

交互式文档：`/api/docs`。`layout` 与回退规则详见 [docs/DESIGN.md](docs/DESIGN.md)。

## 配置

常用环境变量（完整参考见 [docs/DESIGN.md](docs/DESIGN.md)）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `CONVERT_HOST` / `CONVERT_PORT` | `127.0.0.1` / `8000` | 绑定地址 / 端口 |
| `CONVERT_API_TOKEN` | — | 非回环绑定必填 |
| `CONVERT_STORAGE_DIR` / `CONVERT_WEB_DIR` | 项目内 | 存储 / 前端外置目录 |
| `CONVERT_MAX_CONCURRENT_BATCHES` | 自动 | 并发上限 1–5 |
| `CONVERT_BATCH_TASK_WORKERS` | `2` | 单批内任务并行度（不超过并发上限；闸门按任务计数，批内空闲槽位可被其它批次使用） |
| `CONVERT_MAX_UPLOAD_MB` / `CONVERT_MAX_BATCH_MB` | `200` / `500` | 单文件 / 单批上传限额 |
| `CONVERT_MAX_IMAGE_PAGES` / `CONVERT_MAX_PPTX_PAGES` / `CONVERT_MAX_DOCX_PAGES` | `2000` / `2000` / `1500` | PDF→图片 / PDF→PPT / PDF→Word 页数上限 |
| `CONVERT_MAX_PDF_PAGES` | `200` | 兼容占位，当前不参与任何限流（PDF→txt/md/html/xml/rtf 无页数上限） |
| `CONVERT_CHUNK_WORKERS` / `CONVERT_CHUNK_PAGES` | 自动 | PDF→Word 分块并行度（上限 6）/ 单块页数 |
| `CONVERT_PDF_FIXED_LAYOUT` | 关 | 设 `1` 默认保留原版式（前端选择优先） |
| `CONVERT_RESULT_TTL_HOURS` / `CONVERT_TASK_RETENTION_HOURS` | `24` / `72` | 结果 / 任务保留时间 |
| `CONVERT_OFFICE_COM` / `CONVERT_OFFICE_HOST` | `1` / `1` | 禁用 WPS/Office COM / 关闭常驻宿主 |
| `CONVERT_OFFICE_HOSTS` | 跟随批次并发 | Office 活跃宿主并发上限（1–8，默认跟随 `CONVERT_MAX_CONCURRENT_BATCHES` 推导值）；空闲缓存保留 2 个 |
| `CONVERT_OCR_WORKERS` | `1` | OCR 引擎并行度；扫描件转 Word 页面流水线取 `max(4, 该值)` |
| `CONVERT_OCR_BACKEND` | `auto` | OCR 引擎优先选择：`auto` / `rapid` / `tesseract` / `windows`（`windows` 为速度优先） |
| `CONVERT_OCR_DISABLE_DML` | 关 | 设为 `1` 强制 RapidOCR 走 CPU（默认 Windows 且 onnxruntime 带 DirectML 时自动用 GPU） |

## 性能与质量

16 逻辑核 / 32 GB、本机 WPS + Office、HTTP 端到端实测：

| 场景 | 耗时 |
|---|---:|
| PDF→TXT（60 页） | 0.13 s |
| PDF→PNG（60 页） | 3.0 s |
| PDF→Word（100 页） | 23.8–25.3 s（6 并发，含页数守护） |
| PDF→Word（911 页） | 403 s（页数守护保守档；旧无守护 134 s） |
| PDF→Word（54 页图册） | 26.19–27.81 s |
| OCR→TXT（单页） | 3.2 s；通常 2–4 s/页 |

完整性能、36 份主基线与 111 份公开语料扩展结果见 [docs/BENCHMARK.md](docs/BENCHMARK.md)（911 页的 1642 页 flow 后固定回退、页面级细节见 [docs/CONVERGENCE_LEDGER.md](docs/CONVERGENCE_LEDGER.md)）。

外部对照实测（2026-12-22，`py -3.12 -m tools.competitive_benchmark --write`）见 [docs/COMPETITIVE_BENCHMARK.md](docs/COMPETITIVE_BENCHMARK.md)：Markdown→HTML 21/21 项特性 vs `markdown-it-py 4.3.0` 17/21（16 项 CommonMark 基础与尖括号自动链接持平，GFM 裸 URL 自动链接、任务列表、行内公式与原始 HTML 防 XSS 转义领先；约 52 KB 文档 29 ms vs 34 ms）；PDF→TXT 三组样本字符顺序 3/3、行边界保持 3/3（Xpdf `pdftotext 4.06` 为 3/3 与 1/3）；中文扫描页平均行 CER 0.09% vs Microsoft Windows 内置 OCR 2.21%（行匹配率 100% vs 93.33%）；DOCX→PDF 内置兜底对 WPS/Office COM 文本召回 99.76%（最低 99.44%），平均 0.15 s vs 2.74 s（版式简化是已知取舍）；PDF→Word 7 份公开样本页段切片对 Adobe Acrobat 26.1：字符召回 100% vs 99.61%、保序 3-gram 99.76% vs 96.73%、行位置分/严格对齐 0.9861/0.9891 vs 0.8494/0.7398、平均耗时 4.61 s vs 4.83 s（本机默认链路版式保真占优，Acrobat 段落/标题/表格结构更丰富，见报告第 5 节）。该对照中本工程默认链路的产物多为定位文本框，行位置分的领先来自这一点；产物中有多少内容可以重新排版，见看板的「Word 产物结构」一节。

测试与质检命令：

```bash
py -3.12 -m pip install -e .[dev]
py -3.12 -m tools.dev                                 # 改完代码统一入口：quick 检查
py -3.12 -m tools.dev full                            # 提交/推送前全量门禁（当前全量 1949 passed / 2 skipped）
py -3.12 -m tools.dev fix                            # 自动修复格式/lint 后跑 quick
py -3.12 -m pytest                                     # 仅跑全量测试（等价 tools.dev full 的测试步骤）
py -3.12 -m ruff check convert_tool tests tools main.py build_server.py
py -3.12 -m mypy convert_tool main.py build_server.py
py -3.12 -m tools.benchmark_gate --check --require-samples
py -3.12 -m tools.eval_docx_structure --write              # 公开语料 Word 产物结构基线（可编辑块占比）
py -3.12 -m tools.fetch_public_corpus --workers 6   # 111 份公开样本，下载到 tests/公开样本（不入库）
```

- `.githooks/pre-commit` 调用 `py -3.12 -m tools.dev quick --staged` 自动运行静态检查、契约守卫、公开基准门禁与关联测试；CI 调用 `python -m tools.dev full` 执行完整测试与门禁；启用：`git config core.hooksPath .githooks`。
- 公开语料 111 份（政府/医疗/证件等 17 份 + arXiv 94 份），PDF 本体不入库；扩展保真与双模式版式结果见 `docs/baselines/public_corpus_111_*`。
- `tests/test_frontend_render.py` 需要 Chrome / Edge / Chromium，找不到会自动跳过；可用 `CONVERT_TEST_BROWSER` 指定路径。

## 架构与扩展

```
convert_tool/
├── domain/          # 领域模型、值对象、枚举与端口
├── application/     # 用例编排：转换、文档操作、OCR/流水线、任务生命周期
├── infrastructure/  # 转换器、OCR、公式、保真修复、存储
└── interfaces/      # HTTP 路由、CLI、依赖注入容器
web/                 # 单页前端（HTML/CSS/JS）
tools/               # 评测、基准、语料与诊断脚本
tests/               # 单元、契约、端到端与保真门禁测试
```

依赖方向为 `interfaces → application → domain`。新增转换只需：

1. 在 `convert_tool/infrastructure/converters/` 新增适配器并实现 `Converter.convert(context)`；
2. 在 `factory.py` 注册（标注 `quality` 与 `available`）；
3. 前端会自动从 `/api/transformations` 读取新能力，无需改接口。

实现细节见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) 与 [docs/DESIGN.md](docs/DESIGN.md)。

## 已知边界

- **PDF→Word 为「尽力还原」**：扫描件、复杂表格与公式不保证排版；公式候选一律标注「需人工校对」。
- **落版与回退**：页数核验依赖本机 WPS / Office / LibreOffice，均未安装时跳过核验并记录日志；显式 `layout=flow` 不因页数不一致回退（页数可能多于源文件）；≥800 页默认直接固定版式。自动兜底与单页高密度多栏路线先尝试 `document_ir` 可重排/混合渲染，失败或超过 200 页才退回固定版式（显式 `LayoutMode.FIXED` 始终固定版式并严格对齐页数）。
- **公式恢复**：固定版式与流式均把可靠公式转 OMML，复杂碎片保留原文，指标同时区分保守与可评估口径；明细见 [docs/BENCHMARK.md](docs/BENCHMARK.md)。
- **任务取消**为协作式，外部子进程在任务边界生效；**明确不做** JPEG XL（JXL）、CMYK 印刷链路与 HDR。

## 文档

- 产品与架构：[项目目标](docs/PROJECT_GOALS.md) · [架构](docs/ARCHITECTURE.md) · [设计](docs/DESIGN.md) · [能力清单](docs/CAPABILITY_INVENTORY.md) · [转换矩阵](docs/CONVERSION_MATRIX.md)
- 质量与基准：[测试设计](docs/TEST_DESIGN.md) · [精度与性能看板](docs/BENCHMARK.md) · [外部对照基准](docs/COMPETITIVE_BENCHMARK.md) · [基线明细](docs/baselines/README.md) · [收敛台账](docs/CONVERGENCE_LEDGER.md)
- 发布与参与：[发布说明](docs/RELEASE_NOTES.md) · [贡献指南](CONTRIBUTING.md) · [变更日志](CHANGELOG.md)
- 演进记录：[CHANGELOG.md](CHANGELOG.md) · [历史归档](docs/archive/todolist_history_2026-12.md) · [格式扩展规划](docs/FORMAT_EXPANSION_PLAN.md) · [行业差距](docs/INDUSTRY_LEADER_GAP.md)

> 动态数字以 `GET /api/transformations` 与 `pytest` 实测为准；历史快照见 [docs/FEATURE_GAP.md](docs/FEATURE_GAP.md)、[docs/PRODUCT_ROADMAP.md](docs/PRODUCT_ROADMAP.md) 与 [docs/archive/](docs/archive/)。

## 许可

[MIT License](LICENSE) © 2026 小老鼠
