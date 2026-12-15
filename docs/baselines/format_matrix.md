# 全能力格式矩阵评测

生成时间：2026-12-16 04:30:26；语料目录 `tests/测试文件`（不入库）。

## 汇总

| 能力数 | pass | warn | fail | 无样本 | 召回样本 | 平均召回 | 最低召回 |
|---|---|---|---|---|---|---|---|
| 96 | 95 | 1 | 0 | 0 | 78 | 0.9988 | 0.9828 |

判定：`pass` 输出全部有效且字符召回 ≥ 0.99；`warn` 有效但召回 [0.9, 0.99)；`fail` 任一失败；`no_sample` 语料里没有该源格式的文件。

## 逐条能力

| 能力 | 状态 | 样本数 | 最低召回 | 样例结果 |
|---|---|---|---|---|
| jpg->pdf | pass | 2 | - | 0.01s；0.0s |
| png->pdf | pass | 2 | - | 0.05s；0.02s |
| webp->pdf | pass | 2 | - | 0.11s；0.07s |
| bmp->pdf | pass | 2 | - | 0.03s；0.08s |
| tiff->pdf | pass | 2 | - | 0.03s；0.06s |
| gif->pdf | pass | 1 | - | 0.06s |
| heic->pdf | pass | 2 | - | 0.1s；0.07s |
| png->jpg | pass | 2 | - | 0.02s；0.01s |
| png->bmp | pass | 2 | - | 0.01s；0.01s |
| png->tiff | pass | 2 | - | 0.02s；0.01s |
| png->webp | pass | 2 | - | 0.18s；0.1s |
| jpg->png | pass | 2 | - | 0.1s；0.09s |
| jpg->bmp | pass | 2 | - | 0.01s；0.01s |
| jpg->tiff | pass | 2 | - | 0.03s；0.02s |
| jpg->webp | pass | 2 | - | 0.2s；0.12s |
| bmp->png | pass | 2 | - | 0.06s；0.07s |
| bmp->jpg | pass | 2 | - | 0.01s；0.02s |
| bmp->tiff | pass | 2 | - | 0.01s；0.03s |
| bmp->webp | pass | 2 | - | 0.1s；0.18s |
| tiff->png | pass | 2 | - | 0.06s；0.07s |
| tiff->jpg | pass | 2 | - | 0.01s；0.02s |
| tiff->bmp | pass | 2 | - | 0.01s；0.01s |
| tiff->webp | pass | 2 | - | 0.1s；0.18s |
| webp->png | pass | 2 | - | 0.11s；0.09s |
| webp->jpg | pass | 2 | - | 0.04s；0.02s |
| webp->bmp | pass | 2 | - | 0.03s；0.01s |
| webp->tiff | pass | 2 | - | 0.04s；0.02s |
| heic->png | pass | 2 | - | 0.11s；0.08s |
| heic->jpg | pass | 2 | - | 0.04s；0.03s |
| heic->bmp | pass | 2 | - | 0.04s；0.02s |
| heic->tiff | pass | 2 | - | 0.05s；0.03s |
| heic->webp | pass | 2 | - | 0.2s；0.12s |
| png->xlsx | pass | 1 | - | 1.89s |
| jpg->xlsx | pass | 1 | - | 0.94s |
| bmp->xlsx | pass | 1 | - | 0.71s |
| tiff->xlsx | pass | 1 | - | 0.71s |
| webp->xlsx | pass | 1 | - | 0.84s |
| heic->xlsx | pass | 1 | - | 0.93s |
| pdf->png | pass | 3 | - | 0.05s；0.32s；0.23s |
| pdf->tiff | pass | 3 | - | 0.05s；0.44s；0.27s |
| pdf->jpg | pass | 3 | - | 0.03s；0.19s；0.12s |
| pdf->jp2 | pass | 3 | - | 0.18s；1.65s；0.84s |
| docx->png | pass | 3 | - | 4.26s；1.93s；2.13s |
| pptx->png | pass | 3 | - | 0.56s；0.18s；1.87s |
| ppt->png | pass | 1 | - | 0.1s |
| xlsx->png | pass | 3 | - | 4.29s；4.16s；4.44s |
| xls->png | pass | 3 | - | 4.1s；4.16s；4.26s |
| docx->jpg | pass | 3 | - | 2.09s；2.42s；2.62s |
| pptx->jpg | pass | 3 | - | 0.34s；1.48s；1.74s |
| ppt->jpg | pass | 1 | - | 0.1s |
| xlsx->jpg | pass | 3 | - | 4.1s；4.12s；4.29s |
| xls->jpg | pass | 3 | - | 3.93s；4.14s；4.1s |
| pdf->txt | pass | 3 | 1.0 | 0.01s召回1.0000；0.08s召回1.0000；0.06s召回1.0000 |
| pdf->md | pass | 3 | 0.9998 | 0.04s召回1.0000；0.98s召回0.9998；0.34s召回1.0000 |
| pdf->xlsx | warn | 3 | 0.9828 | 0.13s召回0.9828；3.97s召回0.9943；1.49s召回0.9902 |
| pdf->html | pass | 3 | 0.9983 | 0.04s召回0.9983；0.94s召回0.9998；0.3s召回1.0000 |
| pdf->xml | pass | 3 | 0.9983 | 0.04s召回0.9983；0.97s召回0.9998；0.3s召回1.0000 |
| pdf->rtf | pass | 3 | 0.9998 | 5.04s召回1.0000；11.15s召回0.9998；7.22s召回1.0000 |
| pdf->docx | pass | 3 | 1.0 | 0.46s召回1.0000；6.36s召回1.0000；2.42s召回1.0000 |
| pdf->pptx | pass | 3 | 1.0 | 0.05s召回1.0000；0.17s召回1.0000；0.1s召回1.0000 |
| doc->pdf | pass | 3 | - | 1.98s；2.45s；2.84s |
| rtf->pdf | pass | 1 | 1.0 | 2.28s召回1.0000 |
| odt->pdf | pass | 2 | 1.0 | 0.05s召回1.0000；0.08s召回1.0000 |
| xls->pdf | pass | 3 | - | 4.57s；4.37s；4.43s |
| xlsx->pdf | pass | 3 | 0.9937 | 4.63s召回0.9937；4.87s召回0.9975；4.86s召回0.9987 |
| ppt->pdf | pass | 1 | - | 0.09s |
| pptx->pdf | pass | 3 | 1.0 | 0.25s召回1.0000；0.1s；1.25s（环境注） |
| html->pdf | pass | 2 | 1.0 | 0.16s召回1.0000；0.2s召回1.0000 |
| txt->pdf | pass | 2 | 0.9949 | 0.15s召回1.0000；0.74s召回0.9949 |
| docx->pdf | pass | 3 | 1.0 | 2.61s召回1.0000；2.84s；5.87s召回1.0000 |
| docx->txt | pass | 3 | 1.0 | 0.0s召回1.0000；0.0s；0.0s召回1.0000 |
| docx->md | pass | 3 | 1.0 | 0.0s召回1.0000；0.0s；0.01s召回1.0000 |
| docx->html | pass | 3 | 1.0 | 0.0s召回1.0000；0.0s；0.01s召回1.0000 |
| txt->docx | pass | 2 | 1.0 | 0.02s召回1.0000；2.44s召回1.0000 |
| md->docx | pass | 1 | 0.9915 | 0.03s召回0.9915 |
| xlsx->csv | pass | 3 | 1.0 | 0.01s召回1.0000；0.01s召回1.0000；0.02s召回1.0000 |
| xlsx->json | pass | 3 | 1.0 | 0.0s召回1.0000；0.01s召回1.0000；0.02s召回1.0000 |
| xlsx->html | pass | 3 | 0.9988 | 0.01s召回1.0000；0.03s召回0.9988；0.08s召回1.0000 |
| xlsx->xml | pass | 3 | 1.0 | 0.0s召回1.0000；0.03s召回1.0000；0.07s召回1.0000 |
| csv->xlsx | pass | 1 | 1.0 | 0.01s召回1.0000 |
| json->xlsx | pass | 1 | 1.0 | 0.01s召回1.0000 |
| json->csv | pass | 1 | 1.0 | 0.0s召回1.0000 |
| csv->json | pass | 1 | 1.0 | 0.0s召回1.0000 |
| md->pdf | pass | 1 | 0.9944 | 0.15s召回0.9944 |
| md->html | pass | 1 | 0.9915 | 0.0s召回0.9915 |
| md->txt | pass | 1 | 0.9915 | 0.0s召回0.9915 |
| md->json | pass | 1 | 1.0 | 0.0s召回1.0000 |
| md->latex | pass | 1 | 0.9915 | 0.0s召回0.9915 |
| html->txt | pass | 2 | 1.0 | 0.0s召回1.0000；0.0s召回1.0000 |
| eml->txt | pass | 1 | 1.0 | 0.01s召回1.0000 |
| eml->md | pass | 1 | 1.0 | 0.0s召回1.0000 |
| eml->html | pass | 1 | 1.0 | 0.0s召回1.0000 |
| epub->txt | pass | 2 | 1.0 | 0.0s召回1.0000；0.04s召回1.0000 |
| epub->md | pass | 2 | 1.0 | 0.0s召回1.0000；0.04s召回1.0000 |
| epub->html | pass | 2 | 1.0 | 0.0s召回1.0000；0.01s召回1.0000 |
| cbz->pdf | pass | 1 | - | 0.14s |
