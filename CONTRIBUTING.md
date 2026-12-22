# 贡献指南

感谢参与改进 `convert-tool`。本项目是本地离线文档转换工具（Python 3.12 后端 + 原生 HTML/CSS/JS 前端），
所有改动都应满足「离线可用、错误可解释、保真有证据」。

## 开发环境

```bash
py -3.12 -m pip install -e ".[dev]"
git config core.hooksPath .githooks
```

按需安装可选能力：`.[pdf2docx]`、`.[pptx]`、`.[ocr-rapid]`、`.[ocr-windows]`、`.[formula]`、
`.[table-structure]`、`.[heic]`、`.[raw]`。缺失时对应能力在运行时标为不可用，其余功能不受影响。

## 修改后的固定流程

所有本地检查统一走一个入口 `tools.dev`（`.githooks/pre-commit` 与 CI 复用同一套逻辑）：

```bash
py -3.12 -m tools.dev              # 默认 quick：静态检查/契约守卫/按改动选择的关联测试
py -3.12 -m tools.dev full         # 提交/推送/发布前：等价 CI 全量门禁（含全量 pytest 与 doctor --smoke）
py -3.12 -m tools.dev fix          # 先自动修复 ruff 格式/lint，再跑 quick
py -3.12 -m tools.dev fix --full   # 自动修复后跑 full
```

`quick` 遇到核心模块改动无法映射关联测试、或关联测试超过 15 个时，会自动升级为
full 全量门禁（跳过较慢的 `doctor --smoke`）；`--staged` 用于 pre-commit 按暂存区改动选测。
验证流程入口只负责检查，不自动 `git add/commit/push`。启用提交钩子：`git config core.hooksPath .githooks`。

## 代码约定

- 分层依赖：`domain` 只依赖标准库；`application` 不 import `infrastructure`；`interfaces/http` 通过窄视图注入依赖；
  `Container` 是唯一组合根。
- 第三方库在函数内延迟导入，保证缺依赖时服务仍可启动且能力表准确反映可用性。
- 错误统一按领域异常 / `ConversionError` 抛出，HTTP 错误 envelope 与 `X-Request-ID` 行为不要绕过。
- 新增转换器：在 `converters/factory.py` 对应类别 `_register_*` 注册并配置 `prober`；新增文档操作：
  同步更新 `domain/value_objects.py`、`operations/params.py`、对应家族 handler、`operations/factory.py`、
  `interfaces/http/form_params.py` 与 `web/operation-fields.js`（如有用户参数）。
- 修改 `web/` 静态资源后，必须递增 `web/index.html` 中对应资源的 `?v=N`。
- 不要在活跃文档中提及已下线功能；能力计数变化时同步 `docs/CAPABILITY_INVENTORY.md`、
  `docs/CONVERSION_MATRIX.md`、`README.md` 与 `tests/test_docs_consistency.py`。

## 测试与评测

- 修复缺陷请同时补最小回归测试；保留真实样本、前/后指标和评测口径。
- 版式、公式、表格、OCR 基准见 `docs/BENCHMARK.md` 与 `docs/baselines/`；外部对照基准用
  `py -3.12 -m tools.competitive_benchmark --write` 重新生成 `docs/COMPETITIVE_BENCHMARK.md`。
- 不要为了让测试通过而放宽断言或跳过真实链路；沙箱无法执行的回环/浏览器测试保持自动 skip。

## 提交信息

保持简短（标题不超过 20 字），使用 `feat:` / `fix:` / `refactor:` / `docs:` / `perf:` / `test:` / `chore:` 前缀，
例如 `fix: 修复PDF列表续行`。
