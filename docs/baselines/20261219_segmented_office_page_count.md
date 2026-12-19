# 2026-12-19 超长固定版式 DOCX 分段 Office 计页

## 背景

`docs/baselines/20261219_large_pdf_memory_probe.md` 实测 911 页教材整份守护链路耗时 403.21 s、进程树峰值约 2.9 GB：≥800 页自动路由固定版式后，`page_guard.rendered_docx_page_count` 仍把整份 911 页 DOCX 一次交给 WPS/Office 统计页数（`document.xml` 77 MB、164 MB 压缩包），一次打开超大 DOCX 存在峰值内存与超时风险。本轮补齐 P1-5 中「分段 Office 计页」遗留项。

## 实现

- 新增 `convert_tool/infrastructure/converters/docx_sections.py::split_docx_sections`：
  - 只在 DOCX 满足「顶层分节数 ≥200、所有 `w:sectPr` 都是 `nextPage`（含缺省）、分节符段落只含 `w:pPr/w:sectPr`、`document.xml.rels` 仅含图片/样式/设置等简单关系」时切分；流式 `continuous`/`nextColumn` 分节、图表/OLE 复合部件或损坏包返回 `None`。
  - 按每 150 节切成若干小 DOCX：OPC 级复制 `document.xml` 子集与对应命名空间，只保留该块实际引用的图片关系及媒体，其它包部件原样复用；非末块把尾随段落级 `sectPr` 移到 body 级，避免 Word 在块尾多渲染一张空白页。
  - 每节页面尺寸、页边距、文本框/图片锚定与 OMML 内容原样保留，各节 `nextPage` 独立分页，因此各块页数之和等于整份页数。
- `page_guard.rendered_docx_page_count` 对大 DOCX 先尝试 `_segmented_docx_page_count`：临时目录内切分后逐块调用 `_rendered_docx_page_count_single`（COM `ComputeStatistics` 快路径或渲染 PDF 数页）并求和；切分不适用、某块统计失败或任何异常都自动回退整份统计，不改变原有 `matched/fixed/raster/unverified/kept` 语义。
- `enforce_page_count` 调用方与测试注入的 `counter` 接口不变。

## 验证结果

### 真实 911 页固定版式 DOCX（`storage/diag/ai911_full.docx`，911 节，77 MB document.xml）

| 方式 | 分块 | 页数结果 | 计页耗时（含切分） |
|---|---|---:|---:|
| 整份统计（改前） | 1 份 | 911 | 29.51 s |
| 分段统计（每段 150 节） | 7 份（6×150 + 11） | 各块 150/150/150/150/150/150/11，合计 **911** | 46.94 s（切分约 10.7 s + 统计约 35.2 s） |
| 分段统计（每段 300 节对比） | 4 份（3×300 + 11） | 各块 300/300/300/11，合计 **911** | 42.97 s（切分 11.6 s + 统计 31.3 s） |

默认采用每段 150 节，换取更小的单次 Word/WPS 打开体积与峰值内存；代价是计页步骤增加约 17 s（约 59%），相对 911 页整份 403 s 总耗时约 +4.3%，符合「精度与稳定性优先、效率可适当降低」口径。流式 911 页稿（`storage/perf_911_latest.docx`，1083 节含 118 处 continuous、62 处 nextColumn）自动跳过切分，仍走整份统计，分页语义不变。

### 自动化测试

新增 `tests/test_docx_sections.py` 5 项：

1. 5 节固定版式 DOCX 按每段 2 节切为 3 块，页序连续、各节页面宽度/段落内容保持、每个分块末尾均为 body 级 `sectPr`；
2. 含 `continuous` 分节的流式文档拒绝切分；
3. 分节不足阈值与损坏 ZIP 返回 `None`；
4. `rendered_docx_page_count` 对可分块文档逐块统计求和（5 节切 3 块 → 6 页桩值）；
5. 不可切分文档回退整份单次统计。

定向回归：`tests/test_docx_sections.py tests/test_page_count_guard.py` **18 passed in 1.35 s**；全量后端测试 `python -m pytest --ignore=tests/test_frontend_render.py -q` **1623 passed in 401.67 s**；`ruff check` / `ruff format --check` / `mypy` 通过。

## 边界与后续

- 仅对固定版式/整页原图这类 `nextPage` 逐页分节产物生效；普通流式文档即使分节数很多，只要含连续分节就不切分，避免破坏自然重排分页。
- 分段只是降低单次 DOCX 体积；WPS/Office 仍是串行逐块打开，计页时间略有增加。
- 后续可把多块统计合并到同一常驻 Office 会话减少启动开销，或按内存压力动态选择 150/300 节粒度。