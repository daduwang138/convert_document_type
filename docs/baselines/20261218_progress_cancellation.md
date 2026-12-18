# 长任务页级取消实时生效（2026-12-18）

## 问题

`ExecuteConversionUseCase._progress_sink` 在写进度时用 `except Exception` 兜底「进度写库失败不影响转换」，把 `_save` 在发现并发取消后抛出的 `TaskCancelledError` 一并吞掉；`ConversionContext.progress` 也不检查取消标记。结果 229 页扫描 OCR、911 页 PDF 切片等长任务在用户点击取消后仍会跑完整个转换才收敛为 `task_cancelled`。

## 变更

- `ConversionContext.progress` 在回调前后各检查一次 `should_abort()`，下一页进度点立即抛 `TaskCancelledError`；所有逐页转换器复用同一入口。
- `_progress_sink` 对 `TaskCancelledError` 原样上抛，仅对真正的存储异常保留降级；执行用例捕获后按 `task_cancelled` 收敛并回收中间产物。
- `recognize_pages` 在启动 OCR 前先检查取消，避免已取消任务仍跑第一页。
- `RapidOcrEngine.recognize` 并发路径在进度回调抛异常时取消排队中的 futures 并 `shutdown(wait=False, cancel_futures=True)`，不再等所有排队页跑完；运行中的页最多完成当前一页。

## 验证

- 新增 4 项测试：进度写库遇到并发取消抛出 `TaskCancelledError`；取消发生在进度回调时任务收敛为 `task_cancelled` 且后续代码不再执行；`ConversionContext.progress` 页级检查；RapidOCR 串行循环在首个进度回调取消后只识别 1 页。
- 定向测试 `test_conversion_progress.py`、`test_cancellation*.py`、`test_cas_resilience.py` 共 32 passed。
