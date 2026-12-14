# 表格结构识别：SLANet+ 离线方案

## 1. 一句话回答「要不要联网」

**不需要。** 权重（7.4 MB `slanet-plus.onnx`）随安装包一起发到用户机器，转换时只做本地
ONNX 推理（CPU，0.15–0.25 s/表），运行期**零网络请求**。第一次也不下载——离线装完就能用。
只有一条例外：如果你想换成别的权重，可以放文件到 `%LOCALAPPDATA%` 或用
`CONVERT_TABLE_MODEL_PATH` 指过去，那也是本地文件。

## 2. 为什么上模型（实测缺口）

规则法（`ruling_grid` 框线扫描 + `build_matrix` 列间空白聚类）在**只有排版间距、没有框线**
的报告表上会直接出 0 格：

（下表为**探针口径**：`tests/测试文件` 里 8 份含表文档各取前 3 个「`find_tables` 能抽出 ≥8 格」的
页，200 dpi 原图、不劣化，真值取源 PDF 单元格；与 `eval_table_cer` 的官方口径不同，不可混用。）

| 样本 | 规则法 | 业界包（rapid_table） | 本仓（裁表带 + SLANet+） |
|---|---|---|---|
| 可信数据空间 p38 | 0 格（100% 缺失） | 56.82% CER | **2.45%** |
| 全国数据资源 p17 | 0.00% | 40.14% | **0.00%** |
| 全国数据资源 p18 | 0 格 | 11.63% | **11.63%** |
| 带表格 p1 | 9.41% | 21.96% | 9.41%（走规则法） |
| 申报评审 p4 / p5 / p7 | 22.79 / 0.00 / 2.99% | 34.31 / 15.17 / 20.36% | 22.79 / 0.00 / 2.99%（走规则法） |
| **加权（cell CER）** | **63.97%** | 59.38% | **41.75%** |

结论不是「模型全面碾压规则法」——恰恰相反，**有框线/列对齐好的表规则法更准**（带表格
p1 规则 9.41% vs 模型 21.96%）。所以本仓的策略是三条路径按优先级串起来，模型只负责
「规则法出不来表」的那 20% 页面。

## 3. 代码怎么接的

```
build_table_with_image(image_bytes, cells)
  ① ruling_grid.matrix_from_image_bytes   有框线 → 几何最准，直接返回
  ② build_matrix(cells)                   列间空白规整 → 比模型稳，直接返回
  ③ learned_table.structure_from_image_bytes  前两条都空 → 裁表带 + SLANet+
```

③ 的流程：

1. **找表带**（`table_band`）：按纵向中心聚类成行，再把连续「多列短文本」行并成一条带。
   判据：≥2 排、每排 ≥2 格、总格 ≥6、格子文本中位数 ≤60 字、总格 ≤160。
   这一步专门挡「整页正文被当成一张大表」（统计公报 p1 有 527 个 OCR 块，直接出局）。
2. **裁图**：只把表带（外扩 6 px）交给模型；整页喂会连正文段落一起算进表。
3. **推理**：等比缩到长边 488 → ImageNet 归一化 → 补零到 488² → 单张 CHW。
   插值用 PIL BILINEAR 代替 `cv2.resize`，省掉 40–90 MB 的 OpenCV。
4. **解码**：词表在 ONNX 元数据里（`custom_metadata_map["character"]`，48 项），
   拼上 sos/eos 后 argmax；`<td>` 的 8 点框回归 + `colspan`/`rowspan` 还原逻辑坐标。
5. **匹配**：OCR 文本块按 (1-IoU, L1 距离) 归到最近格子；`<td></td>` 的零面积框不参与竞争。
6. **门禁**：结构置信度 <0.55、被吸收的文本块 <45%、行或列 <2、有效格 <6 → 一律 `None`，
   上层回退旧行为，**不会比以前更差**。

Word 输出（`OcrTableDocxFallback`）拿到 `merges` 后调 `cell.merge`，跨行跨列是真合并，
不再是「一片空格子」。

## 4. 打包与开关

* `server.spec` 已把权重写进 `datas`（`convert_tool/infrastructure/tables/models`），
  `onnxruntime` 用 `collect_all` 收原生库；`py -3.12 build_server.py` 打出来的包自带模型。
* 依赖只有 `onnxruntime`（可选集 `table-structure`），**不装 torch / transformers / opencv**。
* 环境变量：
  | 变量 | 作用 |
  |---|---|
  | `CONVERT_TABLE_MODEL=off` | 整体关掉模型路径，用于对照纯规则法基线 |
  | `CONVERT_TABLE_MODEL_PATH=<file>` | 换成本地其它 `.onnx` 权重 |

## 5. 已知失败模式（不藏）

* **跨页表**：表带按页裁，跨页续表仍按两页处理（与规则法一致，未额外合并）。
* **一页多表**：只取「格数最多」的那条带，其余小表可能落到规则法条目里。
* **手写/倾斜严重**：SLANet 训练集以印刷体为主，倾斜靠 `ruling_grid` 的纠偏，模型侧不做矫正。
* **复杂嵌套表**：`colspan` 超过 4、多层表头仍会串一行（与 Docling 的公开失败模式同源），
  这类要靠二期换 TableFormer 或 PaddleOCR-VL。
* **中文长表头**：模型输出以「短标签+数值」为主，超长整句表头会被拆进相邻格。

## 6. 复现

```powershell
$env:PYTHONNOUSERSITE="0"
# 带模型（默认）
py -3.12 -m pytest tests\test_learned_table.py -q
# 对照纯规则法
$env:CONVERT_TABLE_MODEL="off"
py -3.12 -m tools.eval_table_cer --only 公开- --docs 3 --pages 2 --scan 40
```

数字口径见 `docs\baselines\README.md`；业界方案对照见 `docs\LAYOUT_FIDELITY_BENCHMARK.md` §4。
