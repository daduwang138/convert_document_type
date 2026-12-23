# 格式转换全景对照（vs. 网上流传的「精度 × 免费/收费」清单）

对照对象：`转换格式.md`（按信息流向划分精度的经验清单）。
本文件回答一个问题：**清单里的每一类，本工具现在处于什么位置，哪些不必做、哪些值得补。**

口径：

| 标记 | 含义 |
|---|---|
| ✅ 本地可用 | 当前环境已能跑通，不依赖外部程序 |
| ✅ 需外部程序 | 代码已实现，但依赖 LibreOffice / WPS / Office / Ghostscript，缺齐时界面标「不可用」 |
| ◐ 部分/降级 | 能转，但覆盖面或保真度低于清单描述 |
| ⬜ 值得补 | 当前没有，本地实现成本可控，建议排期 |
| ⛔ 不做 | 专用软件已覆盖、属逆向收费重灾区，或存在法律/技术前提 |

当前实现规模：**177 条转换能力 · 24 项文档操作 · 1 项 OCR**（`GET /api/transformations` 实测 202 条）。

---

## 一、高精度 + 免费（正向导出类）

| 清单方向 | 状态 | 当前实现 / 说明 |
|---|---|---|
| Word → PDF | ✅ 本地可用 | `DocxToPdfConverter`：LibreOffice 或本机 WPS / Office 可用时走它们（高保真），都没有则内置渲染（标题/段落/表格/中英换行，「尽力还原」）。**无需自研更高精度版本**——要像素级效果用 WPS/Office 直接导出即可 |
| PPT → PDF | ✅ 需外部程序 | `LibreOfficeConverter` + `OfficeEngine`：LibreOffice 或本机 WPS / PowerPoint COM 导出（`SaveAs(..., 32)`）；都没有则不可用。**不必自研**（PPT 版式还原成本极高，交给套件更准） |
| Excel → PDF | ✅ 需外部程序 | 同上，走 `ExportAsFixedFormat`；分页/打印区域属 Excel 自身设置 |
| 图片 → PDF | ✅ 本地可用 | `ImageToPdfConverter`：原图位流直嵌（`insert_image(stream=...)`），JPEG 仍是 JPEG、PNG 仍是 PNG；多帧（多页 TIFF / GIF）逐页，页面尺寸按 DPI 换算 |
| PDF → 图片 | ✅ 本地可用 | `PdfToImageConverter`：PNG / JPG（quality 90、4:4:4 无抽样）/ JPEG 2000（默认无损）/ TIFF；单页直出，多页自动打 ZIP（jpg、jp2、png 同源时文件名带格式后缀避免互相覆盖）。DPI 由 `CONVERT_RENDER_ZOOM` 控制，默认 1.6（≈115 DPI），打印场景建议设 4.2（≈300 DPI） |
| Markdown → JSON / LaTeX | ✅ 本地可用 | `md → json` 输出带源码行号的 AST（标题/段落/列表/代码/表格/公式）；`md → latex` 输出 `.tex`（中文自动 `ctexart`、表格 `tabular+booktabs`、公式原样透传），无需 pandoc/TeX 运行时 |
| Word / Excel / PPT → HTML | ✅ 本地可用 | `docx → html`、`xlsx → html`（合并单元格/列宽行高/字体填充边框/多 sheet 导航）；`pdf → html` 另有语义与保真双模式 |
| HTML → PDF | ✅ 本地可用 | `HtmlToPdfConverter`：LibreOffice 时高保真，否则内置 PyMuPDF Story（去掉 script/style/link 后排版）；复杂 CSS 分页仍有瑕疵 |
| Word → HTML / Markdown | ✅ 本地可用 | `docx → md` / `docx → html`：保留标题层级、列表、粗斜体、表格；不导出图片与视觉样式 |
| Excel ↔ CSV/TSV | ✅ 本地可用 | `xlsx ↔ csv/tsv`，另支持 `csv/tsv/json/xlsx` 互通；TSV 使用制表符分隔 |
| OpenDocument 表格 / 演示 | ✅ 本地可用 | `ods → xlsx/csv`（保留多工作表、数值/布尔/日期类型与合并单元格）；`odp → pptx`（按页转可编辑文本框，保留段落与表格文字） |
| Word / PPT / Excel → 图片 | ✅ Word 本地可用 / PPT、Excel 需外部程序 | `docx/pptx/ppt/xlsx/xls → png/jpg` 已连成一条龙（先排版成 PDF 再逐页渲染）。docx 无套件时有内置排版兜底；Excel / PPT 无内置渲染器，缺套件时明确报错而不是产出错版图 |
| SVG → PDF / PNG | ⛔ 不做 | 需 cairosvg/Inkscape 依赖，非文档转换核心，用 Inkscape 更合适 |
| LaTeX → PDF | ⛔ 不做 | 需完整 TeX 发行版，属排版工具职责 |
| Word / Markdown → EPUB | ⛔ 不做 | calibre 更专业；EPUB 是流式重排，与「页」模型冲突 |
| PPT → Word（讲义大纲） | ⛔ 不做 | PPT / WPS 自带「创建讲义」 |
| XMind 等思维导图 → PDF/图片 | ⛔ 不做 | 专用软件导出即可 |
| DWG（CAD）→ PDF | ⛔ 不做 | 需 CAD 引擎 |
| CSV / TSV / JSON / XML / YAML 互转 | ◐ 部分 | 有 `csv/tsv/json/yaml/xlsx` 互通、YAML 表格化导出、通用 XML→JSON/YAML 与 `xlsx → xml`；XML 暂不直接拍平成表格，复杂混合内容需先转 JSON 后再处理 |
| Excel → JSON / XML / HTML / 图片 | ✅ 本地可用（PNG/JPG 需套件） | JSON（单表输出二维数组、多表输出 `{表名: 二维数组}`）、XML（`spreadsheetml` Excel 2003 XML 或自定义 `structure`，`CONVERT_SPREADSHEET_XML_MODE` 切换）、HTML（样式内联，支持合并单元格与列宽）、PNG/JPG（需 WPS / Office / LibreOffice）；CSV/TSV 为单表格式只导出活动工作表 |
| 旧格式 .doc/.xls/.ppt → 新格式 | ◐ 部分 | 三种旧格式已支持 → PDF（需 LibreOffice / WPS / Office 套件）；→ 其他新格式不做，用 Office / WPS「另存为」 |
| WPS 私有格式 .wps/.et/.dps → Office | ⛔ 不做 | 旧私有二进制格式未公开，靠 WPS 自身另存；DOCM/XLSM/PPTM/PPSX 等标准 OOXML 宏/放映格式已可按对应主格式读取 |

