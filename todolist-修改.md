# 代码审查问题清单与修复进度

- 来源：2026-12-20 对 `convert_tool/` 的代码审查（python-backend-review），基线 commit `d98e652`。
- 结论：无 Blocker；Major 3 项、Minor 19 项、Suggestion 7 项。
- 基线验证：`ruff check` / `ruff format --check` / `mypy` 全绿；`pytest` 1646 passed / 13 skipped。
- 修复后验证：`ruff check` / `ruff format --check` / `mypy` 全绿；`pytest` **1697 passed / 13 skipped / 0 failed**（6 分钟）。
- 上一轮已决定不处理的「异常文案外露」「PDF 全量读内存」不在本清单内。
- 状态：✅ 已修复（含测试） ｜ ⏭ 不修改（附原因） ｜ ⚠️ 部分修复（附原因）
- 修复顺序：M3 → M1 → M2（含 Minor 1、3）→ Minor 6–9 → 其余 Minor 与 Suggestion → 全量验证。所有改动**未提交**，留在工作区供复核。

---

## 1. M3：OCR 流水线把 CAS 冲突当成业务失败（Major）✅

- 位置：`convert_tool/application/use_cases/ocr_pipeline.py`
- 问题：`commit()` 只做一次 `get → 变更 → update(expected_version)`，冲突落入 `except Exception`，任务被标成失败且错误码为 `ConcurrentTaskUpdateError`；两个 `except` 分支内的 `update` 无保护，再次冲突会把异常抛出后台任务，任务停在 RUNNING 直到重启。
- 修复：`_commit()` 改为重取最新态、取消优先、最多重试 `CAS_MAX_RETRIES` 次；`_converge()` 统一收敛终态并回收结果，反复冲突只记日志。重试常量上移到 `domain/entities.py`，取消、续传与转换链路共用。
- 测试：`tests/test_ocr_pipeline_concurrency.py` 4 项（阶段提交冲突重试、终态收敛重试、取消与提交竞态、持续冲突不外抛）。

## 2. M1：OCR 识别阶段无法取消，也没有进度（Major）✅

- 位置：`convert_tool/application/use_cases/ocr_kernel.py:183`；`ocr_pipeline.py`
- 问题：识别阶段调用 `engine.recognize(document)`，未传 `on_page`，也不探测 `cancel_requested`；取消只在三个阶段边界生效，进度从 25% 直接跳到 70%。
- 修复：内核按签名探测传入 `on_page`（旧签名引擎自动降级）；流水线在每页回调中推进阶段/任务进度并由 `_commit` 探测取消；取消异常原样穿出引擎。
- 测试：`tests/test_ocr_pipeline_concurrency.py` 另 3 项（识别中取消停在第 2 页、进度逐页落库、旧签名引擎仍可用）。

## 3. M2：默认部署没有 Host / Origin 校验（Major）✅

- 位置：`convert_tool/infrastructure/auth.py`、`convert_tool/interfaces/http/app.py`
- 修复：回环绑定时只接受本机 `Host` 头（阻断 DNS 重绑定读取任务与结果）；未配置 token 时拒绝其它网页发起的跨站写请求（按 `Origin`，返回 403）。非浏览器客户端不带 `Origin`，放行；局域网绑定由 token 保护。
- 注意：测试客户端改用 `base_url="http://127.0.0.1"`（含 ASGI 孙进程脚本），生产代码不为测试主机名开白名单。同步更新 README / ARCHITECTURE / DESIGN。
- 测试：`tests/test_auth.py` 新增 17 项，`tests/test_api.py` 新增 2 项 HTTP 级断言。

### 同批处理

- Minor 1 `auth.py:48`：Bearer 令牌含非 ASCII 字符时 `hmac.compare_digest` 抛 `TypeError`，返回 500 而非 401。✅ 改为按 UTF-8 字节比较。
- Minor 3 `auth.py:16`：配置了 token 时 `/api/metrics` 仍公开。✅ 改为仅未配置 token 时免鉴权，`/api/health` 始终公开（启动探测依赖）。

## 4. Minor 6–9：资源残留与静默覆盖 ✅

- Minor 6 `routers.py`：`_ReleasingFileResponse` 在 `finally` 中释放一次性结果，客户端中途断开也执行；清理失败只记日志。✅
- Minor 7 `sqlite_task_repository.py:add`：改用 `INSERT`，同 id 重复写入抛 `StorageError`。✅
- Minor 8 `json_task_repository.py`：损坏文件备份为 `.corrupt` 后从空列表启动；读不到（占用/权限）时不动原文件。✅
- Minor 9 `operations.py` / `ocr.py`：`allocate_result` 纳入 `try`，分配失败时回收已落盘上传。✅
- 测试：`tests/test_one_off_download.py` 5 项、`tests/test_repository_hardening.py` 8 项。

