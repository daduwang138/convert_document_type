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

## 提交前检查

```bash
py -3.12 -m pytest
py -3.12 -m pytest tests/test_p0_operations.py tests/test_endpoint_deps.py tests/test_api.py tests/test_structure_governance.py tests/test_operation_fields_shared.py tests/test_docs_consistency.py -q
py -3.12 -m ruff check convert_tool tests tools main.py build_server.py
py -3.12 -m ruff format --check convert_tool tests tools main.py build_server.py
py -3.12 -m mypy convert_tool main.py build_server.py
py -3.12 -m tools.benchmark_gate --check
for f in web/*.js; do node --check "$f"; done
```

启用 `core.hooksPath` 后，`pre-commit` 会自动执行 ruff、mypy、`benchmark_gate --check` 与门禁测试。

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
