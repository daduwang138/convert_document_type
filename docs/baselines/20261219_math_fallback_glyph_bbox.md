# 版面评测修正 Math 回退字形异常 bbox：双基线 0.9788 / 0.9745、0.9788 / 0.9733

## 问题

数学论文 flow 基线（`公开-arxiv_math_pr_01.pdf` 40 页、2030 匹配行）中，
总损失 `dw` 占绝对主体（76.34/总损失），大量短公式行源/目标起点与基线已经对齐
（例如 `t∥2`、`rk⟩`、`s(z)≤`），却因行宽差被记为不对齐。

进一步检查 docx 与回导 PDF 的 rawdict 字符坐标发现：
源 PDF 中 `t`、`∥`、`2` 各自 bbox 正常，回导 PDF 中 `t`、`2` 位置与源完全重合，
但 LibreOffice 用 Cambria Math 回退渲染的个别符号（`⟨` `⟩` `∥` `↦` `∗` 等）
字形 bbox 被字体描述符撑成整行大小：11.05 pt 符号宽 24.8 pt、高 61.6 pt。
评测器原来按 `min(x0)..max(x1)` 算行宽，把整行大小误当可见墨迹宽度。
math_pr 35 页 top mismatch 中 `rk⟩` 13.1→23.7、`t∥2` 14.1→24.8、
`2(V∞` 27.0→23.5 等均为这一现象（实际起点和终点都与源一致）。

全量统计：math_pr 40 页中目标 PDF 有 407 个此类异常符号字符（bbox 宽 >1.5em 且高 >4em，
或宽 >4em），源 PDF 为 0 个；普通数学斜体/花体字符虽有同样偏高的 bbox 高度，
但宽度只有 0.5em 左右，不属于异常。

## 修复

`tools/eval_layout_iou.py::page_lines`：

1. 跳过 `bbox` 宽度 ≤ 0 的零宽组合字符（保持原 `boxes` 过滤口径，不把它们算作墨迹）。
2. 识别异常字形：`bbox 宽 > 4em` 或 `bbox 高 > 4em 且宽 > 1.5em`。
3. 异常字形不再直接使用 bbox，改用其 `origin_x` 到下一个可见字形 `origin_x` 估算范围；
   若为行末异常字形，则估为 `origin_x + 0.4em`。
4. 其余字符（含正常数学斜体字符）完全沿用可见字形 bbox 口径。

仅 `t∥2` 单行示例：`t` bbox 242.64..244.87、`∥` 异常 bbox 237.53..262.37、
`2` bbox 252.72..256.74；修正后行范围 242.64..256.74（宽 14.10 pt），
与源 PDF 242.71..256.78（14.07 pt）一致，不再被记为宽差 +76%。

## 数据

公开双基线（36 份 / 31 份可评估，页匹配均为 1.0000）：

| 基线 | 行位置分 | 严格对齐率 | 块 IoU | 块召回 | τ |
|---|---:|---:|---:|---:|---:|
| flow（前） | 0.9782 | 0.9717 | 0.8020 | 0.9041 | 0.9921 |
| flow（后） | **0.9788** | **0.9745** | 0.8020 | 0.9041 | 0.9921 |
| fixed（前） | 0.9773 | 0.9669 | 0.8171 | 0.9477 | 0.9926 |
| fixed（后） | **0.9788** | **0.9733** | 0.8170 | 0.9477 | 0.9926 |

数学单样本（flow / fixed）：

| 样本 | 行位置分（flow） | 严格对齐（flow） | 行位置分（fixed） | 严格对齐（fixed） |
|---|---:|---:|---:|---:|
| `arxiv_math_pr_01` | 0.9323→**0.9342** | 0.8478→**0.8564** | 0.9277→**0.9326** | 0.8192→**0.8409** |
| `arxiv_math_st_01` | 0.9414→**0.9433** | 0.8554→**0.8636** | 0.9480→**0.9521** | 0.8651→**0.8839** |
| `arxiv_math_ap_01` | 0.9490→**0.9520** | 0.9021→**0.9147** | 0.9413→**0.9470** | 0.8669→**0.8908** |
| `arxiv_math_na_01` | 0.9618→**0.9620** | 0.9350→**0.9361** | 0.9584→**0.9604** | 0.9211→**0.9317** |
| `arxiv_math_ph_01` | 0.9571→**0.9637** | 0.9316→**0.9551** | 0.9397→**0.9580** | 0.8503→**0.9316** |
| `arxiv_deepseekmath_01` | 0.9843→**0.9845** | 0.9944→**0.9957** | 0.9842→**0.9844** | 0.9946→**0.9959** |

`math_st` fixed 严格对齐已越过 0.88；`math_pr` flow 仍为 0.8564、fixed 0.8409，低于 0.88，
剩余差值主要来自 OMML 数学字体与源 TeX 字体的真实宽度差及重复短 token 匹配损耗。

## 验证

- `tests/test_layout_metrics.py` 新增 `test_page_lines_ignore_anomalous_fallback_glyph_bbox`
  （伪造 `t/∥/2` rawdict：异常 bbox 237.53..262.37 被忽略，行起点 242.64、宽度 14.10）；
  `pytest tests/test_layout_metrics.py -q` **15 passed**。
- 全量 flow 基线刷新（`--only '公开-' --max-pages 40 --layout flow`），fixed 基线刷新；
  看板由 `tools.build_benchmark_dashboard` 重新生成并 `--check` 通过。
- 定向 `pytest tests/test_layout_metrics.py tests/test_docs_consistency.py tests/test_benchmark_dashboard.py -q` **26 passed**；全量后端测试 **1608 passed in 406.19s**，ruff/format/mypy、文档一致性测试、`tools.build_benchmark_dashboard --check` 均通过。

## 复现

```powershell
$env:PYTHONNOUSERSITE='0'; $env:PYTHONPATH='E:\zwl\convert'
& 'C:\Program Files\Python312\python.exe' -m tools.eval_layout_iou `
  --only '公开-' --max-pages 40 --layout flow `
  --output docs/baselines/layout_iou_flow.json --markdown docs/baselines/layout_iou_flow.md
& 'C:\Program Files\Python312\python.exe' -m tools.eval_layout_iou `
  --only '公开-' --max-pages 40 --layout fixed `
  --output docs/baselines/layout_iou_fixed.json --markdown docs/baselines/layout_iou_fixed.md
```