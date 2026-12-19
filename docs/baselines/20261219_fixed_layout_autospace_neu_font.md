# 固定版式关闭中英自动间距 + 统计公报西文字体映射 + CJK run 内 ASCII 真实度量（2026-12-19）

## 问题

`公开-妇女发展纲要统计监测报告2024.pdf` 源 1 页固定版式，行位置分 0.8981、严格对齐 0.7467。逐行比对发现：

- 源 PDF 文本层为 `机构比例为70.8%，比2023年提高5.5个百分点。`，没有空格；
- 临时 DOCX 的 textbox run 也没有空格，但经本机 LibreOffice 回导 PDF 后文本变成 `机构比例为70.8%，比 2023 年提高 5.5 个百分点。` 这类带空隙的 span，目标行宽从源 179.74 pt 被撑到 201.00 pt；
- 原因是 Word/LibreOffice 默认启用 `w:autoSpaceDE` / `w:autoSpaceDN`（东亚版式中西文与中文之间自动加间距），固定版式逐行文本框的精确坐标排版不应再叠加渲染器自动间距；
- 同时 `NEU-B3-Regular`（统计公报常用西文字体）落到 Arial：源数字宽约 0.49 em，Arial 为 0.556 em，数字 span 宽度多出约 15%。

## 改动

1. `pdf_fixed_layout.py` 的 `_line_paragraph_xml` 为每个文本框段落写入：

   ```xml
   <w:autoSpaceDE w:val="0"/>
   <w:autoSpaceDN w:val="0"/>
   ```

   关闭渲染器在数字/汉字边界的自动间距，保持 `w:spacing` 按源 bbox 计算的字距补偿为唯一字距来源。

2. `pdf_font_map.py` 的 `_SERIF_HINTS` 增加 `neub3`、`neuhz`，将 `NEU-B3-Regular` / `NEU-HZ-Regular` 映射到 Times New Roman，使西文数字宽度回到源字体 0.49 em 附近；不涉及中文字体映射和其它字体。

3. `pdf_fixed_layout.py` 的 `_line_compensation` 对中文行里由凯体/宋体 run 直接承载的 ASCII 括号、数字启用真实 CJK 字体文件度量（`cjk_metrics=_is_cjk_font(seg_font) or not has_cjk`），不再用 Helvetica 表低估约 20%。2025 统计公报脚注 `[23]见注释[11]。` 的自然宽从 66pt 校正到 71.4pt，负字距由 `-1` twip 变为 `-12` twip，目标行宽 71.4→约 64.2pt（源 64.1pt）。

## 验证与基线

### 妇女发展纲要单样本

`python -m tools.eval_layout_iou --only '妇女发展纲要' --max-pages 40 --layout flow`

| 阶段 | 行位置分 | 严格对齐 | 块 IoU |
|---|---|---|---|
| 修复前 | 0.8981 | 0.7467 | 0.926 |
| 仅关闭 autoSpace | 0.9155 | 0.8590 | 0.9395 |
| 再映射 NEU 字体 | **0.9297** | **0.9582** | **0.9485** |

### 公开语料 36 份（31 份可评估，前 40 页）双基线刷新

| 模式 | 行位置分 | 严格对齐率 | 块 IoU | 块召回 | 阅读顺序 τ | 页匹配率 |
|---|---|---|---|---|---|---|
| flow（旧） | 0.9580 | 0.9306 | 0.7956 | 0.9056 | 0.9921 | 1.0000 |
| flow（前一步：autoSpace+NEU） | 0.9619 | 0.9522 | 0.7972 | 0.9036 | 0.9921 | 1.0000 |
| flow（最终） | **0.9636** | **0.9566** | 0.7989 | 0.9037 | 0.9921 | 1.0000 |
| fixed（旧，31/26 样本） | 0.9526 | 0.9169 | 0.8054 | 0.9358 | 0.9919 | 0.9846 |
| fixed（前一步：autoSpace+NEU） | 0.9611 | 0.9479 | 0.8122 | 0.9473 | 0.9925 | 1.0000 |
| fixed（最终，36/31 样本） | **0.9628** | **0.9523** | 0.8139 | 0.9474 | 0.9925 | 1.0000 |

flow 基线主要中文报告样本提升：

- 2025 年国民经济和社会发展统计公报：0.9125 / 0.8346 → 0.9337 / 0.9717 → **0.9449 / 1.0000**
- 妇女发展纲要：0.8981 / 0.7467 → 0.9297 / 0.9582 → **0.9368 / 0.9713**
- 可信数据空间发展报告：0.9785 / 0.9704 → 0.9845 / 0.9758 → **0.9932 / 1.0000**
- 数字中国发展报告 2024：0.9619 / 0.9508 → 0.9761 / 0.9627 → **0.9916 / 1.0000**
- 统计公报 75 周年：0.9364 / 0.7825 → 0.9693 / 0.9819 → **0.9762 / 0.9837**
- 统计服务成效回顾 2025：0.9370 / 0.9335 → 0.9438 / 0.9855 → **0.9468 / 0.9942**
- 统计工作会议报道：0.9355 / 0.9429 → 0.9405 / 0.9790 → **0.9427 / 0.9910**
- 病历基础模板_黑龙江：0.9493 / 0.8810 → 0.9497 / 0.8821 → **0.9522 / 0.8952**

个别 arXiv/公共云样本出现 ±0.003 量级波动（如 `公共云发展模式与路径研究` 0.9488/0.9324 → 0.9459/0.9247、`math_st` 0.9394/0.8610 → 0.9375/0.8545），整体 flow 行位置分净增 **+0.0056**、严格对齐 **+0.0260**。

## 测试

- `tests/test_pdf_fixed_layout.py` 新增 2 项：默认文本框段落含 `w:autoSpaceDE=0` 与 `w:autoSpaceDN=0`；凯体 run 内 ASCII 括号/数字按真实字体度量补字距；
- `tests/test_pdf_font_map.py` 新增 2 项映射断言：`NEU-B3-Regular` / `NEU-HZ-Regular` → `Times New Roman`；
- 定向：`tests/test_pdf_fixed_layout.py`、`tests/test_pdf_font_map.py` 共 66 passed；全量 `pytest --ignore=tests/test_frontend_render.py -q` 结果见 CHANGELOG；
- 基线文件：`docs/baselines/layout_iou_flow.json/.md`、`docs/baselines/layout_iou_fixed.json/.md` 已刷新。

## 文档同步

README、CHANGELOG、`docs/BENCHMARK.md`、`docs/INDUSTRY_LEADER_GAP.md`、`docs/baselines/README.md` 与 `todolist.md` 已同步；`docs/benchmark_history.json` 记录本轮快照。