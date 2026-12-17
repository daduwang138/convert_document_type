# 固定版式落版图片插入与字体映射提速（2026-12-17）

## 1. 背景

页数守护在流式结果页数漂移时会整份回退 `build_fixed_layout`。图册/公式密集样本
`公开-arxiv_cs_lg_02.pdf`（54 页）此前端到端 **74.22 s**，其中固定版式落版本身
约 **47.1 s**，主要浪费在 python-docx 的重复全局扫描与重复编码：

| 热点 | 优化前 | 原因 |
|---|---:|---|
| 图片 `docPr` id 分配 | 21.7 s（284 张图） | `StoryPart.next_id` 每次执行 `//@id` 扫整份文档，O(n²) |
| 图片部件去重 | 3.2 s（40,096 次 SHA1） | `ImageParts._get_by_sha1` 对已有每张图重算整块 blob 哈希，O(n²) |
| 已在内存里的标准 PNG 再压缩 | ~4.0 s | `_normalized_png` 对 Python 已生成的 PNG 也用 PIL 解码再重压 |
| 字体名映射 | ~1.2 s（69,275 次） | `map_font` 纯函数反复跑别名/提示词匹配 |

## 2. 改动

- `pdf_fixed_layout.py`
  - 新增 `_ImageParts`：按新图摘要缓存图片部件，partname 递增分配，避免 SHA1 全表重算；
  - `_add_picture_run` 直接用递增 `order` 作为 `shape_id`，绕过 `run.add_picture` 的
    `next_id` 全文扫描；`shape_id` 在同一文档内单调递增，保证唯一；
  - `_normalized_png` 对 RGB/灰度 PNG、JPEG 原样返回，CMYK/JPX 等仍转 PNG。
- `pdf_font_map.py`
  - `map_font` 加 `lru_cache(maxsize=2048)`；纯映射不变。
- 新增单测：多张锚定图片 `docPr` id 唯一、标准 RGB PNG 不重复编码。

## 3. 实测结果

同一台机器、同一份 `公开-arxiv_cs_lg_02.pdf`：

| 指标 | 优化前 | 优化后 |
|---|---:|---:|
| 固定版式落版本体 | 47.15 s | **12.31 s** |
| 端到端（workers=6） | 74.22 s | **42.93 s** |
| 输出 DOCX 体积 | 38.4 MB（优化中段实测） | **33.3 MB** |
| 页数守护 | 54 页，流式 126 页 → 固定版式 | 不变（54 页，固定版式） |

`docs/baselines/perf_20261217_fixed_layout_fastpath.json/.md` 为本次 `bench_perf`
单样本复测（42.93 s / 79.51 s 折算 100 页；加入图片头校验后的复测 44.05 s）。图册型样本仍超
30 s 目标线，但 100 页文本层主指标不受影响：本轮同法复测 100 页切片 **25.32 s**
（此前基线 23.79 s，均 ≤30 s）。剩余耗时主要是流式 pdf2docx 16 s + COM 页数核验两次约
13 s + 固定版式 12 s。

另发现并补上了一个直通边界：部分 PDF 导出的灰度 JPEG 没有 JFIF/Exif 头，python-docx
会以 `UnrecognizedImageError` 拒收；`_normalized_png` 现在先调用 python-docx 的文件头解析
做校验，不通过就回退 PNG 重编码。否则 100 页样本会因固定版式异常再退到整页原图。

## 4. 精度影响审查

- 文字、公式、表格和坐标落版逻辑零改动；仅图片部件入库方式和同格式图片直通。
- 标准 PNG/JPEG 本来即可被 Word 识别，原样写入不改像素；图片尺寸仍按 PDF 原始矩形
  显式传入，锚定坐标与层级不变。
- `map_font` 缓存的是无状态纯映射；首次计算逻辑与返回值不变。
- 页数守护仍对输出执行 COM 排版页数核验；arxiv 样本转换后实测仍为 54 页。
- 定向测试 71 项（固定版式 / 页数守护 / 字体映射）通过，ruff/format/mypy 通过；
  全量 **1474 passed / 2 skipped**（373.95 s，日志 `storage/pytest_fastpath.log`）。

## 5. 绿色包重建与冒烟

代码改动后重新执行 `py -3.12 build_server.py` 重建 `dist/文档转换服务/`，体积仍为
**332.9 MB**（无 TableFormer、无安装器）。打包 exe 冒烟：`/api/health` 200、
`/api/transformations` 198 项、2 页 PDF→DOCX 任务 `completed`、结果 200/36771 字节
（PK/DOCX，与此前 2 页冒烟输出一致）。