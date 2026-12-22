# 贡献指南

感谢愿意改进 `convert-tool`。本项目是本地离线文档转换工具（Python 3.12 + FastAPI 后端、原生 HTML/CSS/JS 前端、CLI 与绿色免安装版），核心原则是**离线可用、错误可解释、精度有证据**。提交前请先读完本页，按这里的入口和口径验证，避免返工。

## 1. 开发环境

要求 Python 3.12（`pyproject.toml` 限定 `>=3.12,<3.13`），推荐在独立虚拟环境中开发：

```bash
git clone https://github.com/daduwang138/convert_document_type.git
cd convert_document_type
py -3.12 -m pip install -e ".[dev]"
git config core.hooksPath .githooks
```

核心能力与可选能力按需安装，缺失时对应能力在运行时标为不可用，服务仍可启动，不要把它们改成硬依赖：

| extra | 提供能力 |
|---|---|
| `.[dev]` | pytest、ruff、mypy、Playwright（真实浏览器端到端测试） |
| `.[pdf2docx]` | 可编辑流式 PDF→Word 主力链路 |
| `.[ocr-rapid]` / `.[ocr-windows]` | RapidOCR / Windows 内置 OCR |
| `.[table-structure]` / `.[formula]` | 表格结构识别 / 公式识别 |
| `.[pptx]` / `.[heic]` / `.[raw]` | PPTX 解析 / HEIC 编解码 / 相机 RAW 解码 |

办公文档转换会优先使用本机 **WPS / Microsoft Office COM**，其次 LibreOffice，最后内置兜底；开发 Office 相关能力时请说明本机实际装了哪套。完整命令、环境变量见 [README.md](README.md) 与 [docs/DESIGN.md](docs/DESIGN.md)。

## 2. 提交前验证

所有本地检查统一走 `tools.dev`，`.githooks/pre-commit` 与 CI 复用同一套逻辑，不要另写检查脚本：

```bash
py -3.12 -m tools.dev              # 默认 quick：静态检查 + 契约守卫 + 按改动选关联测试
py -3.12 -m tools.dev full         # 等价 CI：全量 pytest + doctor --smoke（发布/推送前必跑）
py -3.12 -m tools.dev fix          # 自动 ruff format / lint 修复后再跑 quick
py -3.12 -m tools.dev fix --full   # 修复后跑 full
```

- `quick` 根据改动文件映射关联测试；涉及核心运行时且无法映射、或关联测试超过 15 个时自动升级为全量门禁（跳过 `doctor --smoke`）。
- `--staged` 供 pre-commit 按暂存区选测；`--no-smoke` 可跳过冒烟。
- `tools.dev` 只负责检查，不会执行 `git add/commit/push`。
- 不要为了让测试通过而放宽断言或跳过真实链路；本机无法执行的回环浏览器/打包测试保持自动 skip。

## 3. 项目结构与分层

```text
convert_tool/
  domain/          纯领域模型、值对象与端口（只依赖标准库）
  application/     用例编排（不 import infrastructure）
  infrastructure/  转换器、OCR、Office、持久化、执行器与外部工具
  interfaces/      FastAPI 路由、表单参数、依赖注入与 CLI
  config/          Settings 环境变量与校验
web/               单页前端（index.html、style.css、app*.js、core.js、operation-fields.js）
tools/             基准评测、开发验证入口、打包/发布辅助脚本
tests/             单元、契约、回归与真实链路测试
docs/              架构、设计、能力矩阵、基准与历史归档
```

约定：

- `Container` 是唯一组合根，接口层通过构造参数拿用例，不要在路由里直接 new 基础设施。
- 第三方依赖在函数内延迟导入，确保缺包时服务仍可启动、能力表如实反映可用性。
- 领域异常统一继承 `DomainError`，其它转换失败统一抛 `ConversionError`，HTTP 错误 envelope 与 `X-Request-ID` 行为不能绕过。
- 本地单机工具保持运行期离线：不引入云端 API、在线 CDN 资源或前端构建链，前端保持零构建原生静态文件。
- 注释解释「为什么」和边界条件，不写复述代码的废话；不提交调试 `print`、本地路径、个人材料或临时脚本。

## 4. 常见改动路径

**新增格式转换能力**

1. 在 `convert_tool/infrastructure/converters/` 实现转换器并声明支持格式与保真标签。
2. 在 `factory.py` 对应类别的 `_register_*` 中注册，配置 `prober` 与真实格式检查。
3. 同步能力矩阵：`docs/CAPABILITY_INVENTORY.md`、`docs/CONVERSION_MATRIX.md`、`README.md` 与 `tests/test_docs_consistency.py` 中的计数。
4. 补最小回归测试与真实样本验证；影响精度指标时同步基准与 `docs/BENCHMARK.md`。

**新增文档操作**

1. 在 `domain/value_objects.py` 增加操作类型与参数定义。
2. 在 `infrastructure/operations/params.py` 声明参数校验，在对应 handler 家族实现处理逻辑。
3. 在 `operations/factory.py` 注册，在 `interfaces/http/form_params.py` 暴露表单参数；有用户参数时同步 `web/operation-fields.js`。
4. 同步能力计数与操作清单文档，补充 API / 参数校验测试。

