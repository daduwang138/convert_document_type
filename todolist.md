# 待办清单

对标 `docs/FEATURE_GAP.md`（30 项）与 `docs/PRODUCT_ROADMAP.md` 的执行记录。
除下列遗留项与架构长尾外，其余条目均已完成并测试验证、提交推送。
2026-12-21 前的逐轮详细记录完整归档在 `docs/archive/todolist_history_2026-12.md`。

## 收敛口径（2026-12-20）

- 未勾选长尾统一按 `docs/CONVERGENCE_LEDGER.md` 分类：达标冻结、保守保留原版式/原图、评测口径、可选离线架构实验、产品化长尾、明确不做。
- 只有出现可复现真实缺陷、页数/内容丢失/乱码或已达标指标回归时才重开修复轮次；已达标指标不为残余长尾改动主链路。
- 绿色版体积按约 333 MB 收口；离线本地推理，干净 Windows 不内置 Office 引擎，统一提示安装 WPS / Microsoft Office / LibreOffice。

## 当前状态（2026-12-21）

- 能力：**202 项**（177 格式转换 + 24 文档操作 + 1 OCR），`GET /api/transformations` 实测 202 条。
- 版式基线（36/31 份可评估）：flow 行位置 **0.9800** / 严格对齐 **0.9794**；fixed **0.9806 / 0.9813**；页匹配 **1.0000**。
- 111 份扩展基线：flow 105/111 **0.9752 / 0.9685**；fixed 106/111 **0.9756 / 0.9712**；页匹配 **1.0000**。
- 公式与表格：公式保守可编辑 **0.8812** / 可评估 **0.9687**；数学公式 **0.9057 / 0.9858**；表格单元格 CER **0.0049**、F1 **0.9667**、结构一致 **0.8889**。
- 质量：全量 **1762 passed / 2 skipped**，ruff / format / mypy 全绿，pre-commit 基准门禁 13 项通过。
- 发布：v1.0.0，Windows 绿色免安装 zip（无安装版、暂不签名）。

## 框架清理（2026-12-21）

- [x] 文档操作改后台任务模型（`POST /api/operations` 返回 `task_ids`，`OperationTaskUseCase` / `task_commits.py`）。
- [x] 进程级共享资源收口 `infrastructure/resources.py`（Office 宿主池、RapidOCR、SLANet+、TableFormer、pix2tex、页数校验引擎）。
- [x] `docx_layout_fidelity.py` / `flow_lines.py` 按职责拆为 `fidelity/docx_*.py` 与 `flow_*.py`，原模块保留门面与全量 re-export。
- [x] `storage/` 诊断产物清理（1,353.9 MB → 0.6 MB，保留 `blobs/`、`logs/`、`tasks.json`、`tasks.sqlite3*`）。
- [x] `todolist.md` 历史归档瘦身（1,453 行 → 本页）。
- [x] `web/app.js` 按视图模块化（拆为 `app-core.js` / `app-convert.js` / `app-tasks.js` / `app-operations.js` / `app-capabilities.js` + 入口 `app.js`，静态版本 `app.js?v=54`、新模块 `?v=1`，前端契约测试按 `index.html` 顺序读取全部页面脚本）。
- [x] JSON 任务仓储标注弃用（模块/类文档、`CONVERT_TASK_STORE=json` 启动告警、README 与设计文档迁移说明；兼容期保留，默认仍为 sqlite）。

## ⏸ 遗留：待材料 / 待决策后启动

### L1. OFD 支持（需真实样本）

- 现状：库方案已验证不可行（`docs/OFD_FEASIBILITY.md`），`easyofd` 已卸载。
- 启动条件：≥3 类真实 OFD 样本（电子发票、带图政务公文、多页 OFD）。
- 方案：自研只读解析 OFD → PDF / TXT（`zipfile` + `xml.etree.ElementTree` 解析 `Content.xml`，`ofd:TextObject` / `ofd:ImageObject` 按 Boundary 坐标用 PyMuPDF 重绘）；PDF→OFD 暂不做。预估 4–6 周。

### L2. 版式还原剩余部分（需真实复杂版面样本）

- 现状：栏级阅读顺序已完成（`reading_order.py`）；流式/固定双模式版式与公式表格指标已达标并冻结，剩余长尾转 `docs/CONVERGENCE_LEDGER.md` 保守保留。
- 仍缺样本：浮动图**环绕文字**排布 ≥5 份复杂版面 PDF。
- 方案：先扩展启发式（图片 bbox + 文本绕排判定，零依赖）；不足再评估 `pymupdf_layout==1.28.2`（需同时锁 `PyMuPDF==1.28.2`）。预估 2–3 周。

### L3. PDF 原地文字编辑（需明确产品边界）

- 现状：页面级编辑已完成；文字/图片原地改排未做（需自研排版引擎，>16 周，不建议立项）。
- 替代路径：转可编辑 Word/PPT 修改后再转 PDF；或密文/水印清理后叠加新内容。

### L4. PDF 签名 / 翻译（已决定不实施）

- 签名需 CA 信任链，本地工具不承担合规责任；翻译依赖 L2 版式重排与语义精度。未来重启时签名对接签章服务，翻译先做 L2。

## 备注

- 每项完成后：补测试 → 全量 `pytest` + `mypy` + `ruff` → 更新本文件状态 → 提交（message ≤20 字）。
- 遗留项启动前先确认启动条件已满足，避免无样本开发导致返工。