## 5. 其余 Minor 与 Suggestion

### 安全

- Minor 2 `recognizers.py`：外部公式端点不再跟随重定向；请求前解析域名复核，任一记录落在私有网段即拒绝并计入熔断（30 秒缓存）；`allow_private` 配置透传。✅
- Minor 5 `firewall.py`：exe 路径按 PowerShell 单引号规则转义；模块从 `converters/` 移到 `infrastructure/`（同步 main.py、测试与文档）。✅

### 正确性与一致性

- Minor 10 `list_recent` 语义：SQLite 新增 `created_at` 列并对存量库自动回填，三种仓储统一为「最近创建」。✅

### 接口与配置

- Minor 12 `routers.py` 的 `ids`：SQLite `IN` 查询按 500 个变量分片。✅
- Minor 13 `settings.py`：`task_store` 白名单 + 归一化，拼错时启动即报错。✅
- Minor 14 `settings.py`：保留期/清理间隔为 0 或负数报错；上传限额允许 0（拒绝全部上传，测试依赖该语义），负数报错。✅
- Minor 15 `app.py:237`：版本唯一来源改为 `convert_tool.__version__`，`pyproject` 用 dynamic attr 读取（已验证解析为 1.4.0）。✅
- Minor 16 `container.py:87-103`：文档改为准确的「构建对象图，不做改变任务状态的操作；构造存储仍会建目录/建表」。✅

### 可维护性

- Minor 17：⚠️ 部分修复——`engine.py:99` 重复导入 `BlobRef`、`conversion.py:160` 函数内导入 `domain.compat` 已清理；`engine.py:59` 的 `isinstance` 分支**保留**，见文末说明。
- Minor 18：`probers.py` 改为 `CachedProbe` 类（显式 `refresh` 方法）；`LibreOfficeRunner._discover()` 改为公开的 `discover()`；`firewall.py` 移位。✅
- Minor 19：上传策略默认值集中在 `store_uploads`；`CAS_MAX_RETRIES` 上移领域层供四条链路共用。✅

### Suggestion

- S1 `upload.py:27-45`：按 `Content-Length` 提前拒绝明显超限的上传（留 5% + 16 MB multipart 余量）。✅
- S2 `sqlite_task_repository.py`：WAL 下设 `synchronous=NORMAL`，`busy_timeout` 与连接超时统一为 10 秒。✅
- S3 `value_objects.py`：`TaskStatus.terminal()` 返回模块级常量。✅
- S4 OCR 任务同时登记 `result` 与 `artifacts`：⏭ 不修改（接口契约，见文末）。
- S5 `dependencies.py`：`_view` 改为 PEP 695 泛型 + `Protocol` 约束，去掉无谓的 `type: ignore`。✅
- S6：合并 `office_host.py` 重复 `except`；删 `ghostscript.py` 无用的 `env`；`cli.py` 函数内导入移到顶部。✅
- S7：`test_cas_resilience.py` 的并发探测测试补上「工厂只调用 2 次」的计数断言（耗时断言保留为辅助）。✅

---

## 复核后不修改的项

| 项 | 原因 |
|---|---|
| Minor 4 防火墙规则范围（`-Profile Any`、不限地址） | 服务绑定回环时宽规则没有实际暴露面；绑定 `0.0.0.0` 供局域网访问时又需要这条宽规则。按地址收窄会让局域网模式静默失败，且已存在的规则无法自动迁移。 |
| Minor 11 `/api/health` 反序列化全部任务 | 任务元数据默认 72 小时保留，规模在数百条量级，开销可忽略；新增端口方法要改三个实现和治理测试，收益不成比例。 |
| S4 OCR 任务同时登记 `result` 与 `artifacts` | `tests/test_p1_pipeline.py` 固化了 `artifact_names == ["ocr_result.pdf"]` 的接口契约，前端依赖该字段展示；改动属于接口变更，不在本次范围。 |
| Minor 17 的 `engine.py:59` `isinstance` 分支 | 曾尝试移除，导致 2 个取消粒度用例失败：该分支只在「转换器带源文件检查包装」时用用户上传文件名报错，且不对未包装的测试替身强制检查源文件存在。已恢复原样并补充注释。 |
| S7 中 `test_architecture_guards.py:90` 访问私有属性 | 仅为读取任务仓储类型；加公开属性属于接口变更，收益有限。 |