> 结论：正向导出已由本工具统一编排，高保真渲染优先交给本机 WPS / Office / LibreOffice，无套件时能兜底的格式走内置排版；其余专用软件领域不重复造轮子。

---

## 二、图片格式互转

| 清单方向 | 状态 | 当前实现 / 说明 |
|---|---|---|
| HEIC ↔ 图片 | ✅ 本地可用 | 读入与写出均由可选依赖 `pillow-heif` 提供（写出需内置 x265 编码器）；支持 HEIC ↔ PNG/BMP/TIFF/WebP/GIF/ICO/JPG/AVIF，HEIC → PDF/XLSX，`.heif` 归一化为 `.heic` |
| AVIF ↔ 图片 | ✅ 本地可用 | Pillow >= 11.3 内置 libavif（Pillow 12.3.0 实测）；支持 AVIF ↔ PNG/BMP/TIFF/WebP/GIF/ICO/JPG/HEIC、AVIF → PDF；支持质量控制、目标体积、透明、ICC、EXIF、动图与 4:4:4/4:2:2/4:2:0 采样 |
| PSD → 图片 / PDF | ✅ 本地可用（仅合并图） | Pillow 原生 PSD 读取合成图（不解析图层）；PSD → PNG/BMP/TIFF/ICO（无损）、JPG/WEBP/GIF/AVIF/HEIC/PDF（高保真）；不遍历图层，`PSB` 不支持 |
| 相机 RAW → 图片 / PDF | ✅ 本地可用（可选 `rawpy`） | rawpy/LibRaw 解码全尺寸 sRGB 8-bit（相机白平衡 + 去马赛克）；RAW → PNG/JPG/BMP/TIFF/WEBP/GIF/ICO/AVIF/HEIC/PDF 共 10 条，均按高保真计；CR2/CR3/NEF/ARW/DNG/ORF/RW2/RAF/PEF/SRW/X3F 等扩展名归一为 `raw`；未装 rawpy 时方向标不可用并提示 |
| PNG ↔ JPG ↔ BMP ↔ TIFF ↔ WebP ↔ GIF ↔ ICO ↔ AVIF ↔ HEIC | ✅ 本地可用 | `PillowImageConverter`：9 种格式两两互转共 72 个方向；支持质量/目标体积、尺寸/DPI、旋转翻转、透明保留/底色拍平、RGB/RGBA/灰度/索引色/黑白二值、调色板颜色数与抖动、TIFF none/LZW/ZIP/G4、16-bit PNG/TIFF、多页 TIFF、GIF/WebP/AVIF/HEIC 动图保留或首帧、ICO 多尺寸（小于 16px 的合法小图按原尺寸写出）、ICC 保留/剥离/sRGB·Display P3·Adobe RGB、JPG/AVIF 色度采样、EXIF 摆正、元数据保留/去 GPS/清除、场景预设；其余多帧输出 ZIP。16-bit 仅 PNG/TIFF，ICC 仅 RGB/RGBA 输出到 JPG/PNG/WebP/TIFF/AVIF/HEIC |
| JPG → 压缩 PDF / 图片瘦身 | ✅ 本地可用 | 转 PDF 仍无损直嵌；图片瘦身已支持质量滑杆与目标体积压缩（JPG/WebP 二分质量），PDF 瘦身另有 `pdf_optimize` |
| 位图（PNG/JPG）→ 矢量 SVG | ⛔ 不做 | 描摹质量差（照片类无意义），专业工具 vtracer/Vectorizer 才可用 |

