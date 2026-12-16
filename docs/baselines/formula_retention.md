# 公式保留率专项基线（`tools.eval_formula_retention`）

测量 PDF 文本层疑似公式行在可编辑 DOCX 里的两类结果：

- **保留率**：公式行内容签名（字母数字小写化）的字符 bigram 覆盖率 ≥ 0.7，文本或 OMML 均算保留；
- **可编辑率**：同一签名与某个 `m:oMath` 对象文本的 bigram 覆盖率 ≥ 0.7，即真正转成可编辑 OMML 公式。

候选行口径：无中日韩字符、≥2 字符；行内数学字体（CMMI/CMSY/CMEX/LM Math/STIX/Symbol 等）字符占比 ≥ 35%，
或转换侧 `looks_like_formula()` 命中；签名少于 4 个实义字符的碎片不参与统计。

## 复现

```powershell
$env:PYTHONNOUSERSITE="0"; $env:PYTHONPATH="E:\zwl\convert"
py -3.12 -m tools.eval_formula_retention --only "arxiv_math" `
  --output docs/baselines/formula_retention.json --markdown docs/baselines/formula_retention.md
```

## 结果（5 份 arXiv 数学论文，全文）

| 样本 | 公式行 | 保留率 | 可编辑率 | OMML 对象 | 未保留 | 耗时 |
|---|---:|---:|---:|---:|---:|---:|
| 公开-arxiv_math_ap_01.pdf | 787 | 1.0 | 0.7001 | 313 | 0 | 301.86s |
| 公开-arxiv_math_na_01.pdf | 415 | 1.0 | 0.7976 | 180 | 0 | 258.82s |
| 公开-arxiv_math_ph_01.pdf | 94 | 1.0 | 0.8298 | 69 | 0 | 39.20s |
| 公开-arxiv_math_pr_01.pdf | 965 | 1.0 | 0.7503 | 418 | 0 | 327.44s |
| 公开-arxiv_math_st_01.pdf | 273 | 1.0 | 0.5861 | 119 | 0 | 223.95s |

| 汇总 | 公式行 | 保留率 | 可编辑率 |
|---|---:|---:|---:|
| 5 份样本 | 2534 | 1.0000 | **0.7277** |

## 本轮提升（0.6275 → 0.7277）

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
- 未转 OMML 的剩余公式行主要是：pix2tex 输出 `\begin{array}` 矩阵、`\stackrel`/`\overset` 等结构性命令
  （白名单主动拒绝，避免公式语义被改错）、以及被合并进正文句子里、源行本身不是公式行的行内数学。

## 代价

- 公式密集文档明显变慢：同一批样本从约 72 s 增至约 19 分钟（每份文档最多 300 次 OCR，单次约 0.32 s，
  另加行框渲染与模型首次加载约 12 s）。按「精度优先」口径接受；未安装 pix2tex 时无此开销。