**修改前端**

- 静态资源位于 `web/`，由 `index.html` 按顺序加载；修改 `style.css` 或任一 `app*.js` 后必须递增 `index.html` 中对应的 `?v=N`。
- 保持无框架、无在线资源、可离线打开；交互控件需带 `aria-*` 或 `label`。
- 运行前端契约与渲染测试（`tools.dev quick` 会按改动自动选中）。
- 前端主链路改动还需跑真实服务端到端测试 `tests/test_e2e_playwright.py`：它用 Playwright 启动真实浏览器和临时 uvicorn 服务，覆盖全部 202 项能力的前端展示与操作表单契约、24 项文档操作逐项提交及独立语义校验，以及格式转换、图片导出参数、批量下载、页签隔离、刷新恢复和异常提示。本机没有系统 Chrome/Edge 时先执行 `python -m playwright install chromium`，或通过 `CONVERT_TEST_BROWSER` 指定浏览器路径；浏览器确实不可用时测试会明确 skip。

## 5. 测试与基准

- 修缺陷先补最小回归测试：固定复现输入、断言失败现象、再断言修复结果；涉及精度时保留真实样本页、前后指标与评测口径。
- 精度/性能口径以 `docs/BENCHMARK.md` 为准，明细在 `docs/baselines/`；外部对照用 `py -3.12 -m tools.competitive_benchmark --write` 重新生成 `docs/COMPETITIVE_BENCHMARK.md`。
- 公开语料只入库清单与脚本，样本 PDF 不提交（`tests/公开样本/` 已在 `.gitignore`）。本地私人样本（病历、证件、票据等）永久禁止入库。
- 精度基准门禁 `py -3.12 -m tools.benchmark_gate --check` 与看板检查 `py -3.12 -m tools.build_benchmark_dashboard --check` 由 `tools.dev` 自动执行；阈值不达标时不要改门槛，先定位真实回归。

## 6. 文档同步要求

任何功能、依赖、能力矩阵、格式范围、打包方式或环境变量变更，完成前必须同步对应文档，不允许留到事后：

| 变更 | 需要同步 |
|---|---|
| 能力/格式/操作增删 | `README.md`、`docs/CAPABILITY_INVENTORY.md`、`docs/CONVERSION_MATRIX.md`、`tests/test_docs_consistency.py` |
| 架构、执行模型、配置项 | `docs/ARCHITECTURE.md`、`docs/DESIGN.md`（环境变量参考表与代码严格一致） |
| 对外行为与版本 | `CHANGELOG.md`（保持精简，只写结果与影响）、`docs/RELEASE_NOTES.md`、`README.md` 版本徽章 |
| 打包方式与使用说明 | `build_server.py` 内置说明、`README.md` 打包章节、相关测试 |
| 精度/性能变化 | `docs/BENCHMARK.md`、`docs/baselines/`、`docs/INDUSTRY_LEADER_GAP.md` |

`CHANGELOG.md` 遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)：每个版本只保留面向用户的增改修与质量结论，详细过程、测试计数与临时记录不要写进发布日志。

## 7. 提交与 Pull Request

- 分支：从 `main` 切出短生命周期分支，如 `fix/pdf-table-header`；不要直接在 `main` 上堆未验证改动。
- 提交信息：标题不超过 20 字，使用 `feat:` / `fix:` / `perf:` / `refactor:` / `docs:` / `test:` / `chore:` 前缀，例如 `fix: 修复PDF列表续行`。一次提交只做一件事。
- 推送前至少跑通 `py -3.12 -m tools.dev full`（或至少 `tools.dev` 且确认 CI 全绿）。
- PR 描述包含：改动目的、影响范围、验证命令与结果；涉及精度时附前后指标、样本和复现方式；涉及界面时附截图或说明。
- 不提交生成物（`dist/`、`build/`、缓存、日志、基准大文件）和个人信息；只提交源码、测试、文档与必要的基线 JSON/MD。

## 8. 发布流程（维护者）

1. 更新 `convert_tool/__init__.py` 的 `__version__`（唯一版本来源，`pyproject.toml` 动态读取）。
2. 更新 `CHANGELOG.md`、`docs/RELEASE_NOTES.md`、`README.md` 版本徽章与必要的能力/基准数据。
3. 运行 `py -3.12 -m tools.dev full`，确认 `benchmark_gate --check` 与 `build_benchmark_dashboard --check` 通过。
4. 提交并打 `vX.Y.Z` 标签推送；Release workflow 会构建 Windows 绿色免安装 zip、跑打包 exe 端到端门禁并发布 GitHub Release（未签名）。

## 9. 问题反馈

提交 Issue 时请附：版本（`py -3.12 -m convert_tool.doctor` 输出）、操作系统、输入文件类型与页数（不要上传隐私文件原件）、期望结果与实际结果、复现命令或界面步骤、完整报错文本。安全或隐私问题请通过仓库安全渠道私下反馈，不要在 Issue 中粘贴真实证件、病历或账号信息。