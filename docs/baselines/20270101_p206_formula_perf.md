# P2-06 公式识别耗时与可编辑率基准（2027-01-01）

## 验收口径

- 样本：`E:\zwl\convert\tests\测试文件\公开-arxiv_cs_ai_01.pdf` 第 4–6 页切片（`E:\zwl\p201_eval\p206_probe\slice_p4_6.pdf`）。
- 完整保真链：显式 `LayoutMode.FLOW`，运行全部保真 pass（含 `formula`、`formula_ocr`）。
- 验收线：切片完整保真链耗时 ≤15 秒；公式可编辑率不回退。

## 性能

| 指标 | 优化前 | 优化后 |
|---|---:|---:|
| 完整保真链耗时 | 31.83 s | **6.65 s** |
| `formula_ocr` pass 耗时 | 29.84 s | **0.284 s** |
| 产物 | — | reflow / 750,684 bytes / 3 页 |

- 复现：`E:\zwl\p201_eval\p206_probe\time_flow.py`（优化的关键路径：文本层确定性公式优先，切片 19 条公式改写全部由文本层命中，无需加载 pix2tex）。
- 说明：机器计时在短时间内有较大波动，上表为同机、同一探针的前后记录；默认自动模式另含 Office 计页/渲染（本机约 24s），不属于公式识别步骤，不能用其判断本项耗时。

## 公式可编辑率

同口径 `tools.eval_formula_retention` 的 `formula_lines` / OMML 判定，切片源公式 23 行（display 20 / inline 3），可评估 21 行：

| 产物 | OMML 对象 | retained | editable | evaluable_editable | 可编辑率 |
|---|---:|---:|---:|---:|---:|
| 优化前（旧逻辑近似产物 `out_flow_fast.docx`） | 9 | 23 | 7 | 7 | 0.3043 |
| 优化后（显式 FLOW `out_flow.docx`） | 24 | 23 | 21 | 21 | **0.9130** |
| 优化后可评估口径 | — | — | — | **21/21** | **1.0000** |

- 复现：`E:\zwl\p201_eval\p206_probe\eval_slice_formula.py`。
- 全量自动模式单样本复核（`py -3.12 -m tools.eval_formula_retention --only 公开-arxiv_cs_ai_01`）：26 行、可编辑率 **0.1538**，与仓库旧基线 `docs/baselines/formula_retention.md` 的 0.1538 持平，未回退；自动模式当前由页数守护回退为混合渲染，切片可编辑率提升来自本次文本层确定性补回与模型路径优化。
- 回归测试：`tests/test_formula_ocr_pass.py`（确定性优先、签名校验、`allow_model=False`、`decode_cap`）、`tests/test_formula_and_real_world.py`（轻量引擎单实例与结果缓存）、`tests/test_page_guard_phases.py`（自动兜底后补确定性公式、不触发模型）。
