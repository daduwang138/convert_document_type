# 2026-12-18 页数守护固定版式单次核验

## 问题

流式页数漂移回退固定版式的链路里，`_fallback_fixed` 先数一遍固定版式 DOCX 页数，再做文本框公式转 OMML，随后再数一遍相同 DOCX。WPS/Office COM 每次 `ComputeDocuments` 启停约 5–6 秒，54 页图册论文因此多花一次页数核验时间。

## 修改

- `convert_tool/infrastructure/converters/page_guard.py`：`_fallback_fixed` 先完成 OMML 恢复，再用一次 `counter(temp)` 同时核验固定版式与 OMML；若仅因 OMML 导致页数变化（有 `restored`），重建无 OMML 固定版式并复核一次；无 OMML 改动且页数不一致时直接按原逻辑转整页原图。
- 页数不一致的保障不减：固定版式重建后仍不一致会继续走整页原图兜底，不会把超页产物交给用户。

## 验证

- 新增 `tests/test_page_count_guard.py` 2 项：无 OMML 改动时固定版式只核验一次；OMML 改动导致页数变化时重建无 OMML 固定版式并复核。
- `test_page_count_guard.py` 11 passed。
- 54 页 / 37 MB 图册型论文同机前后对比（`公开-arxiv_cs_lg_02.pdf`）：**63.73 s → 57.22 s（-6.51 s，-10.2%）**；阶段拆解中固定版式页数核验从两次（5.52 s + 5.91 s）合并为一次 5.75 s，固定版式 12.90 s、公式转 OMML 8.62 s 不变。仍需继续优化流式试错与固定版式本体的 30 s 目标（P1-5）。
- 全量测试：`pytest --ignore=tests/test_frontend_render.py` **1522 passed**。
