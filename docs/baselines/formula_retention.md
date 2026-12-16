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
| 公开-arxiv_math_ap_01.pdf | 787 | 1.0 | 0.6315 | 185 | 0 | 16.13s |
| 公开-arxiv_math_na_01.pdf | 415 | 1.0 | 0.4988 | 31 | 0 | 28.49s |
| 公开-arxiv_math_ph_01.pdf | 94 | 1.0 | 0.6809 | 46 | 0 | 5.68s |
| 公开-arxiv_math_pr_01.pdf | 965 | 1.0 | 0.7016 | 328 | 0 | 13.66s |
| 公开-arxiv_math_st_01.pdf | 273 | 1.0 | 0.5311 | 87 | 0 | 8.22s |

| 汇总 | 公式行 | 保留率 | 可编辑率 |
|---|---:|---:|---:|
| 5 份样本 | 2534 | 1.0000 | 0.6275 |

结论：公式行内容没有丢失（文字兜底 + pdf2docx 保留文本），但只有约 62.75% 进入 OMML 可编辑对象。
未转 OMML 的公式行多是没有显式数学符号的纯代数式（如 `hu2 + 1`），`looks_like_formula` 保守判定不会命中；
后续若要提高可编辑率，需要利用 PDF 字号/基线信息重建上下标结构，不能直接把纯文本公式包进 OMML 以免丢失结构。