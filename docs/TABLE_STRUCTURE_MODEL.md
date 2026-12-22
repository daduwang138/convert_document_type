# 表格结构识别：SLANet+ 离线方案

## 1. 一句话回答「要不要联网」

**不需要。** 权重（7.4 MB `slanet-plus.onnx`）随绿色版分发包一起发到用户机器，转换时只做本地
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
  ③ learned_table.structure_from_image_bytes  ①空，或②的行被拆得过碎 → 裁表带 + SLANet+
```

②③ 之间有一道**仲裁**（`image_table._sparse` / `_prefer_structure`）：投影结果非空率
低于 0.7 说明段落型长格被拆成了多个单格行（可信数据空间 p38 是 73/136），这时请结构模型
再给一份，按覆盖率取舍——模型填出的非空格不到文本块四成便不采信（p54 是 7/37，保留投影
的 28 行 3 列），够四成才用模型的网格（p38 是 42/40、p56 是 19/33）。

③ 的流程：

1. **找表带**（`table_band`）：按纵向中心聚类成行，再把连续「多列短文本」行并成一条带。
   判据：≥2 排、每排 ≥2 格、总格 ≥6、格子文本中位数 ≤60 字、总格 ≤160。
   这一步专门挡「整页正文被当成一张大表」（统计公报 p1 有 527 个 OCR 块，直接出局）。
2. **剥顶部正文**（`_trim_band`）：表带顶上常粘着表格上方那段正文——OCR 按行切成长块、
   与表体行距相连，会被一起并进同一条带。只剥「顶部、单块、宽过带宽一半、≥12 字」的行；
   表单字段行块都窄不会误剥，底部「注：」说明行也不动（剥掉它会让整页表单凑够条件被误接管）。
3. **裁图**：只把表带（外扩 6 px）交给模型；整页喂会连正文段落一起算进表。
4. **推理**：等比缩到长边 488 → ImageNet 归一化 → 补零到 488² → 单张 CHW。
   插值用 PIL BILINEAR 代替 `cv2.resize`，省掉 40–90 MB 的 OpenCV。
5. **解码**：词表在 ONNX 元数据里（`custom_metadata_map["character"]`，48 项），
   拼上 sos/eos 后 argmax；`<td>` 的 8 点框回归 + `colspan`/`rowspan` 还原逻辑坐标。
6. **匹配**：OCR 文本块按 (1-IoU, L1 距离) 归到最近格子；`<td></td>` 的零面积框不参与竞争。
7. **门禁**：结构置信度 <0.55、被吸收的文本块 <45%、行或列 <2、有效格 <6 → 一律 `None`，
   上层回退旧行为，**不会比以前更差**。

Word 输出（`OcrTableDocxFallback`）拿到 `merges` 后调 `cell.merge`，跨行跨列是真合并，
不再是「一片空格子」。

扫描件整页回退（`OcrTableDocxFallback`）针对真实 A3 双页框线表单补齐了排版契约：
按源 PDF 每页尺寸/方向分节（每页一节），页边距 1.2 cm、Normal 9 pt 零段距，表格固定页宽并
按行数缩字号（>36 行 8 pt、>46 行 7.5 pt），合并区先合并再写非空文本；表格外校名/标题/
填表日期按原相对位置写成居中/右对齐段落。框线恢复侧：浅灰近白底扫描件按纸张底色自适应
阈值（220–242，上限 242 防止 244 把抗锯齿表头串成假行线），`MAX_CELLS=480` 容纳 31×8
成绩表，`_group_parallel` 只合并重叠/紧邻线段避免跨真实缺口，`_matrix_and_merges_from_grid`
返回删空行/空列后的矩形合并区；`_blank_reader` 对原图无墨迹空白格直接返回空串，避免长表
尾部空格逐格 OCR 拖慢转换。

2026-12-22 补齐几何与短横线契约：`_complete_row_segments` 围绕每个已检出行边界补扫短横段，
要求长度 ≥max(24 px, 中位列宽×0.4)、两端对齐列边界、覆盖整格 ≥50%，避免 13% 图宽的
「人数/百分比」分隔线因长度不足或与右段行线错位几像素被过滤而误并成跨行合并；编号区间倒读
（`60-69`→`69-09`）由 `_repair_reversed_ranges` 用单格裁剪重认一次。表结构内部同时维护
`TableLayout(matrix, merges, column_widths, row_heights)` 版面矩阵：保留被有字合并区吸收的
交错窄列与各行像素高度，供 Word 输出按页宽比例写 `gridCol`/`tcW`（合并区为跨列宽之和）与
`trHeight`（`AT_LEAST`）；`matrix_and_merges_from_image_bytes` 等旧入口仍返回删空行列的归约矩阵。

2026-12-22 全量审计后补页面几何约束：`_write_table` 可接收
`page_geometry=(页宽 cm, 页高 cm, 图宽 px, 图高 px)`，此时列宽与行高统一按
`min(页宽 cm/图宽 px, 版心宽 cm/列宽和 px, 版心高 cm/行高和 px)` 缩放并居中，表格不再被
强制拉满版心，局部小网格（如评审表封面的下划线表单）不会被放大到整页溢出；同时
`Route.SCANNED` 走页数守护时传 `allow_degrade=False`，即使 OCR 输出页数与源 PDF 不一致也
保留可编辑文本，不再用固定版式/整页原图覆盖。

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
  这类原本要靠二期换 TableFormer 或 PaddleOCR-VL——二期真的接了 TableFormer，但**当前接入
  版本比 SLANet+ 更差**，见 §7。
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

## 7. 二期：TableFormer（Docling）实录——接了，但默认关

选它的理由是公开指标：SLANet_plus TEDS 63.7、SLANeXt 69.65，TableFormer（accurate）
TEDS 93.6（简单表 95.4、复杂表 90.1）。权重 185 MB（encoder 103 MB + decoder 74 MB），
CDLA-Permissive-2.0 / Apache-2.0，`tools/fetch_table_models.py` 按 sha256 下载，不进 Git，
**全程离线**。

实现（`tables/tableformer.py`）踩出来的三条硬协议：

1. 归一化是 `(p - 255*mean)/std / 255`——`normalize` 对 numpy 会先把 mean 乘 255。
2. 自回归解码必须同时喂「完整 tag 前缀」和「累积 cache」，只喂一个就没有 `nl`。
3. 预处理把图转成 `(C, W, H)`，网络的「行」其实是页面的「列」：OTSL 网格必须转置还原。

结构本身是对的（转置还原后行列与真值一致，合成 3×3 表逐格正确、耗时 0.9–1.2 s/表），
但**格内文本落位**这一环拿不到等价精度：bbox 头输出的是 `sigmoid` 后的 (cx,cy,w,h)，
坐标系被那次转置再翻一次，按两种解释都对不上真值（实测偏移 20–50 px 且非线性），
只能退化成「按模型行列数对文本块做一维聚类回推」。结果在官方口径上全面变差：

| 口径 | SLANet+（当次对照口径） | 接入 TableFormer |
|---|---|---|
| clean-200 | 30.43% | 38.46% |
| jpeg-50 | 31.89% | 38.17% |
| rotate-0.7 | 32.56% | 41.25% |
| 可信数据空间 | 28.87% | 42.90% |
| 全国数据资源 | 4.39% | 18.86% |
| 病历基础模板 | 24.30% | 82.24% |

（`docs/baselines/table_cer_tableformer_experiment.json` 是全量明细。）

> 注意这张表是**当次对照**：同一轮里后续把 `ruling_grid` 的行边界修对、给表带加了
> 顶部正文剥离、又按覆盖率在投影/模型之间做了仲裁（见 `docs/baselines/README.md` §14 的
> 三补与本轮补注），主链路已经从
> 30.43% 降到 **0.49%**（jpeg-50 0.45%、rotate-0.7 0.45%）。
> 2026-12-19 又补了表题/句末短块剥离（保留裁图边界）、色标行清理与罗马数字漏行补回，
> 公开扫描表格结构一致率达到 clean/jpeg/rotate **8/9（88.89%）**；人工校对真值口径
> 三档 **9/9（100%）**，rotate 单元格 CER 0.45%（人工校对 0.26%）。
> 也就是说 TableFormer 与「更差的那版主链路」比都落后 8–24 个点，与现在的主链路
> 差得更多——它的可用前提是把 bbox 头算对，而不是靠聚类回推。

所以按「不达标不上线」的规矩：**默认关闭**，代码与下载脚本留着，等把 bbox 头算对或者
拿到表格微调数据再开。

```powershell
# 拉权重（185 MB，gitignore 排除）
py -3.12 -m tools.fetch_table_models
# 开 A/B
$env:CONVERT_TABLEFORMER="1"
py -3.12 -m tools.eval_table_cer --only "可信数据空间,云计算白皮书,全国数据资源,黑龙江" --docs 5 --pages 2 --scan 90
```

打开后的优先级：规则法（框线）→ 投影聚类 → **TableFormer（仅 `CONVERT_TABLEFORMER=1` 实验开关开启时）** → SLANet+。`server.spec`
默认不打 TableFormer 权重（约 215 MB），只保留 7.4 MB 的 SLANet+；这不是精度换体积：
运行期默认本来就关闭 TableFormer，而且 26 份公开样本实测当前接入的 TableFormer 在「格内
文本落位」step 上 cell CER 比 SLANet+ 更差（见 `tableformer.py` 实测记录），默认精度路径
是 SLANet+。保留实验能力可设置 `CONVERT_INCLUDE_TABLEFORMER=1` 重新打包并在运行期设置
`CONVERT_TABLEFORMER=1`；任何体积裁剪不得删除默认启用的精度模型或算法。



