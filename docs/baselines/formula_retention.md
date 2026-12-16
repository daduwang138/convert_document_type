# 公式保留率专项基线（`tools.eval_formula_retention`）

测量 PDF 文本层疑似公式行在可编辑 DOCX 里的两类结果：

- **保留率**：公式行内容签名（字母数字小写化）的字符 bigram 覆盖率 ≥ 0.7，文本或 OMML 均算保留；
- **可编辑率**：同一签名与某个 `m:oMath` 对象文本的 bigram 覆盖率 ≥ 0.7，即真正转成可编辑 OMML 公式。

候选行口径：无中日韩字符、≥2 字符；行内数学字体（CMMI/CMSY/CMEX/LM Math/STIX/Symbol 等）字符占比 ≥ 35%，
或转换侧 `looks_like_formula()` 命中；签名少于 4 个实义字符的碎片不参与统计。

## 复现

```powershell
$env:PYTHONNOUSERSITE="0"; $env:PYTHONPATH="E:\zwl\convert"
py -3.12 -m tools.eval_formula_retention `
  --output docs/baselines/formula_retention.json --markdown docs/baselines/formula_retention.md
```

## 结果（全部样本，全文，2026-12-16 刷新）

| 样本 | 公式行 | 保留率 | 可编辑率 | OMML 对象 | 未保留 | 耗时 |
|---|---:|---:|---:|---:|---:|---:|
| AI系统：原理与架构--911页.pdf | 1 | 1.0 | 1.0 | 5 | 0 | 239.36s |
| 公开-arxiv_cs_ai_01.pdf | 26 | 1.0 | 0.0385 | 3 | 0 | 31.88s |
| 公开-arxiv_cs_ai_02.pdf | 2 | 1.0 | 1.0 | 2 | 0 | 21.98s |
| 公开-arxiv_cs_cl_01.pdf | 14 | 1.0 | 0.7857 | 15 | 0 | 131.34s |
| 公开-arxiv_cs_cl_02.pdf | 12 | 1.0 | 0.1667 | 3 | 0 | 17.93s |
| 公开-arxiv_cs_cv_01.pdf | 39 | 1.0 | 0.8462 | 25 | 0 | 82.02s |
| 公开-arxiv_cs_cv_02.pdf | 6 | 1.0 | 0.3333 | 6 | 0 | 48.38s |
| 公开-arxiv_cs_lg_01.pdf | 6 | 1.0 | 0.1667 | 5 | 0 | 49.12s |
| 公开-arxiv_cs_lg_02.pdf | 139 | 1.0 | 0.7626 | 106 | 0 | 98.21s |
| 公开-arxiv_deepseekmath_01.pdf | 9 | 1.0 | 0.1111 | 2 | 0 | 14.4s |
| 公开-arxiv_econ_em_01.pdf | 391 | 1.0 | 0.8261 | 180 | 0 | 179.44s |
| 公开-arxiv_gpt4_01.pdf | 6 | 1.0 | 0.3333 | 2 | 0 | 21.86s |
| 公开-arxiv_math_ap_01.pdf | 787 | 1.0 | 0.7001 | 307 | 0 | 327.15s |
| 公开-arxiv_math_na_01.pdf | 415 | 1.0 | 0.8313 | 198 | 0 | 253.4s |
| 公开-arxiv_math_ph_01.pdf | 94 | 1.0 | 0.8298 | 67 | 0 | 52.36s |
| 公开-arxiv_math_pr_01.pdf | 965 | 1.0 | 0.7554 | 429 | 0 | 352.8s |
| 公开-arxiv_math_st_01.pdf | 273 | 1.0 | 0.5934 | 116 | 0 | 243.19s |
| 公开-arxiv_zephyr_01.pdf | 4 | 1.0 | 0.5 | 3 | 0 | 37.9s |

| 汇总 | 公式行 | 保留率 | 可编辑率 |
|---|---:|---:|---:|
| 18 份样本 | 3189 | 1.0000 | **0.7375** |
| 其中 arXiv math 5 份（与上版同口径） | 2534 | 1.0000 | **0.7360** |

> 本版把默认扫描范围扩到样本目录下全部含公式行的文件（此前只跑 `--only arxiv_math`），因此总量从 5 份
> 2534 行变成 18 份 3189 行；同口径比较看第二行。本轮矩阵/上下叠标支持使 5 份数学论文可编辑率从
> **0.7277 → 0.7360**（+0.83pp）：ap 0.7001 持平、na 0.7976→0.8313、ph 0.8298 持平、
> pr 0.7503→0.7554、st 0.5861→0.5934。

## 历史提升（0.6275 → 0.7277，2026-12-16）

- 新增 `restore_formulas_ocr` 保真 pass（排在 `formula` 启发式之后）：
  - **阶段一（整段）**：段落签名与 PDF 公式行完全一致（且启发式没命中）时，按源 PDF 行框 3× 渲染裁剪图，
    交进程内 pix2tex 识别成 LaTeX，清理命令后转 OMML 整段替换；
  - **阶段二（段内）**：pdf2docx 把「正文 + 公式」并成一段时，按「去空白后与 PDF 公式行文本完全一致」定位
    公式片段，只把片段插入为行内 `m:oMath`，周围正文保持普通 `w:r`。
- **高精度门禁**（任一不过就保留原文，宁缺毋滥）：LaTeX 命令必须在手写解析器白名单内；OMML 可见文本对源签名
  bigram 覆盖率 ≥ 0.6；可见文本长度不超过源签名的 max(3×, +12)；源文本含负号且无箭头时把 pix2tex 高频错读的
  `\leftarrow` 纠正为 `-`；正文行（2 个以上普通英文词）不送 OCR；同一行框只 OCR 一次；单文档最多 OCR 300 次；
  pix2tex 未安装时该 pass 直接跳过。
- `omml.py` 同步增强：`sanitize_latex` 清理 `\textstyle`/`\left`/`\right`/`\mathrm`/`\mathbf`/`\hat`/`\tilde`/`\vec`
  等样式与重音命令、把 `\sp`/`\sb` 改写为上下标、把 `\{`/`\}` 转成可渲染的花括号命令；
  上下标内容按子序列解析（`x_{\alpha}`、`h_{\mathrm{min}}` 不再原样输出命令名）；符号映射补齐
  `\longrightarrow`/`\bigoplus`/`\setminus`/`\Upsilon` 等约 60 个常用命令。

## 本轮新增（2026-12-16 稍后）

- `omml.py` 支持矩阵环境 `array/matrix/pmatrix/bmatrix/Bmatrix/vmatrix/Vmatrix`（OMML `m:m`/`m:mr`/`m:e`，
  带括号环境额外包 `m:d`）、`\overset/\underset/\stackrel`（`m:limUpp`/`m:limLow`），并在白名单加入
  `begin/end/hline` 与环境名；`sanitize_latex` 去掉 `\hline/\hdashline/\cline` 装饰同时保护 `\\` 行分隔不被
  `\\ ` 间距规则误删。
- 同步修复流式排版两项确定性缺陷：`fidelity/spaces.py` 按源 PDF 文本流恢复英文单词间空格（0.6% 阈值、
  唯一匹配才改，保留 run 格式）；`font.py` 兜底重映射多行段落残留 PDF 内部字体名，并保护已落成 Word 字体的名字。

## 剩余与代价

- 未转 OMML 的剩余公式行主要是：被合并进正文句子里的行内数学、OCR 输出仍含白名单外命令或结构歧义、
  以及 `cs_*` 等非数学论文中被启发式/OCR 判不准的碎片行（宁缺毋滥保留原文）。
- 公式密集文档明显变慢：样本逐份数十秒到数分钟（文档上限 300 次 OCR，单次约 0.32 s，另加行框渲染与
  模型首次加载约 12 s）；全量 18 份样本本轮耗时约 40 分钟。按「精度优先」口径接受；未安装 pix2tex 时无此开销。