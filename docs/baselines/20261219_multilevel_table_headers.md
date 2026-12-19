# 多级表头跨页重复标记扩展到 2–5 层（2026-12-19）

## 改动

`restore_repeated_table_headers` 原先只识别两种形态：

1. 首行列名行（单层表头）；
2. 合并分组标题 + 第二行列名行（两层表头）。

本轮把 `_mark_repeated_header` 改为从最细列名行由浅入深查找，并按层向上回溯分组标题行：

- 候选列名行仍要求 ≥2 个物理单元格、每格 ≤20 字、单段、无整句标点；
- 列名行之后必须有同构 `gridSpan` 数据的行（单层 ≥2 行，多级 ≥1 行）；
- 列名行上方每行都必须是短、单段、无整句标点的分组行（每格 ≤30 字），且物理单元格数不多于下一层（允许「上半年/下半年 → 一季度/三季度」这类相邻层单元格数相同的分组结构）；
- 必须能从当前候选一路回溯到表格首行，避免从半截数据行误认表头；最多回溯 5 层；
- 命中后把 `rows[0..列名行]` 全部写入 `w:tblHeader`，原有单层/两层结果与幂等行为不变；
- 续页无重复表头回填复用 `_leading_header_rows` / `_prepend_header_rows`，因此三层及以上表头也会整组复制到续表顶部，续页原首行数据仍不标记。

## 测试

`tests/test_pdf_table_rebuild.py` 新增 3 项：

- 三层表头（两级分组 + 列名）标记前 3 行、数据行不标记；
- 续页缺表头时三层表头一起复制，原首行数据不标记；
- 中间分组行为超长说明文字（>30 字）时拒绝整组标记，避免把叙述块误认多级表头。

定向：`tests/test_pdf_table_rebuild.py` **29 passed**；全量 `pytest --ignore=tests/test_frontend_render.py -q` → **1598 passed in 392.55s**；ruff / ruff format / mypy 通过。

## 文档同步

README、CHANGELOG、`docs/DESIGN.md`、`docs/CAPABILITY_INVENTORY.md`、`docs/INDUSTRY_LEADER_GAP.md`、`docs/baselines/README.md` 与 `todolist.md` 已同步。