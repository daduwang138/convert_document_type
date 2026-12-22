# 固定版式矢量框线背景丢失修复（2026-12-22）

## 复现样本

- 本地 `tests/测试文件/2027年军队文职人员公开招考准考证.pdf`（1 页文本层 PDF，按仓库约定不入库）。
- 源 PDF 第 1 页有 71 个矢量图元：35 个白色单元格填充 + 36 条 0.5pt 黑色虚线框线（`dashes=[1 1] 0`），另有 2 张位图（证件照、二维码）。

## 用户可见缺陷

选择「保留原版式（fixed）」转 Word 后，页面内容按坐标保留了，但**整张表格的边框线全部消失**，只剩一堆飘在白底上的文字，观感反而比「尽力还原-可编辑（flow）」的原生表格差。flow 模式会生成真正的 Word 表格并带 Table Grid 实线边框，因此用户感觉 fixed 模式“没保留原版式”。

## 根因

1. `pdf_fixed_layout._BACKGROUND_DPI = 150.0` 是浮点数；当前环境 PyMuPDF 1.28.2 的 `Page.get_pixmap(dpi=...)` 只接受 `int`，传入浮点抛 `TypeError: fz_pixmap_xres_set ... argument 2 of type 'int'`。
2. `_graphics_only_png` 用 `except Exception: return None` 把异常静默吞掉，固定版式页面只在 `_has_vector_art(page)` 为真时尝试写背景图，失败后没有任何告警，最终 docx 里只剩文字文本框与 2 张位图，36 条矢量框线全部丢失。
3. 原有测试 `test_fixed_layout_picture_shape_ids_unique` 只断言 `wp:docPr` 数量 ≥3（3 个文本行就能满足），没有断言矢量页确实写出背景图，因此没有拦住该回归。

## 修复

- `_BACKGROUND_DPI` 改为整数 `300`；`_graphics_only_png` 调用 `get_pixmap(dpi=int(_BACKGROUND_DPI), alpha=False)` 渲染不透明 RGB 背景图，并按 300 dpi 输出，避免细虚线在 Word 缩放后变得过淡/断续。
- 异常分支补 `logger.debug(..., exc_info=True)`，不再完全静默。
- 新增回归测试 `tests/test_pdf_fixed_layout.py::test_fixed_layout_renders_vector_art_background`：构造“无位图、仅矢量矩形框线 + 文本”的 PDF，断言输出 docx 的 `word/media/` 非空、正文含 `a:blip` 且文本可检索；同时把 `test_fixed_layout_uses_floating_boxes` 的锚点检查限定为含 `w:txbxContent` 的文本框锚点，兼容新增背景图锚点。

## 修复前后对比（004 准考证，fixed 模式）

| 指标 | 修复前 | 修复后 |
|---|---|---|
| DOCX 大小 | 71,423 B | 89,926 B |
| `word/media` 数量 | 2（仅证件照 + 二维码） | **3（新增 1 张 300 dpi 背景图 2481×3508）** |
| 背景图锚点 | 0 | **1** |
| 浮动对象总数 / 文本框数 | 61 / 59 | 62 / 59 |
| 页面/字符数 | 1 页 / 1832 字 | 1 页 / 1832 字 |
| 表格框线视觉 | 全部消失，仅文字漂浮 | **36 条虚线框线按源页坐标恢复**，与源 PDF 渲染目视一致 |
| 转换耗时（单文件） | 2.37 s（未渲染背景） | 5.0 s（包含 300 dpi 背景渲染与写入） |

flow 模式对照：1 页、1 张 42×4 原生表格、2 张图片、1832 字、172,781 B、6.48 s；表格框线为 Word Table Grid 实线，观感更接近常见表格，但与源 PDF 的虚线样式不同。

## 测试

- `tests/test_pdf_fixed_layout.py tests/test_page_count_guard.py tests/test_formula_restore.py`：**72 passed in 11.78 s**；
- `ruff check` / `ruff format --check` / `mypy`（`pdf_fixed_layout.py`、测试文件）通过。

## 说明

- 固定版式仍是“页面坐标 + 文本框 + 背景矢量图”的实现，不把表格转成原生 Word 表格；原生表格化仍记在收敛台账 §4 架构性 backlog。
- 背景图从 `alpha=True` 改为不透明 RGB 白底，因为背景图始终以 `behindDoc=1` 置底，文字与位图按更高层级覆盖其上；白底可避免透明通道下 0.5pt 细线抗锯齿发灰、发虚。