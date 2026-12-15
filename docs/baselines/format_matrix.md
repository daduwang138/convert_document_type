# 全能力格式矩阵评测

生成时间：2026-12-16 04:45:38；语料目录 `tests/测试文件`（不入库）。

## 汇总

| 能力数 | pass | warn | fail | 无样本 | 召回样本 | 平均召回 | 最低召回 |
|---|---|---|---|---|---|---|---|
| 96 | 95 | 1 | 0 | 0 | 84 | 0.9989 | 0.9828 |

判定：`pass` 输出全部有效且字符召回 ≥ 0.99；`warn` 有效但召回 [0.9, 0.99)；`fail` 任一失败；`no_sample` 语料里没有该源格式的文件。

## 逐条能力

| 能力 | 状态 | 样本数 | 最低召回 | 样例结果 |
|---|---|---|---|---|
| jpg->pdf | pass | 2 | - | 0.02s；0.0s |
| png->pdf | pass | 2 | - | 0.05s；0.02s |
| webp->pdf | pass | 2 | - | 0.11s；0.08s |
| bmp->pdf | pass | 2 | - | 0.03s；0.08s |
| tiff->pdf | pass | 2 | - | 0.03s；0.06s |
| gif->pdf | pass | 1 | - | 0.06s |
| heic->pdf | pass | 2 | - | 0.1s；0.06s |
| png->jpg | pass | 2 | - | 0.02s；0.01s |
| png->bmp | pass | 2 | - | 0.01s；0.01s |
| png->tiff | pass | 2 | - | 0.02s；0.01s |
| png->webp | pass | 2 | - | 0.19s；0.1s |
| jpg->png | pass | 2 | - | 0.1s；0.09s |
| jpg->bmp | pass | 2 | - | 0.01s；0.01s |
| jpg->tiff | pass | 2 | - | 0.03s；0.02s |
| jpg->webp | pass | 2 | - | 0.21s；0.12s |
| bmp->png | pass | 2 | - | 0.06s；0.07s |
| bmp->jpg | pass | 2 | - | 0.01s；0.02s |
| bmp->tiff | pass | 2 | - | 0.01s；0.02s |
| bmp->webp | pass | 2 | - | 0.1s；0.19s |
| tiff->png | pass | 2 | - | 0.06s；0.07s |
| tiff->jpg | pass | 2 | - | 0.01s；0.02s |
| tiff->bmp | pass | 2 | - | 0.01s；0.01s |
| tiff->webp | pass | 2 | - | 0.1s；0.18s |
| webp->png | pass | 2 | - | 0.11s；0.09s |
| webp->jpg | pass | 2 | - | 0.04s；0.02s |
| webp->bmp | pass | 2 | - | 0.03s；0.01s |
| webp->tiff | pass | 2 | - | 0.04s；0.02s |
| heic->png | pass | 2 | - | 0.1s；0.08s |
| heic->jpg | pass | 2 | - | 0.05s；0.03s |
| heic->bmp | pass | 2 | - | 0.04s；0.02s |
| heic->tiff | pass | 2 | - | 0.05s；0.03s |
| heic->webp | pass | 2 | - | 0.2s；0.12s |
| png->xlsx | pass | 1 | 1.0 | 3.39s召回1.0000 |
| jpg->xlsx | pass | 1 | 1.0 | 2.09s召回1.0000 |
| bmp->xlsx | pass | 1 | 1.0 | 1.56s召回1.0000 |
| tiff->xlsx | pass | 1 | 1.0 | 1.4s召回1.0000 |
| webp->xlsx | pass | 1 | 1.0 | 1.68s召回1.0000 |
| heic->xlsx | pass | 1 | 1.0 | 1.49s召回1.0000 |
| pdf->png | pass | 3 | - | 0.06s；0.31s；0.2s |
| pdf->tiff | pass | 3 | - | 0.05s；0.43s；0.27s |
| pdf->jpg | pass | 3 | - | 0.02s；0.19s；0.11s |
| pdf->jp2 | pass | 3 | - | 0.17s；1.61s；0.83s |
| docx->png | pass | 3 | - | 4.45s；1.76s；2.18s |
| pptx->png | pass | 3 | - | 0.56s；0.18s；1.82s |
| ppt->png | pass | 1 | - | 0.12s |
| xlsx->png | pass | 3 | - | 4.77s；3.99s；4.59s |
| xls->png | pass | 3 | - | 3.99s；4.02s；4.13s |
| docx->jpg | pass | 3 | - | 2.07s；2.41s；2.6s |
| pptx->jpg | pass | 3 | - | 0.35s；1.44s；1.73s |
| ppt->jpg | pass | 1 | - | 0.11s |
| xlsx->jpg | pass | 3 | - | 4.13s；4.13s；4.36s |
| xls->jpg | pass | 3 | - | 4.09s；4.11s；6.31s |
| pdf->txt | pass | 3 | 1.0 | 0.02s召回1.0000；0.09s召回1.0000；0.06s召回1.0000 |
| pdf->md | pass | 3 | 0.9998 | 0.04s召回1.0000；0.97s召回0.9998；0.34s召回1.0000 |
| pdf->xlsx | warn | 3 | 0.9828 | 0.12s召回0.9828；3.91s召回0.9943；1.5s召回0.9902 |
| pdf->html | pass | 3 | 0.9983 | 0.04s召回0.9983；0.94s召回0.9998；0.3s召回1.0000 |
| pdf->xml | pass | 3 | 0.9983 | 0.04s召回0.9983；0.97s召回0.9998；0.31s召回1.0000 |
| pdf->rtf | pass | 3 | 0.9998 | 5.71s召回1.0000；11.53s召回0.9998；7.36s召回1.0000 |
| pdf->docx | pass | 3 | 1.0 | 0.45s召回1.0000；6.35s召回1.0000；2.41s召回1.0000 |
| pdf->pptx | pass | 3 | 1.0 | 0.05s召回1.0000；0.16s召回1.0000；0.1s召回1.0000 |
| doc->pdf | pass | 3 | - | 2.06s；2.41s；2.82s |
| rtf->pdf | pass | 1 | 1.0 | 2.53s召回1.0000 |
| odt->pdf | pass | 2 | 1.0 | 0.05s召回1.0000；0.08s召回1.0000 |
| xls->pdf | pass | 3 | - | 4.6s；4.29s；4.39s |
| xlsx->pdf | pass | 3 | 0.9937 | 4.8s召回0.9937；4.7s召回0.9975；4.83s召回0.9987 |
| ppt->pdf | pass | 1 | - | 0.2s |
| pptx->pdf | pass | 3 | 1.0 | 0.2s召回1.0000；0.11s；1.25s（环境注） |
| html->pdf | pass | 2 | 1.0 | 0.17s召回1.0000；0.2s召回1.0000 |
| txt->pdf | pass | 2 | 0.9949 | 0.15s召回1.0000；0.81s召回0.9949 |
| docx->pdf | pass | 3 | 1.0 | 2.56s召回1.0000；2.96s；5.78s召回1.0000 |
| docx->txt | pass | 3 | 1.0 | 0.0s召回1.0000；0.0s；0.0s召回1.0000 |
| docx->md | pass | 3 | 1.0 | 0.0s召回1.0000；0.0s；0.01s召回1.0000 |
| docx->html | pass | 3 | 1.0 | 0.0s召回1.0000；0.0s；0.01s召回1.0000 |
| txt->docx | pass | 2 | 1.0 | 0.02s召回1.0000；2.23s召回1.0000 |
| md->docx | pass | 1 | 0.9915 | 0.03s召回0.9915 |
| xlsx->csv | pass | 3 | 1.0 | 0.01s召回1.0000；0.01s召回1.0000；0.01s召回1.0000 |
| xlsx->json | pass | 3 | 1.0 | 0.0s召回1.0000；0.01s召回1.0000；0.01s召回1.0000 |
| xlsx->html | pass | 3 | 0.9988 | 0.0s召回1.0000；0.03s召回0.9988；0.07s召回1.0000 |
| xlsx->xml | pass | 3 | 1.0 | 0.0s召回1.0000；0.03s召回1.0000；0.07s召回1.0000 |
| csv->xlsx | pass | 1 | 1.0 | 0.01s召回1.0000 |
| json->xlsx | pass | 1 | 1.0 | 0.0s召回1.0000 |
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
