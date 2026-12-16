# 可编辑流式版式：确定性保真修复（2026-12-16）

变更（代码）：

- `convert_tool/infrastructure/converters/fidelity/spaces.py`：新增 `spaces` pass，按源 PDF 文本流恢复 pdf2docx 丢弃的英文单词间空格；仅对去空白后唯一匹配的段落插入缺失空格，保留 run 格式。
- `convert_tool/infrastructure/converters/fidelity/font.py`：`_pdf_styles` 的字体改用 `pdf_font_map.map_font`；并对全部 `rFonts` 做兜底重映射，清除多行段落残留的 `CMR10` 等 PDF 内部字体名；`_KEEP_FONTS` 保护已经落成 Word 字体的名字（如 `Segoe UI Symbol`）。
- `convert_tool/infrastructure/converters/fidelity/chain.py`：`spaces` 排在 `title` 与 `text_rescue` 之间，仅对 `pdf2docx` 引擎的正文/混合页生效。

3 页截断片段实测（`tools/eval_layout_iou.py` flow 口径，LibreOffice round-trip）：

| 样本 | 版本 | 行位置分 | 严格对齐 | 块召回 | 源页/目标页 |
|---|---|---:|---:|---:|---|
| 每日时政-12.11（中文单栏） | 修复前 | 0.7609 | 0.4491 | 0.8361 | 3/4 |
| 每日时政-12.11 | 修复后 | 0.7609 | 0.4491 | 0.8361 | 3/4（中文不受空格/字体映射影响） |
| 公开-arxiv_math_st_01 | 修复前 | 0.354 左右 | — | — | 3/6 |
| 公开-arxiv_math_st_01 | 修复后 | 0.4095 | 0.0614 | 0.3898 | 3/5 |
| 公开-arxiv_cs_cl_02 | 修复后 | 0.2144 | 0.0062 | 0.3011 | 3/5 |

产物抽检：`公开-arxiv_math_st_01.prod.docx` 正文恢复为 `to principal component analysis`，`rFonts` 只剩 `Times New Roman / Cambria Math`；`公开-arxiv_cs_cl_02.prod.docx` 为 `Times New Roman / Consolas / Courier New`。

## 源行锁定 pass 落地（受控范围）

`fidelity/flow_lines.py` 已注册进保真链（排在 `font` 之后，共 16 个 pass），但为避免对普通文档的流式版式引入回归，当前只对同时满足以下条件的文档启用：

- 封面区（首个非空长段前）有 ≥3 张顶层表格；
- 存在 `w:tab` 拼接、且匹配到的源 PDF 行跨越 >0.6pt 字号差的段落。

处理逻辑：按基线合并源 PDF 行 → 与段落去空白文本连续同页精确匹配 → 按字号/基线间距拆回逻辑段 → 段内用 `<w:br/>` 锁住源行、按 `pdf_fixed_layout._line_compensation` 补字距、按基线差重算段前距与 exact 行距、按源行 x 重设左右/首行缩进；页首页段前清理空段（保留图形段/分节符），封面多表总高 >90% 页高时压缩末表行高 1000 twips。

3 页「每日时政」片段实测（`tools/eval_layout_iou.py` flow 口径，LibreOffice round-trip）：

| 版本 | 源页/目标页 | 行位置分 | 严格对齐 | 块召回 | τ |
|---|---|---:|---:|---:|---:|
| 修复前（仅 spaces/font） | 3/4 | 0.7609 | 0.4491 | 0.8361 | 1.0 |
| 源行锁定 + 封面压缩 | 3/3 | 0.8377 | 0.6727 | 0.9836 | 1.0 |
| 再修正内嵌图形文本段（`沙场点兵`）的段前距/行高 | 3/3 | 0.8520 | 0.6855 | 0.9508 | 1.0 |
| 图形段后的下一段按其实际行高扣减段前距 | 3/3 | **0.8504** | **0.7240** | 0.9836 | 1.0 |

图形文本段修正：当段落含 `w:drawing` 但文本去空白后能单行精确匹配源行时，不改 run、只按源基线重算段前距与 exact 行高，并把它作为后续段的 `previous_line` 基准；紧邻的下一段扣减段前距时改用图形段实际行高（而非下一段自身行高），使题段起点恢复到源位置；原缩进保持不变，避免内嵌图标宽度造成新的 x 偏移。最终严格对齐由 0.4491（修复前）提升到 **0.7240**，块召回恢复到 **0.9836**。

公开样本前 3 页回归对照（30 份成功样本）：关闭 pass 时均值 0.4841 / 0.1938，开启后 0.4843 / 0.1939（基本持平，无退化样本；`公开-arxiv_math_st_01` 0.4095、`公开-arxiv_cs_cl_02` 0.2144 均保持原值）。全量 26 份（40 页）flow 基线仍待统一刷新。