---

## 三、免费，但精度取决于源文件质量

| 清单方向 | 状态 | 当前实现 / 说明 |
|---|---|---|
| 文字版 PDF → 纯文本 / Markdown | ✅ 本地可用 | `pdf → txt`（页级检查取消）、`pdf → md`（保留标题/列表/表格结构） |
| PDF → Markdown（含表格公式） | ◐ 部分 | 表格结构已保留；公式走「外部模型 → pix2tex → 启发式 → Windows OCR」四级链，未装重依赖时只剩启发式 |
| 简单排版 PDF → Word | ✅ 本地可用 | `pdf → docx`（pdf2docx）；扫描件自动 OCR 重建可编辑文本 |
| 有框线表格 PDF → Excel | ✅ 本地可用 | `pdf → xlsx` 支持线框/无框、扫描件无文本层页自动 OCR 重建表格、跨页合并、多表分 sheet；合并区写为 Excel 合并单元格 |
| 截图/照片表格 → Excel | ✅ 本地可用 | 图片 → xlsx：先做透视（梯形）矫正（`ocr/perspective.py`，斜拍纸张拉正再切行列），再 OCR 行框 → 行聚类 + 列投影重建（`tables/image_table.py`），每页一张表；反光/小字仍会掉字，标「尽力还原」 |
| 扫描 PDF → 文字（印刷体 OCR） | ✅ 本地可用 | `/api/ocr`：RapidOCR → Tesseract → Windows OCR 三级回退，按运行时可用性自动选择；输出可搜索 PDF / TXT |
| EPUB → 文本 / Markdown / HTML（无 DRM） | ✅ 本地可用 | `EpubToText/Markdown/HtmlConverter`：zipfile + ElementTree 按 spine 顺序读章节；含 `META-INF/encryption.xml` 的 DRM 电子书直接拒绝 |
| EPUB → PDF / Word | ⛔ 不做 | 流式转分页属重排，无对应关系；用文本 / Markdown 导出后再排版 |
| MOBI / AZW3 → 互转 | ⛔ 不做 | Kindle 私有格式 + DRM 法律风险 |
| 邮件（.eml）→ 文本 / Markdown / HTML | ✅ 本地可用 | `EmlToText/Markdown/HtmlConverter`：标准库 `email` 解析主题/收发件/正文/附件名 |
| 漫画包（.cbz）→ PDF | ✅ 本地可用 | `CbzToPdfConverter`：zip 内图片按文件名顺序合成多页 PDF；CBR（rar）需外部解压器，不做 |
| OFD → PDF（电子发票/公文） | ⬜ 已立项待样本 | `docs/OFD_FEASIBILITY.md`：只读方向 4–6 周（zipfile + ElementTree 解析 + PyMuPDF 渲染），**前置条件是有真实 OFD 样本** |
| PDF → PDF/A | ✅ 需外部程序 | `pdf_optimize` 的 `mode=pdfa`（Ghostscript）；未装时执行期明确报错 |
| PDF 压缩 / 合并 / 拆分 / 加水印 | ✅ 本地可用 | 页面级操作无损；重采样压缩属有损（`pdf_optimize` 分档）；**混合合并**（Word/PPT/Excel/图片/PDF → 一份 PDF，另可「→ 图片」逐页 PNG/JPG 打 ZIP）、**Word/PPT 真合并**（可编辑 .docx/.pptx）、**多图合成一张**（网格/纵向/横向） |

---

## 四、高精度有困难的（收费重灾区）

| 清单方向 | 状态 | 当前实现 / 说明 |
|---|---|---|
| 复杂 PDF → Word（还原版式） | ◐ 部分 | pdf2docx + 自研后处理，**保内容、不追求像素级版式**；双栏/跨页表格需人工核对。这是主动取舍，不与 Acrobat 硬拼 |
| 扫描件/图片 → Word（带排版） | ◐ 部分 | OCR 回退产出可编辑 DOCX，版式按坐标重建，复杂表格会简化 |
| 无框线/合并单元格表格 → Excel | ◐ 部分 | 已有无框线启发式与合并单元格处理，复杂版面仍需人工核对 |
| PDF → PPT（可编辑） | ✅ 本地可用 | `pdf → pptx`：**文本按坐标还原为可编辑文本框，不是「把每页截图塞进 PPT」**——这正是清单提醒要甄别的地方 |
| 数学公式 → LaTeX / Word 公式 | ◐ 部分 | 无独立「图片公式 → LaTeX」入口；公式识别仅服务于 PDF→MD/DOCX 链路，四级后端可插拔 |
| 手写体 → 文字 | ⛔ 不做 | 通用 OCR 对手写不稳定，专用模型才有意义 |
| PDF 原页内容编辑 | ◐ 部分 | `pdf_edit_text`（近似等长文字替换）与 `pdf_edit_content`（块级改字/删字/换图/贴图/批注）已实现；完整自动回流重排不做，替代路径为 OCR→可编辑格式→重排 |
| PDF→Excel 票据结构化 | ✅ 本地可用 | `extract_fields`（发票/合同/简历模板 → JSON）+ `invoice_ledger`（多份 → Excel 台账）；扫描件需先 OCR |
| CAJ → PDF | ⛔ 不做 | 知网私有格式，建议直接下载 PDF 版 |
| PDF → 大纲/目录 | ✅ 本地可用 | `pdf_outline`：逐页按字号层级提取标题，输出 Markdown 大纲；思维导图不做 |
| PDF → DWG（CAD） | ⛔ 不做 | 图层信息在导出时已丢失，原理上不可逆 |
| PDF / 图片 → LaTeX 源码 | ⛔ 不做 | 需完整版式+公式重建，Nougat/Mathpix 专属领域 |
| 古籍竖排 / 繁体异体字 OCR | ⛔ 不做 | 通用引擎失效，需专业平台 |

---

## 五、非文档类（清单扩展）

| 清单方向 | 状态 | 说明 |
|---|---|---|
| 音频/视频 → 文字 | ⛔ 不做 | 与文档转换无关，Whisper/剪映更合适 |
| PPT → 视频 | ⛔ 不做 | PPT 自带导出 |
| 视频 → GIF / 提取音频 | ⛔ 不做 | ffmpeg 本职 |
| Word 试卷 → 纯题目文本（去答案） | ⛔ 不做 | 属内容清洗，规则明确时脚本更快 |

---

## 六、汇总

### 6.1 已覆盖（177 条转换能力，以 `GET /api/transformations` 实测为准）

- **PDF 为源（12 条）**：PDF → DOCX / HTML（语义或保真）/ JPG（含 `.jpeg` 别名）/ JPEG 2000 / Markdown / PNG / PPTX / RTF / TIFF / TXT / XLSX / XML
- **图片为源（106 条）**：9 种栅格格式（PNG / JPG / BMP / TIFF / WebP / GIF / ICO / AVIF / HEIC）两两互转 72 条；PSD 合并图 → 9 种栅格 + PDF 10 条；相机 RAW → 9 种栅格 + PDF 10 条（可选 rawpy）；图片 → PDF 8 条（JPG/PNG/WEBP/BMP/TIFF/GIF/HEIC/AVIF）；图片 → Excel 6 条（5 种表格截图 + HEIC）
- **Office / OpenDocument 为源（29 条注册转换；DOCM/DOTX/XLSM/XLTX/PPTM/PPSX/POTX 作为同构扩展名复用这些链路）**：DOCX → HTML / MD / PDF / PNG / JPG / TXT；DOC / RTF → PDF；PPT / PPTX / XLS / XLSX → PNG / JPG；PPT / PPTX / XLS / XLSX / ODT → PDF；ODS → XLSX / CSV；ODP → PPTX；XLSX → CSV / TSV / JSON / HTML / XML（SpreadsheetML 或结构树）
- **文本 / 标记 / 结构化（29 条）**：TXT / MD / HTML（10 条，含 MD → DOCX/HTML/TXT/PDF/JSON(AST)/LaTeX）；EML / EPUB → TXT / MD / HTML（6 条）；CSV / TSV / JSON 互转及 → XLSX（7 条）；JSON ↔ YAML、YAML → CSV/XLSX（4 条）；XML → JSON/YAML（2 条）
- **漫画包（1 条）**：CBZ → PDF

### 6.2 明确不做（不必再讨论）

1. **格式升级类**：`.doc/.xls/.ppt → 除 PDF 外的新格式`、`.wps/.et/.dps` —— Office/WPS「另存为」即可。
2. **专用软件领域**：SVG、LaTeX、EPUB 生成、XMind、DWG/CAD、音视频、系统输入法/长尾格式。
3. **逆向收费区**：复杂版式 PDF→Word 的像素级还原、PDF→DWG、PDF→LaTeX 源码、手写体/古籍 OCR。
4. **法律/合规风险**：带 DRM 的电子书转换。

### 6.3 已完成（P1 / P2 / P3 / P4 / P5 / P6）

| 项 | 交付内容 | 验证 |
|---|---|---|
| P1 图片格式互转 | `converters/image_formats.py`，9 种栅格两两互转 72 个方向 + PSD 合并图 10 个方向 + 相机 RAW 10 个方向；外加图片导出/像素格式选项（质量/体积/尺寸/DPI/背景/颜色模式/黑白二值/调色板颜色数与抖动/位深/压缩/多页与动图/ICO 多尺寸/ICC/色度采样/元数据/预设）；EXIF 摆正、多帧输出 ZIP；16-bit 编码见 `image_pixel_codecs.py`，内嵌 ICC 见 `icc_profiles.py` | `tests/test_image_formats.py` + `tests/test_image_export_api.py` |
| P2 图片 → PDF 位流直嵌 | 改用 `insert_image(stream=...)`，JPEG 原样嵌入（`extract_image(...)["ext"] == "jpeg"`），多帧逐页，页面尺寸按 DPI 换算 | 同上 + 既有 `test_image_to_pdf` / `test_multiframe_image_keeps_all_pages` |
| P3 docx → md/html | `converters/docx_markup.py`：标题、列表、粗斜体、表格、Markdown 转义与 HTML 转义 | `tests/test_docx_markup.py` |
| P4 md → pdf | `converters/markdown_pdf.py`：复用 `markdown_to_html` + PyMuPDF Story；实现映射见 `docs/ARCHITECTURE.md` §4.3 | `tests/test_markdown_pdf.py` |
| P5 截图表格 → Excel | `tables/image_table.py`（行聚类 + 列投影）+ `converters/image_table.py`（多 sheet、表头加粗）；OCR 引擎新增 `recognize_image_boxes` | `tests/test_image_table.py` |
| P6 HEIC 支持 | `image_support.py` 统一图片读取入口（按需注册 `pillow-heif`）；HEIC ↔ 8 种栅格 + PDF + XLSX | `tests/test_image_formats.py` + `tests/test_p0_limits.py` |
| P2 图片扩展 | AVIF/HEIC 编解码、PSD 合并图导出、相机 RAW 只读解码（可选 rawpy）、批量与多帧扩展；见 `docs/FORMAT_EXPANSION_PLAN.md` §8.4 | `tests/test_image_formats.py` + `tests/test_p0_limits.py` |
| 图片导出与像素格式 P1/P2 | 1-bit/调色板抖动/16-bit/TIFF 压缩/多页/动图/ICO 多尺寸/ICC；AVIF/HEIC 写出、PSD 合并图导出、RAW 只读解码 | `tests/test_image_formats.py` + `tests/test_image_export_api.py` |
| 格式扩展 P0–P2 | PDF → JPEG / JPEG 2000 / HTML / XML / RTF；Word / Excel / PPT → PNG / JPG；Excel → HTML / XML；Markdown → JSON / LaTeX；混合合并 → PDF / 图片、Word/PPT 真合并、多图合成一张 | 见 `docs/CAPABILITY_INVENTORY.md` 与 `tests/test_p0_*.py` |

### 6.4 待研究（P7）

| 优先级 | 缺口 | 现状 | 预估 |
|---|---|---|---|
| P7 | OFD → PDF | 已评估未开工（`docs/OFD_FEASIBILITY.md`） | 4–6 周，**需真实样本** |

### 6.5 当前实现与清单的三点差异（值得记住）

1. **清单把「图片→PDF」当无损**：P2 之后本工具确为位流直嵌，与清单判断一致。
2. **清单把「PDF→PPT」列为几乎无解**：本工具用文本坐标还原为可编辑文本框，已越过"截图塞 PPT"这一档，属本项目的差异化能力。
3. **清单强调「扫描件→Word 带排版」是收费核心**：本工具选择「OCR 出文本 + 坐标重建」的保内容路线，不承诺版式，界面标「尽力还原」——与清单判断一致，属合理取舍。
